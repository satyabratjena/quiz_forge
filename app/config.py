"""Central configuration for QuizForge.

Every module reads its settings from here rather than calling os.getenv()
directly, so there is exactly one place to change a model name or a threshold.
"""

import os
from pathlib import Path

# --- Ollama (local, free) ---------------------------------------------------
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_CHAT_MODEL = os.getenv("OLLAMA_CHAT_MODEL", "llama3.1:8b")
OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")

# Dimensionality of OLLAMA_EMBED_MODEL. Must match vector(N) in sql/schema.sql;
# changing the embedding model means changing this and reindexing everything.
EMBED_DIM = int(os.getenv("EMBED_DIM", "768"))

# Swap Ollama for deterministic in-process fakes. Used by the test suite and CI,
# where no model server is available. See app/llm.py.
FAKE_PROVIDERS = os.getenv("QUIZFORGE_FAKE_PROVIDERS", "") == "1"

# --- Supabase / Postgres ----------------------------------------------------
# Use the *session pooler* connection string from Supabase
# (Project Settings -> Database -> Connection string -> Session pooler).
DATABASE_URL = os.getenv("TEST_DATABASE_URL") or os.getenv("SUPABASE_DB_URL", "")

# --- Paths ------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", BASE_DIR / "uploads"))
CORPUS_DIR = Path(os.getenv("CORPUS_DIR", BASE_DIR / "corpus"))
SCHEMA_PATH = BASE_DIR / "sql" / "schema.sql"

# --- Quiz behaviour ---------------------------------------------------------
QUESTIONS_PER_SESSION = int(os.getenv("QUESTIONS_PER_SESSION", "10"))

# Cosine similarity at or above which two question stems are "the same question".
# 0.85 rejects paraphrases while still allowing two genuinely different questions
# about the same paragraph.
DEDUP_COSINE_THRESHOLD = float(os.getenv("DEDUP_COSINE_THRESHOLD", "0.85"))

# Attempts per bucket before falling back to any unused chunk.
MAX_ATTEMPTS_PER_BUCKET = 4

# Retries when the model returns unparseable JSON.
MAX_JSON_RETRIES = 3

CHUNK_SIZE = 800
CHUNK_OVERLAP = 100

# --- Uploads ----------------------------------------------------------------
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "40"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

# --- Web --------------------------------------------------------------------
SECRET_KEY = os.getenv("SECRET_KEY", "dev-insecure-change-me")

# Comma-separated origins for a future JS frontend, e.g. "http://localhost:3000".
# Empty by default: the Jinja frontend is same-origin and needs no CORS.
ALLOWED_ORIGINS = [
    o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()
]
