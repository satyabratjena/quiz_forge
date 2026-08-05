"""PDF ingestion: identity, chunking, embedding, idempotence."""

import pytest

from app import db, pdf_processor
from app.pdf_processor import UploadError
from tests.conftest import make_pdf_bytes


def test_doc_id_is_content_based():
    data = make_pdf_bytes()
    assert pdf_processor.content_id(data) == pdf_processor.content_id(data)
    # The old scheme hashed filename+size, so these two would have collided.
    assert pdf_processor.content_id(data) != pdf_processor.content_id(data + b" ")


def test_rejects_non_pdf_bytes():
    with pytest.raises(UploadError, match="doesn't look like a PDF"):
        pdf_processor.validate_pdf(b"not a pdf at all", "notes.pdf")


def test_rejects_wrong_extension():
    with pytest.raises(UploadError, match="Only .pdf"):
        pdf_processor.validate_pdf(make_pdf_bytes(), "notes.txt")


def test_rejects_oversize(monkeypatch):
    monkeypatch.setattr(pdf_processor.config, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(UploadError, match="under"):
        pdf_processor.validate_pdf(make_pdf_bytes(), "big.pdf")


def test_rejects_empty():
    with pytest.raises(UploadError, match="empty"):
        pdf_processor.validate_pdf(b"", "empty.pdf")


def test_chunks_keep_page_numbers():
    data = make_pdf_bytes(pages=3)
    path = pdf_processor.store_pdf(data, pdf_processor.content_id(data))
    extracted = pdf_processor.extract_pages(path)

    assert [p for p, _ in extracted] == [1, 2, 3]
    chunks = pdf_processor.chunk_pages(extracted)
    assert chunks and all(page in (1, 2, 3) for page, _ in chunks)


async def test_index_document_writes_embedded_chunks(pool):
    data = make_pdf_bytes(pages=3)
    doc_id, needs_indexing = await pdf_processor.ingest(
        data, "science.pdf", class_level=9, subject="Science"
    )
    assert needs_indexing is True

    n = await pdf_processor.index_document(
        doc_id, pdf_processor.config.UPLOAD_DIR / f"{doc_id}.pdf"
    )
    assert n > 0

    doc = await db.get_document(doc_id)
    assert doc["status"] == "ready"
    assert doc["n_chunks"] == n

    async with pool.acquire() as conn:
        missing = await conn.fetchval(
            "SELECT count(*) FROM chunks WHERE doc_id = $1 AND embedding IS NULL",
            doc_id,
        )
    assert missing == 0


async def test_reupload_is_idempotent(pool):
    data = make_pdf_bytes()
    first_id, first_needs = await pdf_processor.ingest(data, "a.pdf", class_level=9)
    await pdf_processor.index_document(
        first_id, pdf_processor.config.UPLOAD_DIR / f"{first_id}.pdf"
    )

    # Same bytes, different filename: same document, no re-indexing.
    second_id, second_needs = await pdf_processor.ingest(
        data, "renamed.pdf", class_level=9
    )
    assert second_id == first_id
    assert first_needs is True
    assert second_needs is False


async def test_reindex_replaces_rather_than_appends(pool):
    data = make_pdf_bytes()
    doc_id, _ = await pdf_processor.ingest(data, "a.pdf", class_level=9)
    path = pdf_processor.config.UPLOAD_DIR / f"{doc_id}.pdf"

    first = await pdf_processor.index_document(doc_id, path)
    second = await pdf_processor.index_document(doc_id, path)

    chunks = await db.get_chunks(doc_id)
    assert first == second == len(chunks)
