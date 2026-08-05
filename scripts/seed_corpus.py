"""Index the textbooks in corpus/ so every student can see them.

Layout:
    corpus/class9/science/ch08-motion.pdf
    corpus/class10/science/ch01-chemical-reactions.pdf
           ^^^^^^  ^^^^^^^  ^^^^^^^^^^^^^^^^
           class   subject  chapter (the filename)

NCERT PDFs are free to download from https://ncert.nic.in/textbook.php.
The corpus/ folder is gitignored, so textbook files never enter the repo.

Usage:
    python scripts/seed_corpus.py
    python scripts/seed_corpus.py --force    # re-index even if already ready
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
load_dotenv()

from app import config, db, pdf_processor  # noqa: E402

CLASS_DIR = re.compile(r"^class(\d+)$", re.IGNORECASE)


def prettify(stem: str) -> str:
    """'ch08-motion' -> 'Ch08 Motion'"""
    return re.sub(r"[-_]+", " ", stem).strip().title()


def discover(root: Path) -> list[tuple[Path, int, str, str]]:
    """Find (path, class_level, subject, chapter) under corpus/."""
    found = []
    for pdf in sorted(root.rglob("*.pdf")):
        rel = pdf.relative_to(root)
        if len(rel.parts) < 2:
            print(f"  skipping {rel} — expected corpus/<class>/<subject>/file.pdf")
            continue

        match = CLASS_DIR.match(rel.parts[0])
        if not match:
            print(f"  skipping {rel} — top folder should be like 'class9'")
            continue

        class_level = int(match.group(1))
        if class_level not in (9, 10):
            print(f"  skipping {rel} — only Class 9 and 10 are supported")
            continue

        subject = rel.parts[1].replace("-", " ").title()
        found.append((pdf, class_level, subject, prettify(pdf.stem)))
    return found


async def main(force: bool) -> int:
    root = config.CORPUS_DIR
    if not root.exists():
        print(f"No corpus directory at {root}")
        print("Create corpus/class9/science/ and drop chapter PDFs in it.")
        return 1

    books = discover(root)
    if not books:
        print(f"No PDFs found under {root}")
        return 1

    await db.init_pool()
    try:
        for path, class_level, subject, chapter in books:
            data = path.read_bytes()
            try:
                doc_id, needs_indexing = await pdf_processor.ingest(
                    data,
                    path.name,
                    class_level=class_level,
                    subject=subject,
                    chapter=chapter,
                    source="seed",
                    owner_id=None,
                )
            except pdf_processor.UploadError as exc:
                print(f"  ✗ {path.name}: {exc}")
                continue

            if not needs_indexing and not force:
                print(f"  · {chapter} (Class {class_level}, {subject}) — already indexed")
                continue

            print(f"  … {chapter} (Class {class_level}, {subject}) — indexing")
            n = await pdf_processor.index_document(
                doc_id, config.UPLOAD_DIR / f"{doc_id}.pdf"
            )
            print(f"  ✓ {chapter} — {n} passages")
    finally:
        await db.close_pool()

    print("\nDone. Students in those classes will see these books in their library.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force", action="store_true", help="re-index books that are already ready"
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.force)))
