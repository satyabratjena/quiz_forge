"""Never ask a student the same question twice.

Three layers, cheapest first:

1. exact      — normalised sha256 of the stem, an indexed lookup
2. semantic   — pgvector cosine against everything this student has been asked
                on this book
3. in-batch   — against the questions already accepted for the session being
                built, which the old one-at-a-time flow could not check

All of it is scoped to (student, document). Two students may independently be
asked the same question; neither ever sees it twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import re

from app import config, db
from app.llm import get_embeddings

_PUNCT = re.compile(r"[^a-z0-9\s]")
_SPACE = re.compile(r"\s+")


def normalise(stem: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    return _SPACE.sub(" ", _PUNCT.sub(" ", stem.lower())).strip()


def norm_hash(stem: str) -> str:
    return hashlib.sha256(normalise(stem).encode()).hexdigest()


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


async def embed_stem(stem: str) -> list[float]:
    embeddings = get_embeddings()
    return await asyncio.to_thread(embeddings.embed_query, stem)


async def is_duplicate(
    student_id,
    doc_id: str,
    stem: str,
    embedding: list[float],
    batch: list[tuple[str, list[float]]] | None = None,
    threshold: float | None = None,
) -> bool:
    """True if this stem repeats something the student has already seen.

    `batch` is (norm_hash, embedding) for questions accepted so far in the
    session currently being built — they are not in the database yet.
    """
    threshold = config.DEDUP_COSINE_THRESHOLD if threshold is None else threshold
    h = norm_hash(stem)

    for prev_hash, prev_vec in batch or []:
        if prev_hash == h or cosine(embedding, prev_vec) >= threshold:
            return True

    if await db.has_exact_duplicate(student_id, doc_id, h):
        return True

    return await db.has_similar_question(student_id, doc_id, embedding, threshold)
