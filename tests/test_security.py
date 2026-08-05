"""Boundaries: uploads that lie, and quizzes that aren't yours."""

from app import config, db, pdf_processor
from tests.conftest import make_document, make_pdf_bytes


def test_traversal_filename_cannot_escape_the_upload_dir():
    """`main.py` used to write UPLOAD_DIR / file.filename verbatim."""
    data = make_pdf_bytes()
    doc_id = pdf_processor.content_id(data)
    path = pdf_processor.store_pdf(data, doc_id)

    assert path.parent.resolve() == config.UPLOAD_DIR.resolve()
    assert path.name == f"{doc_id}.pdf"
    assert ".." not in str(path)


def test_display_title_is_stripped_of_path_parts():
    assert pdf_processor.safe_title(r"..\..\evil.pdf") == "evil.pdf"
    assert pdf_processor.safe_title("/etc/passwd.pdf") == "passwd.pdf"


async def test_upload_with_traversal_name_stays_contained(client, pool, student):
    files = {"file": (r"..\..\evil.pdf", make_pdf_bytes(), "application/pdf")}
    res = await client.post("/api/documents", files=files)
    assert res.status_code == 201

    doc_id = res.json()["id"]
    written = config.UPLOAD_DIR / f"{doc_id}.pdf"
    assert written.exists()
    assert not (config.UPLOAD_DIR.parent.parent / "evil.pdf").exists()


async def test_upload_rejects_a_disguised_non_pdf(client, pool, student):
    files = {"file": ("notes.pdf", b"<html>not a pdf</html>", "application/pdf")}
    res = await client.post("/api/documents", files=files)
    assert res.status_code == 400
    assert "PDF" in res.json()["detail"]


async def test_another_students_session_is_forbidden(client, pool, student):
    """A session URL must not be a public link to someone else's quiz."""
    doc_id = await make_document(pool, n_chunks=12)
    created = await client.post("/api/sessions", json={"doc_id": doc_id})
    session_id = created.json()["id"]

    # Same client, different student: signing in again replaces the cookie.
    await client.post("/api/students", json={"name": "Ravi", "class_level": 9})

    assert (await client.get(f"/api/sessions/{session_id}")).status_code == 403
    assert (
        await client.get(f"/api/sessions/{session_id}/questions")
    ).status_code == 403
    assert (await client.get(f"/api/sessions/{session_id}/result")).status_code == 403


async def test_another_students_answer_is_forbidden(client, pool, student):
    doc_id = await make_document(pool, n_chunks=12)
    created = await client.post("/api/sessions", json={"doc_id": doc_id})
    session_id = created.json()["id"]
    q = (await db.get_questions(session_id))[0]

    await client.post("/api/students", json={"name": "Ravi", "class_level": 9})
    res = await client.post(
        f"/api/sessions/{session_id}/answers",
        json={"question_id": q["id"], "choice": "a"},
    )
    assert res.status_code == 403


async def test_answering_a_question_from_another_session_is_404(client, pool, student):
    doc_id = await make_document(pool, n_chunks=20)
    a = await client.post("/api/sessions", json={"doc_id": doc_id})
    b = await client.post("/api/sessions", json={"doc_id": doc_id})

    q_from_b = (await db.get_questions(b.json()["id"]))[0]
    res = await client.post(
        f"/api/sessions/{a.json()['id']}/answers",
        json={"question_id": q_from_b["id"], "choice": "a"},
    )
    assert res.status_code == 404


async def test_web_pages_redirect_when_signed_out(client):
    for path in ("/library", "/session/00000000-0000-0000-0000-000000000000"):
        res = await client.get(path)
        assert res.status_code == 303
        assert res.headers["location"] == "/"
