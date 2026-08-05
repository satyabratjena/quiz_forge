"""Response models for /api/*.

Every endpoint declares one, so the OpenAPI schema at /docs is accurate enough
to generate a JS client from. Note what QuestionOut leaves out: correct_opt and
explanation never reach the browser before the student answers.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class StudentIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    class_level: int = Field(ge=9, le=10)


class StudentOut(BaseModel):
    id: uuid.UUID
    name: str
    class_level: int


class DocumentOut(BaseModel):
    id: str
    title: str
    class_level: int
    subject: str | None = None
    chapter: str | None = None
    source: str
    status: str
    n_chunks: int
    error: str | None = None


class SessionIn(BaseModel):
    doc_id: str


class SessionOut(BaseModel):
    id: uuid.UUID
    doc_id: str
    status: str
    progress: int
    total: int
    error: str | None = None


class QuestionOut(BaseModel):
    """A question as the student sees it — no answer, no explanation."""

    id: int
    q_index: int
    stem: str
    options: dict[str, str]  # {"a": "...", "b": "...", ...}


class AnswerIn(BaseModel):
    question_id: int
    choice: str = Field(pattern="^[abcd]$")


class AnswerOut(BaseModel):
    question_id: int
    is_correct: bool
    correct_opt: str
    explanation: str | None = None
    source_page: int | None = None


class ReviewItem(BaseModel):
    id: int
    q_index: int
    stem: str
    options: dict[str, str]
    correct_opt: str
    chosen_opt: str | None = None
    is_correct: bool | None = None
    explanation: str | None = None
    source_page: int | None = None


class ResultOut(BaseModel):
    session_id: uuid.UUID
    score: int
    total: int
    answered: int
    questions: list[ReviewItem]


class ExplainIn(BaseModel):
    question_id: int


class ExplainOut(BaseModel):
    answer: str
    sources: list[str]
