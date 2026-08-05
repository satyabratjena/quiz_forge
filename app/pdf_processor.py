"""PDF ingestion: bytes in, embedded chunks in Postgres out.

Identity is the sha256 of the file contents, so the same textbook uploaded
twice is one document and is never re-embedded.
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import fitz  # PyMuPDF
from langchain.text_splitter import RecursiveCharacterTextSplitter

from app import config, db
from app.llm import get_embeddings

PDF_MAGIC = b"%PDF-"


class UploadError(ValueError):
    """A PDF we refuse to accept, with a message safe to show the student."""


def content_id(data: bytes) -> str:
    """Document id = sha256 of the bytes.

    The old scheme hashed filename+size, so two unrelated PDFs that happened to
    share both collided onto one index.
    """
    return hashlib.sha256(data).hexdigest()


def validate_pdf(data: bytes, filename: str) -> None:
    if not data:
        raise UploadError("That file is empty.")
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise UploadError(f"PDFs must be under {config.MAX_UPLOAD_MB} MB.")
    if not data.startswith(PDF_MAGIC):
        # Checking the magic bytes, not just the extension — a .pdf suffix
        # proves nothing about the contents.
        raise UploadError("That doesn't look like a PDF file.")
    if not filename.lower().endswith(".pdf"):
        raise UploadError("Only .pdf files are accepted.")


def safe_title(filename: str) -> str:
    """A display name with any path components stripped."""
    return Path(filename.replace("\\", "/")).name or "Untitled.pdf"


def store_pdf(data: bytes, doc_id: str) -> Path:
    """Write the upload under a hashed name.

    The client-supplied filename never touches the filesystem, so a name like
    `../../evil.pdf` cannot escape the upload directory.
    """
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = config.UPLOAD_DIR / f"{doc_id}.pdf"
    if not dest.exists():
        dest.write_bytes(data)
    return dest


def extract_pages(pdf_path: str | Path) -> list[tuple[int, str]]:
    """[(page_number, text)] with 1-based page numbers, blanks dropped."""
    with fitz.open(pdf_path) as doc:
        return [
            (i, text)
            for i, page in enumerate(doc, start=1)
            if (text := page.get_text().strip())
        ]


def chunk_pages(pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Split page by page so every chunk keeps the page it came from.

    That page number is what lets an explanation cite where in the book the
    answer lives.
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=config.CHUNK_SIZE, chunk_overlap=config.CHUNK_OVERLAP
    )
    out: list[tuple[int, str]] = []
    for page_no, text in pages:
        for piece in splitter.split_text(text):
            if piece.strip():
                out.append((page_no, piece.strip()))
    return out


def _build_rows(pdf_path: Path) -> list[tuple[int, int, str, list[float]]]:
    """Blocking: extract, chunk, embed. Runs in a worker thread."""
    pages = extract_pages(pdf_path)
    chunks = chunk_pages(pages)
    if not chunks:
        raise UploadError(
            "No text found in that PDF. Scanned images need OCR before upload."
        )

    embeddings = get_embeddings()
    vectors = embeddings.embed_documents([c for _, c in chunks])
    return [
        (idx, page, content, vector)
        for idx, ((page, content), vector) in enumerate(zip(chunks, vectors, strict=True))
    ]


async def index_document(doc_id: str, pdf_path: Path) -> int:
    """Embed a stored PDF into the chunks table. Returns the chunk count.

    The extract/chunk/embed work is CPU-bound and calls a blocking HTTP client,
    so it runs in a thread — previously this happened inline in the request
    handler and froze every other request for the duration.
    """
    await db.set_document_status(doc_id, "indexing")
    try:
        rows = await asyncio.to_thread(_build_rows, pdf_path)
        # Re-indexing replaces rather than appends, so a retry after a partial
        # failure cannot leave duplicate chunks behind.
        await db.delete_chunks(doc_id)
        await db.insert_chunks(doc_id, rows)
    except Exception as exc:
        await db.set_document_status(doc_id, "failed", error=str(exc))
        raise

    await db.set_document_status(doc_id, "ready", n_chunks=len(rows))
    return len(rows)


async def ingest(
    data: bytes,
    filename: str,
    *,
    class_level: int,
    subject: str | None = None,
    chapter: str | None = None,
    source: str = "upload",
    owner_id=None,
) -> tuple[str, bool]:
    """Validate, store, register. Returns (doc_id, needs_indexing)."""
    validate_pdf(data, filename)
    doc_id = content_id(data)
    store_pdf(data, doc_id)

    doc, created = await db.upsert_document(
        doc_id,
        title=chapter or safe_title(filename),
        class_level=class_level,
        subject=subject,
        chapter=chapter,
        source=source,
        owner_id=owner_id,
    )

    # Already indexed and healthy? Nothing to do — this is the cheap re-upload
    # path, and it is why the id is content-based.
    needs_indexing = created or doc["status"] in ("pending", "failed")
    return doc_id, needs_indexing
