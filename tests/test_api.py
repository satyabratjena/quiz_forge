"""Every /api/* route: happy path, auth, and what must never leak."""

import pytest

from app import db
from tests.conftest import make_document


async def test_me_requires_a_student(client):
    res = await client.get("/api/me")
    assert res.status_code == 401


async def test_create_student_sets_a_cookie(client):
    res = await client.post("/api/students", json={"name": "Asha", "class_level": 9})
    assert res.status_code == 200
    assert res.json()["name"] == "Asha"

    me = await client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["class_level"] == 9


async def test_class_level_is_validated(client):
    res = await client.post("/api/students", json={"name": "Asha", "class_level": 7})
    assert res.status_code == 422


async def test_documents_list_is_filtered_by_class(client, pool, student):
    await make_document(pool)  # class 9

    from app import db as _db

    await _db.upsert_document(
        "class10doc", "Class 10 book", 10, "Science", "Ch 1", "seed", None
    )
    await _db.set_document_status("class10doc", "ready", n_chunks=1)

    res = await client.get("/api/documents")
    assert res.status_code == 200
    ids = [d["id"] for d in res.json()]
    assert "class10doc" not in ids


async def test_full_quiz_flow(client, pool, student):
    doc_id = await make_document(pool, n_chunks=20)

    created = await client.post("/api/sessions", json={"doc_id": doc_id})
    assert created.status_code == 201
    session_id = created.json()["id"]

    # No polling needed here: the ASGI transport runs the route's background
    # task to completion before returning, so the session is already built.
    status = await client.get(f"/api/sessions/{session_id}")
    assert status.json()["status"] == "ready"
    assert status.json()["progress"] == 10

    questions = await client.get(f"/api/sessions/{session_id}/questions")
    assert questions.status_code == 200
    body = questions.json()
    assert len(body) == 10
    assert set(body[0]["options"]) == {"a", "b", "c", "d"}

    # Answer everything correctly by reading the answers server-side.
    stored = {q["id"]: q["correct_opt"] for q in await db.get_questions(session_id)}
    for q in body:
        res = await client.post(
            f"/api/sessions/{session_id}/answers",
            json={"question_id": q["id"], "choice": stored[q["id"]]},
        )
        assert res.status_code == 200
        assert res.json()["is_correct"] is True

    result = await client.get(f"/api/sessions/{session_id}/result")
    assert result.status_code == 200
    assert result.json()["score"] == 10
    assert result.json()["answered"] == 10


async def test_questions_never_leak_the_answer(client, pool, student):
    """If correct_opt reached the browser, the quiz would be pointless."""
    doc_id = await make_document(pool, n_chunks=20)
    created = await client.post("/api/sessions", json={"doc_id": doc_id})
    session_id = created.json()["id"]

    res = await client.get(f"/api/sessions/{session_id}/questions")
    raw = res.text
    assert "correct_opt" not in raw
    assert "explanation" not in raw
    for q in res.json():
        assert set(q) == {"id", "q_index", "stem", "options"}


async def test_answer_is_recorded_and_regraded(client, pool, student):
    doc_id = await make_document(pool, n_chunks=12)
    created = await client.post("/api/sessions", json={"doc_id": doc_id})
    session_id = created.json()["id"]

    questions = await db.get_questions(session_id)
    q = questions[0]
    wrong = next(o for o in "abcd" if o != q["correct_opt"])

    first = await client.post(
        f"/api/sessions/{session_id}/answers",
        json={"question_id": q["id"], "choice": wrong},
    )
    assert first.json()["is_correct"] is False
    assert first.json()["correct_opt"] == q["correct_opt"]

    # One row per question, updated rather than duplicated.
    second = await client.post(
        f"/api/sessions/{session_id}/answers",
        json={"question_id": q["id"], "choice": q["correct_opt"]},
    )
    assert second.json()["is_correct"] is True
    assert len(await db.get_responses(session_id)) == 1


async def test_invalid_choice_is_rejected(client, pool, student):
    doc_id = await make_document(pool, n_chunks=12)
    created = await client.post("/api/sessions", json={"doc_id": doc_id})
    session_id = created.json()["id"]
    q = (await db.get_questions(session_id))[0]

    res = await client.post(
        f"/api/sessions/{session_id}/answers",
        json={"question_id": q["id"], "choice": "z"},
    )
    assert res.status_code == 422


async def test_session_on_unindexed_book_is_refused(client, pool, student):
    await db.upsert_document("pending-doc", "Not ready", 9, None, None, "seed", None)
    res = await client.post("/api/sessions", json={"doc_id": "pending-doc"})
    assert res.status_code == 409


async def test_questions_409_while_building(client, pool, student):
    """Asking for questions before the builder finishes is a 409, not a short quiz."""
    doc_id = await make_document(pool, n_chunks=12)
    # Created directly, so it stays 'pending' — going through POST /api/sessions
    # would run the background build before the response is returned.
    session = await db.create_session(student["id"], doc_id, 10)

    res = await client.get(f"/api/sessions/{session['id']}/questions")
    assert res.status_code == 409


async def test_unknown_session_is_404(client, student):
    res = await client.get("/api/sessions/00000000-0000-0000-0000-000000000000")
    assert res.status_code == 404


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "/api/documents", None),
        ("get", "/api/sessions/00000000-0000-0000-0000-000000000000", None),
        ("post", "/api/sessions", {"doc_id": "x"}),
        ("post", "/api/explain", {"question_id": 1}),
    ],
)
async def test_endpoints_require_sign_in(client, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    res = await getattr(client, method)(path, **kwargs)
    assert res.status_code == 401
