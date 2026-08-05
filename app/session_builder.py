"""Build a session of 10 fresh MCQs, as a background job.

Chunks are stratified into as many buckets as there are questions, and one
question is drawn from each. That gives coverage across the whole chapter —
random sampling clumps, so a student could get four questions about one
paragraph and nothing about the rest.
"""

from __future__ import annotations

import logging
import random

from app import config, db, dedup
from app.question_gen import generate_question

log = logging.getLogger(__name__)


def stratify(chunk_ids: list[int], buckets: int) -> list[list[int]]:
    """Split an ordered list into `buckets` contiguous, shuffled groups.

    Order within a bucket is randomised so repeat sessions on the same book do
    not walk the same chunks in the same order.
    """
    if not chunk_ids:
        return []
    buckets = max(1, min(buckets, len(chunk_ids)))
    size = len(chunk_ids) / buckets
    out = []
    for b in range(buckets):
        group = chunk_ids[int(b * size) : int((b + 1) * size)] or [chunk_ids[b]]
        group = list(group)
        random.shuffle(group)
        out.append(group)
    return out


async def build_session(session_id, class_level: int) -> None:
    """Populate a session with questions. Never raises — records status instead."""
    try:
        await _build(session_id, class_level)
    except Exception as exc:  # background task: nothing upstream to catch this
        log.exception("session build failed: %s", session_id)
        await db.set_session_status(session_id, "failed", error=str(exc))


async def _build(session_id, class_level: int) -> None:
    session = await db.get_session(session_id)
    if session is None:
        return

    await db.set_session_status(session_id, "building")

    chunks = await db.get_chunks(session["doc_id"])
    if not chunks:
        await db.set_session_status(
            session_id, "failed", error="That book has no indexed text yet."
        )
        return

    by_id = {c["id"]: c for c in chunks}
    target = session["total"]
    buckets = stratify([c["id"] for c in chunks], target)

    used: set[int] = set()
    batch: list[tuple[str, list[float]]] = []
    accepted = 0

    for bucket in buckets:
        if accepted >= target:
            break

        # Prefer this bucket's chunks; fall back to anything unused so a thin
        # bucket doesn't cost us a question.
        candidates = [cid for cid in bucket if cid not in used]
        candidates += [c["id"] for c in chunks if c["id"] not in used and c["id"] not in bucket]

        for chunk_id in candidates[: config.MAX_ATTEMPTS_PER_BUCKET]:
            used.add(chunk_id)
            chunk = by_id[chunk_id]
            try:
                mcq = await generate_question(chunk["content"], class_level)
            except Exception as exc:
                log.warning("generation failed on chunk %s: %s", chunk_id, exc)
                continue

            embedding = await dedup.embed_stem(mcq.stem)
            if await dedup.is_duplicate(
                session["student_id"], session["doc_id"], mcq.stem, embedding, batch
            ):
                continue

            await db.insert_question(
                session_id,
                chunk_id,
                accepted,
                mcq.stem,
                mcq.options,
                mcq.correct_opt,
                mcq.explanation,
                chunk["page"],
                dedup.norm_hash(mcq.stem),
                embedding,
            )
            batch.append((dedup.norm_hash(mcq.stem), embedding))
            accepted += 1
            await db.bump_session_progress(session_id)
            break

    if accepted == 0:
        await db.set_session_status(
            session_id,
            "failed",
            error="Couldn't find any new questions in this book — try another one.",
        )
    elif accepted < target:
        # Honest about which of the two things happened: the book is running out
        # of unseen material, not "the generator got unlucky".
        await db.set_session_status(
            session_id,
            "partial",
            error=(
                f"Only {accepted} new questions left in this book — "
                "you've seen the rest."
            ),
        )
    else:
        await db.set_session_status(session_id, "ready")
