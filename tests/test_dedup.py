"""The promise the whole product rests on: no student sees a question twice."""

from app import db, dedup
from tests.conftest import make_document


def test_normalise_ignores_case_and_punctuation():
    assert dedup.normalise("What is  FORCE?!") == "what is force"
    assert dedup.norm_hash("What is force?") == dedup.norm_hash("what is FORCE")


def test_norm_hash_differs_for_different_questions():
    assert dedup.norm_hash("What is force?") != dedup.norm_hash("What is mass?")


async def _ask(student_id, doc_id, stem, q_index=0):
    """Record a question as if it had been served to this student."""
    session = await db.create_session(student_id, doc_id, 10)
    embedding = await dedup.embed_stem(stem)
    await db.insert_question(
        session["id"], None, q_index, stem,
        ["a", "b", "c", "d"], "a", "why", 1,
        dedup.norm_hash(stem), embedding,
    )
    return embedding


async def test_exact_repeat_is_rejected(pool):
    doc_id = await make_document(pool)
    student = await db.create_student("Asha", 9)
    stem = "What is the SI unit of force?"
    await _ask(student["id"], doc_id, stem)

    embedding = await dedup.embed_stem(stem)
    assert await dedup.is_duplicate(student["id"], doc_id, stem, embedding) is True


async def test_repeat_with_different_case_is_rejected(pool):
    doc_id = await make_document(pool)
    student = await db.create_student("Asha", 9)
    await _ask(student["id"], doc_id, "What is the SI unit of force?")

    variant = "what is the si unit of force"
    embedding = await dedup.embed_stem(variant)
    assert await dedup.is_duplicate(student["id"], doc_id, variant, embedding) is True


async def test_near_paraphrase_is_rejected_by_similarity(pool):
    """The case the old token-overlap check let straight through."""
    doc_id = await make_document(pool)
    student = await db.create_student("Asha", 9)
    original = "Which process converts light energy into chemical energy in plants?"
    await _ask(student["id"], doc_id, original)

    paraphrase = "Which process converts light energy into chemical energy in green plants?"
    embedding = await dedup.embed_stem(paraphrase)
    assert dedup.norm_hash(paraphrase) != dedup.norm_hash(original)
    assert await dedup.is_duplicate(student["id"], doc_id, paraphrase, embedding) is True


async def test_unrelated_question_is_accepted(pool):
    doc_id = await make_document(pool)
    student = await db.create_student("Asha", 9)
    await _ask(student["id"], doc_id, "What is the SI unit of force?")

    other = "Name the pigment that gives leaves their green colour."
    embedding = await dedup.embed_stem(other)
    assert await dedup.is_duplicate(student["id"], doc_id, other, embedding) is False


async def test_dedup_is_scoped_per_student(pool):
    """A question Asha has seen is still fresh for Ravi.

    This is the whole point of moving history off the document. Under the old
    design Ravi would have been starved of questions Asha had already used.
    """
    doc_id = await make_document(pool)
    asha = await db.create_student("Asha", 9)
    ravi = await db.create_student("Ravi", 9)

    stem = "What is the SI unit of force?"
    await _ask(asha["id"], doc_id, stem)

    embedding = await dedup.embed_stem(stem)
    assert await dedup.is_duplicate(asha["id"], doc_id, stem, embedding) is True
    assert await dedup.is_duplicate(ravi["id"], doc_id, stem, embedding) is False


async def test_dedup_is_scoped_per_document(pool):
    """The same question about a different book is a different question."""
    doc_a = await make_document(pool)
    doc_b = await make_document(pool)
    student = await db.create_student("Asha", 9)

    stem = "What is the SI unit of force?"
    await _ask(student["id"], doc_a, stem)

    embedding = await dedup.embed_stem(stem)
    assert await dedup.is_duplicate(student["id"], doc_a, stem, embedding) is True
    assert await dedup.is_duplicate(student["id"], doc_b, stem, embedding) is False


async def test_in_batch_duplicates_are_caught(pool):
    """Rejects a repeat within the session being built, before it is persisted."""
    doc_id = await make_document(pool)
    student = await db.create_student("Asha", 9)

    stem = "What is the SI unit of force?"
    embedding = await dedup.embed_stem(stem)
    batch = [(dedup.norm_hash(stem), embedding)]

    assert (
        await dedup.is_duplicate(student["id"], doc_id, stem, embedding, batch) is True
    )
    assert await dedup.is_duplicate(student["id"], doc_id, stem, embedding, []) is False
