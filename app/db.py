"""Supabase/Postgres data layer.

Raw SQL over an asyncpg pool — no ORM. The queries are few, and the pgvector
`<=>` operator (which is the whole point of the dedup design) is clearer written
out than wrapped.
"""

from __future__ import annotations

import asyncpg
from pgvector.asyncpg import register_vector

from app import config

_pool: asyncpg.Pool | None = None


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Teach each new connection about the `vector` type."""
    await register_vector(conn)


async def init_pool(dsn: str | None = None) -> asyncpg.Pool:
    global _pool
    if _pool is not None:
        return _pool

    dsn = dsn or config.DATABASE_URL
    if not dsn:
        raise RuntimeError(
            "No database URL. Set SUPABASE_DB_URL in .env — copy the "
            "'Session pooler' connection string from Supabase -> Project "
            "Settings -> Database."
        )

    # The `vector` type must exist before any connection tries to register a
    # codec for it, so this runs on a throwaway connection first. It is a no-op
    # on an already-set-up database.
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    finally:
        await conn.close()

    _pool = await asyncpg.create_pool(
        dsn, min_size=1, max_size=10, init=_init_connection
    )
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool not initialised; call init_pool() first.")
    return _pool


async def apply_schema(pool: asyncpg.Pool | None = None) -> None:
    """Run sql/schema.sql. Idempotent — used by tests and by local setup."""
    pool = pool or get_pool()
    sql = config.SCHEMA_PATH.read_text(encoding="utf-8")
    async with pool.acquire() as conn:
        await conn.execute(sql)


# --- students ---------------------------------------------------------------


async def create_student(name: str, class_level: int) -> asyncpg.Record:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow(
            """
            INSERT INTO students (name, class_level) VALUES ($1, $2)
            RETURNING id, name, class_level
            """,
            name,
            class_level,
        )


async def get_student(student_id) -> asyncpg.Record | None:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow(
            "SELECT id, name, class_level FROM students WHERE id = $1", student_id
        )


# --- documents --------------------------------------------------------------


async def upsert_document(
    doc_id: str,
    title: str,
    class_level: int,
    subject: str | None,
    chapter: str | None,
    source: str,
    owner_id=None,
) -> tuple[asyncpg.Record, bool]:
    """Insert a document, or return the existing one.

    Returns (row, created). `created` is False when this exact file (same
    sha256) has already been indexed, which is how re-uploads stay cheap.
    """
    async with get_pool().acquire() as conn:
        existing = await conn.fetchrow(
            "SELECT * FROM documents WHERE id = $1", doc_id
        )
        if existing is not None:
            return existing, False

        row = await conn.fetchrow(
            """
            INSERT INTO documents
                (id, title, class_level, subject, chapter, source, owner_id, status)
            VALUES ($1, $2, $3, $4, $5, $6, $7, 'pending')
            RETURNING *
            """,
            doc_id,
            title,
            class_level,
            subject,
            chapter,
            source,
            owner_id,
        )
        return row, True


async def set_document_status(
    doc_id: str, status: str, *, n_chunks: int | None = None, error: str | None = None
) -> None:
    async with get_pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE documents
               SET status = $2,
                   n_chunks = COALESCE($3, n_chunks),
                   error = $4
             WHERE id = $1
            """,
            doc_id,
            status,
            n_chunks,
            error,
        )


async def get_document(doc_id: str) -> asyncpg.Record | None:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow("SELECT * FROM documents WHERE id = $1", doc_id)


async def list_documents(class_level: int, owner_id) -> list[asyncpg.Record]:
    """Seeded books for this class, plus this student's own uploads."""
    async with get_pool().acquire() as conn:
        return await conn.fetch(
            """
            SELECT * FROM documents
             WHERE class_level = $1
               AND (source = 'seed' OR owner_id = $2)
             ORDER BY source DESC, subject NULLS LAST, chapter NULLS LAST, title
            """,
            class_level,
            owner_id,
        )


# --- chunks -----------------------------------------------------------------


async def insert_chunks(doc_id: str, rows: list[tuple[int, int | None, str, list[float]]]) -> None:
    """rows: (idx, page, content, embedding)."""
    async with get_pool().acquire() as conn:
        await conn.executemany(
            """
            INSERT INTO chunks (doc_id, idx, page, content, embedding)
            VALUES ($1, $2, $3, $4, $5)
            """,
            [(doc_id, idx, page, content, emb) for idx, page, content, emb in rows],
        )


async def delete_chunks(doc_id: str) -> None:
    async with get_pool().acquire() as conn:
        await conn.execute("DELETE FROM chunks WHERE doc_id = $1", doc_id)


async def get_chunks(doc_id: str) -> list[asyncpg.Record]:
    async with get_pool().acquire() as conn:
        return await conn.fetch(
            "SELECT id, idx, page, content FROM chunks WHERE doc_id = $1 ORDER BY idx",
            doc_id,
        )


async def search_chunks(doc_id: str, embedding: list[float], k: int = 3) -> list[asyncpg.Record]:
    """Nearest chunks by cosine distance — the retrieval half of the RAG loop."""
    async with get_pool().acquire() as conn:
        return await conn.fetch(
            """
            SELECT id, page, content, 1 - (embedding <=> $2) AS similarity
              FROM chunks
             WHERE doc_id = $1 AND embedding IS NOT NULL
             ORDER BY embedding <=> $2
             LIMIT $3
            """,
            doc_id,
            embedding,
            k,
        )


# --- sessions ---------------------------------------------------------------


async def create_session(student_id, doc_id: str, total: int) -> asyncpg.Record:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow(
            """
            INSERT INTO sessions (student_id, doc_id, total) VALUES ($1, $2, $3)
            RETURNING *
            """,
            student_id,
            doc_id,
            total,
        )


async def get_session(session_id) -> asyncpg.Record | None:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow("SELECT * FROM sessions WHERE id = $1", session_id)


async def set_session_status(
    session_id, status: str, *, progress: int | None = None, error: str | None = None
) -> None:
    async with get_pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE sessions
               SET status = $2, progress = COALESCE($3, progress), error = $4
             WHERE id = $1
            """,
            session_id,
            status,
            progress,
            error,
        )


async def bump_session_progress(session_id) -> None:
    async with get_pool().acquire() as conn:
        await conn.execute(
            "UPDATE sessions SET progress = progress + 1 WHERE id = $1", session_id
        )


# --- questions --------------------------------------------------------------


async def insert_question(
    session_id,
    chunk_id: int | None,
    q_index: int,
    stem: str,
    options: list[str],
    correct_opt: str,
    explanation: str | None,
    source_page: int | None,
    norm_hash: str,
    embedding: list[float],
) -> asyncpg.Record:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow(
            """
            INSERT INTO questions
                (session_id, chunk_id, q_index, stem, opt_a, opt_b, opt_c, opt_d,
                 correct_opt, explanation, source_page, norm_hash, embedding)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
            RETURNING *
            """,
            session_id,
            chunk_id,
            q_index,
            stem,
            options[0],
            options[1],
            options[2],
            options[3],
            correct_opt,
            explanation,
            source_page,
            norm_hash,
            embedding,
        )


async def get_questions(session_id) -> list[asyncpg.Record]:
    async with get_pool().acquire() as conn:
        return await conn.fetch(
            "SELECT * FROM questions WHERE session_id = $1 ORDER BY q_index", session_id
        )


async def get_question(question_id: int) -> asyncpg.Record | None:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow(
            """
            SELECT q.*, s.student_id, s.doc_id
              FROM questions q JOIN sessions s ON s.id = q.session_id
             WHERE q.id = $1
            """,
            question_id,
        )


# --- dedup ------------------------------------------------------------------


async def has_exact_duplicate(student_id, doc_id: str, norm_hash: str) -> bool:
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT 1 FROM questions q JOIN sessions s ON s.id = q.session_id
             WHERE s.student_id = $1 AND s.doc_id = $2 AND q.norm_hash = $3
             LIMIT 1
            """,
            student_id,
            doc_id,
            norm_hash,
        )
        return row is not None


async def has_similar_question(
    student_id, doc_id: str, embedding: list[float], threshold: float
) -> bool:
    """True if this student has already seen a question this close, on this book.

    Scoped to the student on purpose: two students may independently be asked
    the same thing, they just never see it twice themselves.
    """
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT 1 FROM questions q JOIN sessions s ON s.id = q.session_id
             WHERE s.student_id = $1
               AND s.doc_id = $2
               AND q.embedding IS NOT NULL
               AND 1 - (q.embedding <=> $3) >= $4
             LIMIT 1
            """,
            student_id,
            doc_id,
            embedding,
            threshold,
        )
        return row is not None


# --- responses --------------------------------------------------------------


async def record_response(question_id: int, chosen_opt: str, is_correct: bool) -> None:
    async with get_pool().acquire() as conn:
        await conn.execute(
            """
            INSERT INTO responses (question_id, chosen_opt, is_correct)
            VALUES ($1, $2, $3)
            ON CONFLICT (question_id)
            DO UPDATE SET chosen_opt = EXCLUDED.chosen_opt,
                          is_correct = EXCLUDED.is_correct,
                          answered_at = now()
            """,
            question_id,
            chosen_opt,
            is_correct,
        )


async def get_responses(session_id) -> dict[int, asyncpg.Record]:
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT r.* FROM responses r JOIN questions q ON q.id = r.question_id
             WHERE q.session_id = $1
            """,
            session_id,
        )
    return {r["question_id"]: r for r in rows}
