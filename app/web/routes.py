"""HTML pages.

These render templates and pass along IDs — nothing else. All data comes from
/api/* via fetch, so deleting this module and templates/ in favour of a JS app
would leave the backend untouched.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app import config
from app.deps import optional_student

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(config.BASE_DIR / "templates"))


@router.get("/", response_class=HTMLResponse)
async def start(request: Request, student=Depends(optional_student)):
    if student is not None:
        return RedirectResponse("/library", status_code=303)
    return templates.TemplateResponse(request, "start.html", {})


@router.get("/library", response_class=HTMLResponse)
async def library(request: Request, student=Depends(optional_student)):
    if student is None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request,
        "library.html",
        {"student_name": student["name"], "class_level": student["class_level"]},
    )


@router.get("/session/{session_id}", response_class=HTMLResponse)
async def quiz(request: Request, session_id: uuid.UUID, student=Depends(optional_student)):
    if student is None:
        return RedirectResponse("/", status_code=303)
    # Ownership is enforced by the API calls this page makes; the page itself
    # holds nothing but the id.
    return templates.TemplateResponse(
        request, "quiz.html", {"session_id": str(session_id)}
    )


@router.get("/session/{session_id}/result", response_class=HTMLResponse)
async def result(request: Request, session_id: uuid.UUID, student=Depends(optional_student)):
    if student is None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request, "result.html", {"session_id": str(session_id)}
    )
