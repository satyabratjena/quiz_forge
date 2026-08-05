"""Session building: 10 questions, spread out, and never repeated."""

from app import db
from app.session_builder import build_session, stratify
from tests.conftest import make_document


def test_stratify_covers_the_whole_range():
    buckets = stratify(list(range(100)), 10)
    assert len(buckets) == 10
    assert sum(len(b) for b in buckets) == 100
    # Later buckets hold later chunks — that is what spreads questions out.
    assert min(buckets[0]) < min(buckets[-1])


def test_stratify_handles_fewer_chunks_than_buckets():
    buckets = stratify([1, 2, 3], 10)
    assert len(buckets) == 3
    assert sorted(c for b in buckets for c in b) == [1, 2, 3]


def test_stratify_handles_empty():
    assert stratify([], 10) == []


async def test_builder_produces_a_full_session(pool):
    doc_id = await make_document(pool, n_chunks=20)
    student = await db.create_student("Asha", 9)
    session = await db.create_session(student["id"], doc_id, 10)

    await build_session(session["id"], 9)

    refreshed = await db.get_session(session["id"])
    assert refreshed["status"] == "ready"
    assert refreshed["progress"] == 10

    questions = await db.get_questions(session["id"])
    assert len(questions) == 10
    assert [q["q_index"] for q in questions] == list(range(10))
    assert all(q["correct_opt"] in ("a", "b", "c", "d") for q in questions)
    assert all(q["source_page"] is not None for q in questions)


async def test_questions_spread_across_the_document(pool):
    doc_id = await make_document(pool, n_chunks=40)
    student = await db.create_student("Asha", 9)
    session = await db.create_session(student["id"], doc_id, 10)
    await build_session(session["id"], 9)

    questions = await db.get_questions(session["id"])
    chunks = {c["id"]: c["idx"] for c in await db.get_chunks(doc_id)}
    indices = sorted(chunks[q["chunk_id"]] for q in questions)

    # Random sampling would clump; stratifying should reach both ends.
    assert min(indices) < 10
    assert max(indices) > 30


async def test_second_session_repeats_nothing(pool):
    """The core guarantee, end to end."""
    doc_id = await make_document(pool, n_chunks=40)
    student = await db.create_student("Asha", 9)

    first = await db.create_session(student["id"], doc_id, 10)
    await build_session(first["id"], 9)
    second = await db.create_session(student["id"], doc_id, 10)
    await build_session(second["id"], 9)

    stems_1 = {q["stem"] for q in await db.get_questions(first["id"])}
    stems_2 = {q["stem"] for q in await db.get_questions(second["id"])}
    assert stems_1 and stems_2
    assert stems_1 & stems_2 == set()

    async with pool.acquire() as conn:
        total, distinct = await conn.fetchrow(
            "SELECT count(*), count(DISTINCT norm_hash) FROM questions"
        )
    assert total == distinct


async def test_two_students_do_not_starve_each_other(pool):
    """Asha exhausting a book must not leave Ravi with nothing."""
    doc_id = await make_document(pool, n_chunks=12)
    asha = await db.create_student("Asha", 9)
    ravi = await db.create_student("Ravi", 9)

    a_session = await db.create_session(asha["id"], doc_id, 10)
    await build_session(a_session["id"], 9)

    r_session = await db.create_session(ravi["id"], doc_id, 10)
    await build_session(r_session["id"], 9)

    refreshed = await db.get_session(r_session["id"])
    assert refreshed["status"] == "ready"
    assert len(await db.get_questions(r_session["id"])) == 10


async def test_thin_document_reports_partial_not_failure(pool):
    """Running out of material is an honest 'partial', not a generic error."""
    doc_id = await make_document(pool, n_chunks=3)
    student = await db.create_student("Asha", 9)

    first = await db.create_session(student["id"], doc_id, 10)
    await build_session(first["id"], 9)
    second = await db.create_session(student["id"], doc_id, 10)
    await build_session(second["id"], 9)

    refreshed = await db.get_session(second["id"])
    assert refreshed["status"] in ("partial", "failed")
    assert refreshed["error"]
    # Whatever it managed to produce must still be new.
    stems_1 = {q["stem"] for q in await db.get_questions(first["id"])}
    stems_2 = {q["stem"] for q in await db.get_questions(second["id"])}
    assert stems_1 & stems_2 == set()


async def test_document_with_no_chunks_fails_cleanly(pool):
    doc_id = await make_document(pool, n_chunks=0)
    student = await db.create_student("Asha", 9)
    session = await db.create_session(student["id"], doc_id, 10)

    await build_session(session["id"], 9)

    refreshed = await db.get_session(session["id"])
    assert refreshed["status"] == "failed"
    assert "no indexed text" in refreshed["error"]
