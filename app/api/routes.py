"""The JSON API. This is the whole product surface.

Every page in templates/ is a client of these endpoints and nothing more, so a
React frontend can replace the HTML layer without touching anything here.
"""

from __future__ import annotations

import uuid

import asyncpg
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)

from app import config, db, pdf_processor, schemas
from app import explain as explain_mod
from app.deps import COOKIE_KEY, current_student, owned_session
from app.pdf_processor import UploadError
from app.session_builder import build_session

router = APIRouter(prefix="/api", tags=["api"])

LETTERS = ("a", "b", "c", "d")


def _options(row: asyncpg.Record) -> dict[str, str]:
    return {letter: row[f"opt_{letter}"] for letter in LETTERS}


# --- students ---------------------------------------------------------------


@router.post("/students", response_model=schemas.StudentOut)
async def create_student(payload: schemas.StudentIn, request: Request):
    """Register a student and remember them in a signed cookie."""
    student = await db.create_student(payload.name.strip(), payload.class_level)
    request.session[COOKIE_KEY] = str(student["id"])
    return schemas.StudentOut(**dict(student))


@router.get("/me", response_model=schemas.StudentOut)
async def me(student: asyncpg.Record = Depends(current_student)):
    return schemas.StudentOut(**dict(student))


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return {"ok": True}


# --- documents --------------------------------------------------------------


@router.get("/documents", response_model=list[schemas.DocumentOut])
async def list_documents(student: asyncpg.Record = Depends(current_student)):
    rows = await db.list_documents(student["class_level"], student["id"])
    return [schemas.DocumentOut(**dict(r)) for r in rows]


@router.get("/documents/{doc_id}", response_model=schemas.DocumentOut)
async def get_document(doc_id: str, _: asyncpg.Record = Depends(current_student)):
    row = await db.get_document(doc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Book not found.")
    return schemas.DocumentOut(**dict(row))


@router.post("/documents", response_model=schemas.DocumentOut, status_code=201)
async def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    subject: str = Form(""),
    chapter: str = Form(""),
    student: asyncpg.Record = Depends(current_student),
):
    """Accept a PDF and index it in the background."""
    data = await file.read()
    try:
        doc_id, needs_indexing = await pdf_processor.ingest(
            data,
            file.filename or "upload.pdf",
            class_level=student["class_level"],
            subject=subject.strip() or None,
            chapter=chapter.strip() or None,
            source="upload",
            owner_id=student["id"],
        )
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if needs_indexing:
        path = config.UPLOAD_DIR / f"{doc_id}.pdf"
        background.add_task(pdf_processor.index_document, doc_id, path)

    row = await db.get_document(doc_id)
    return schemas.DocumentOut(**dict(row))


# --- sessions ---------------------------------------------------------------


@router.post("/sessions", response_model=schemas.SessionOut, status_code=201)
async def create_session(
    payload: schemas.SessionIn,
    background: BackgroundTasks,
    student: asyncpg.Record = Depends(current_student),
):
    doc = await db.get_document(payload.doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Book not found.")
    if doc["status"] != "ready":
        raise HTTPException(
            status_code=409,
            detail="That book is still being indexed. Try again in a moment.",
        )

    session = await db.create_session(
        student["id"], payload.doc_id, config.QUESTIONS_PER_SESSION
    )
    background.add_task(build_session, session["id"], student["class_level"])
    return schemas.SessionOut(**dict(session))


@router.get("/sessions/{session_id}", response_model=schemas.SessionOut)
async def get_session(
    session_id: uuid.UUID, student: asyncpg.Record = Depends(current_student)
):
    """Polled by the progress bar while the questions are being written."""
    session = await owned_session(session_id, student)
    return schemas.SessionOut(**dict(session))


@router.get("/sessions/{session_id}/questions", response_model=list[schemas.QuestionOut])
async def get_questions(
    session_id: uuid.UUID, student: asyncpg.Record = Depends(current_student)
):
    session = await owned_session(session_id, student)
    if session["status"] in ("pending", "building"):
        raise HTTPException(status_code=409, detail="Still writing your questions.")

    rows = await db.get_questions(session_id)
    # correct_opt and explanation are deliberately not in QuestionOut — they
    # would otherwise sit in the page source for anyone to read.
    return [
        schemas.QuestionOut(
            id=r["id"], q_index=r["q_index"], stem=r["stem"], options=_options(r)
        )
        for r in rows
    ]


@router.post("/sessions/{session_id}/answers", response_model=schemas.AnswerOut)
async def submit_answer(
    session_id: uuid.UUID,
    payload: schemas.AnswerIn,
    student: asyncpg.Record = Depends(current_student),
):
    """Grade one answer. A comparison, not an LLM call."""
    await owned_session(session_id, student)

    question = await db.get_question(payload.question_id)
    if question is None or question["session_id"] != session_id:
        raise HTTPException(status_code=404, detail="Question not found.")

    is_correct = payload.choice == question["correct_opt"]
    await db.record_response(question["id"], payload.choice, is_correct)

    return schemas.AnswerOut(
        question_id=question["id"],
        is_correct=is_correct,
        correct_opt=question["correct_opt"],
        explanation=question["explanation"],
        source_page=question["source_page"],
    )


@router.get("/sessions/{session_id}/result", response_model=schemas.ResultOut)
async def get_result(
    session_id: uuid.UUID, student: asyncpg.Record = Depends(current_student)
):
    session = await owned_session(session_id, student)
    questions = await db.get_questions(session_id)
    responses = await db.get_responses(session_id)

    items = []
    score = 0
    for q in questions:
        resp = responses.get(q["id"])
        if resp is not None and resp["is_correct"]:
            score += 1
        items.append(
            schemas.ReviewItem(
                id=q["id"],
                q_index=q["q_index"],
                stem=q["stem"],
                options=_options(q),
                correct_opt=q["correct_opt"],
                chosen_opt=resp["chosen_opt"] if resp else None,
                is_correct=resp["is_correct"] if resp else None,
                explanation=q["explanation"],
                source_page=q["source_page"],
            )
        )

    return schemas.ResultOut(
        session_id=session["id"],
        score=score,
        total=len(questions),
        answered=len(responses),
        questions=items,
    )


# --- explain ----------------------------------------------------------------


@router.post("/explain", response_model=schemas.ExplainOut)
async def explain(
    payload: schemas.ExplainIn, student: asyncpg.Record = Depends(current_student)
):
    question = await db.get_question(payload.question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    if question["student_id"] != student["id"]:
        raise HTTPException(status_code=403, detail="That isn't your question.")

    answer, sources = await explain_mod.explain(question, student["class_level"])
    return schemas.ExplainOut(answer=answer, sources=sources)
