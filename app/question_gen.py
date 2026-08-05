"""Turn one textbook passage into one validated multiple-choice question."""

from __future__ import annotations

import asyncio
import json
import random
import re

from pydantic import BaseModel, Field, ValidationError, field_validator

from app import config
from app.llm import get_chat_llm

LETTERS = ("a", "b", "c", "d")

PROMPT = """You are setting a multiple-choice question for a CBSE Class {class_level} student.

Rules:
- Use ONLY the passage below. Do not use outside knowledge.
- Write exactly 4 options. Exactly one is correct.
- The three wrong options must be plausible and drawn from the same topic, so
  they cannot be eliminated without reading the passage.
- Keep the question answerable from the passage alone.
- Explanation: one or two sentences saying why the answer is right.
- Reply with JSON only, in exactly this shape:
{{"stem": "...", "options": ["...", "...", "...", "..."], "correct_index": 0, "explanation": "..."}}

PASSAGE:
{passage}"""


class MCQ(BaseModel):
    stem: str = Field(min_length=8)
    options: list[str]
    correct_index: int
    explanation: str = ""

    @field_validator("options")
    @classmethod
    def _four_distinct(cls, v: list[str]) -> list[str]:
        cleaned = [o.strip() for o in v if o and o.strip()]
        if len(cleaned) != 4:
            raise ValueError("need exactly 4 non-empty options")
        if len({o.lower() for o in cleaned}) != 4:
            raise ValueError("options must be distinct")
        return cleaned

    @field_validator("correct_index")
    @classmethod
    def _in_range(cls, v: int) -> int:
        if not 0 <= v <= 3:
            raise ValueError("correct_index must be 0-3")
        return v


class GeneratedQuestion(BaseModel):
    """An MCQ with options shuffled and the answer expressed as a letter."""

    stem: str
    options: list[str]
    correct_opt: str
    explanation: str


def _extract_json(raw: str) -> dict:
    """Parse the model's reply, tolerating fenced or prose-wrapped JSON."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


def _shuffle(mcq: MCQ) -> GeneratedQuestion:
    """Move the answer to a random slot.

    Models have a strong habit of putting the correct option first; without this
    a student could score 10/10 by always picking A.
    """
    correct_text = mcq.options[mcq.correct_index]
    options = list(mcq.options)
    random.shuffle(options)
    return GeneratedQuestion(
        stem=mcq.stem.strip(),
        options=options,
        correct_opt=LETTERS[options.index(correct_text)],
        explanation=mcq.explanation.strip(),
    )


def _generate_sync(passage: str, class_level: int) -> GeneratedQuestion:
    llm = get_chat_llm()
    prompt = PROMPT.format(class_level=class_level, passage=passage)

    last_error: Exception | None = None
    for _ in range(config.MAX_JSON_RETRIES):
        try:
            raw = llm.invoke(prompt)
            # Ollama returns a str; ChatModels would return a message object.
            text = raw if isinstance(raw, str) else getattr(raw, "content", str(raw))
            return _shuffle(MCQ.model_validate(_extract_json(text)))
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            last_error = exc

    raise ValueError(f"Model did not return a usable MCQ: {last_error}")


async def generate_question(passage: str, class_level: int) -> GeneratedQuestion:
    """Generate one MCQ from one passage, off the event loop."""
    return await asyncio.to_thread(_generate_sync, passage, class_level)
