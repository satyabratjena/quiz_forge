"""Shared FastAPI dependencies: who is asking, and may they."""

from __future__ import annotations

import uuid

import asyncpg
from fastapi import HTTPException, Request, status

from app import db

COOKIE_KEY = "student_id"


async def optional_student(request: Request) -> asyncpg.Record | None:
    """The signed-in student, or None. Never raises."""
    raw = request.session.get(COOKIE_KEY)
    if not raw:
        return None
    try:
        return await db.get_student(uuid.UUID(str(raw)))
    except (ValueError, TypeError):
        return None


async def current_student(request: Request) -> asyncpg.Record:
    """The signed-in student, or 401.

    Web routes catch this and redirect to the start page; API routes let it
    surface as JSON so a future JS client can react to it.
    """
    student = await optional_student(request)
    if student is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tell us your name and class first.",
        )
    return student


async def owned_session(session_id: uuid.UUID, student: asyncpg.Record) -> asyncpg.Record:
    """Fetch a session, refusing to serve one belonging to someone else.

    Without this check a session URL is a public link to another student's quiz,
    answers included.
    """
    session = await db.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    if session["student_id"] != student["id"]:
        raise HTTPException(status_code=403, detail="That isn't your quiz.")
    return session
