"""The 'tell me more' RAG loop.

Kept deliberately small: MCQs are graded by comparison, so this is the only
place an LLM is asked to talk about an answer.
"""

from __future__ import annotations

import asyncio

from app import db
from app.llm import get_chat_llm, get_embeddings

PROMPT = """A Class {class_level} student is asking about this question:

QUESTION: {stem}
CORRECT ANSWER: {answer}

Explain the answer in 2-3 sentences using only the textbook extracts below.
Reply as JSON: {{"answer": "..."}}

EXTRACTS:
{context}"""


async def explain(question, class_level: int) -> tuple[str, list[str]]:
    """Return (explanation, source snippets) for a question the student answered."""
    embeddings = get_embeddings()
    vector = await asyncio.to_thread(embeddings.embed_query, question["stem"])
    chunks = await db.search_chunks(question["doc_id"], vector, k=3)

    context = "\n\n".join(c["content"] for c in chunks)
    correct = question[f"opt_{question['correct_opt']}"]

    llm = get_chat_llm()
    raw = await asyncio.to_thread(
        llm.invoke,
        PROMPT.format(
            class_level=class_level,
            stem=question["stem"],
            answer=correct,
            context=context,
        ),
    )
    text = raw if isinstance(raw, str) else getattr(raw, "content", str(raw))

    import json

    try:
        answer = json.loads(text).get("answer", text)
    except (json.JSONDecodeError, AttributeError):
        answer = text.strip()

    return answer, [c["content"][:300] for c in chunks]
