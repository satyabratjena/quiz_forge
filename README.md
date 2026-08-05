# ⚡ QuizForge

[![CI](https://github.com/USER/REPO/actions/workflows/ci.yml/badge.svg)](https://github.com/USER/REPO/actions/workflows/ci.yml)

**A study tool for CBSE Class 9 and 10.** A student picks a textbook chapter and gets
10 multiple-choice questions generated from it — and across every session they ever
take, they never see the same question twice.

The questions are written by a local LLM from passages retrieved out of the actual
textbook (a RAG pipeline), so they stay inside the syllabus instead of drifting into
whatever the model happens to remember.

Runs entirely on free infrastructure: **Ollama** on your own machine for the model,
**Supabase's free tier** for storage and vector search.

> Replace `USER/REPO` in the badge above with your GitHub path once you've pushed.

---

## How it works

```
Start (name + class) ──► Library (seeded textbooks + your own uploads)
                              │
                              ├─ upload a PDF ──► extract text (PyMuPDF)
                              │                   split into passages
                              │                   embed each one (Ollama)
                              │                   store ──► Supabase pgvector
                              │
                              └─ start a quiz ─► session builder (background)
                                                    │ pick 10 passages spread
                                                    │   across the whole chapter
                                                    │ write an MCQ from each
                                                    │ reject anything you've
                                                    │   already been asked
                                                    ▼
                                        10 questions ──► auto-graded, with
                                                         explanations + page cites
```

| Step | What does it |
|---|---|
| Read the PDF | PyMuPDF, page by page so every passage keeps its page number |
| Turn text into vectors | Ollama `nomic-embed-text` (768 dimensions) |
| Store and search | Supabase Postgres + `pgvector`, HNSW cosine index |
| Write the questions | Ollama `llama3.1:8b`, constrained to JSON |
| Grade the answers | Plain comparison — no LLM needed for MCQs |

Question generation happens **up front**, as a background job with a progress bar.
On a local model that takes a minute, and it buys two things: no pause between
questions, and each new question can be checked against the others in the same batch.

## Why questions never repeat

This is the part that actually takes work. Three layers, cheapest first:

1. **Exact match** — the question text is lowercased, stripped of punctuation, and
   hashed. Catches literal repeats instantly.
2. **Semantic match** — the question is embedded and compared by cosine similarity
   against every question this student has already been asked on this book. Anything
   at or above `0.85` is treated as the same question. This is what catches
   *"What is the SI unit of force?"* versus *"Force is measured in which unit?"* —
   two questions that share almost no words.
3. **Within the batch** — candidates are also checked against the questions already
   accepted for the session being built, before any of them reach the database.

**It's scoped per student, not per book.** Asha and Ravi can independently be asked
the same question — that's correct. What matters is that neither of them sees it
twice. A shared per-book history would mean one student's studying starves the next.

When a book genuinely runs out of unseen material, the session comes back as
`partial` and says so, rather than pretending something broke.

## Tech stack

| | | Cost |
|---|---|---|
| API | FastAPI + Uvicorn | free (OSS) |
| LLM + embeddings | Ollama (`llama3.1:8b`, `nomic-embed-text`) | free, runs locally |
| Database + vectors | Supabase Postgres + pgvector | free tier (500 MB) |
| PDF parsing | PyMuPDF | free (OSS) |
| Frontend | Jinja2 + vanilla JS | free (OSS) |
| CI | GitHub Actions | free |
| | | **Total: ₹0** |

No paid API keys anywhere. The workload is text and 768-float vectors, which sits
comfortably inside Supabase's free 500 MB.

---

## Quickstart

**You'll need:** Python 3.11+, [Ollama](https://ollama.com/download), and a free
[Supabase](https://supabase.com) account.

**1. Clone and install**

```bash
git clone <your-repo-url> quizforge && cd quizforge
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

**2. Pull the models** (~5 GB, one time)

```bash
ollama pull nomic-embed-text     # embeddings
ollama pull llama3.1:8b          # question generation
```

Leave `ollama serve` running (on macOS/Windows the desktop app does this for you).

**3. Set up Supabase**

- Create a new project at [supabase.com](https://supabase.com).
- Open **SQL Editor → New query**, paste the whole of [`sql/schema.sql`](sql/schema.sql),
  and hit **Run**. It's idempotent, so re-running it later is safe.
- Go to **Project Settings → Database → Connection string** and copy the
  **Session pooler** string. *(Not the direct connection — see troubleshooting.)*

**4. Configure**

```bash
cp .env.example .env
```

Put the pooler string in `SUPABASE_DB_URL`, with your database password
substituted in, and set a real `SECRET_KEY`:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

**5. Run**

```bash
uvicorn app.main:app --reload
```

Open <http://localhost:8000>, enter a name, pick a class, and upload a PDF.

## Adding textbooks

Seeded textbooks appear in the library for **every** student in that class, so
teachers don't have to make each student upload their own copy.

Drop PDFs into `corpus/` using this layout:

```
corpus/
  class9/
    science/
      ch08-motion.pdf
      ch12-sound.pdf
  class10/
    science/
      ch01-chemical-reactions.pdf
```

Then index them:

```bash
python scripts/seed_corpus.py
```

The folder name (`class9`) sets the class, the next folder (`science`) sets the
subject, and the filename becomes the chapter title. Re-running skips books already
indexed; pass `--force` to rebuild.

NCERT textbook PDFs are free to download from
[ncert.nic.in/textbook.php](https://ncert.nic.in/textbook.php). `corpus/` is
gitignored, so textbook files never end up in your repo.

## API

Everything the app does is available as JSON at `/api/*`. The HTML pages are
just clients of it — which means you can point a React or Next.js frontend at this
backend without changing a line of it. Interactive schema at
<http://localhost:8000/docs>.

| Route | Purpose |
|---|---|
| `POST /api/students` | Register a student, set the session cookie |
| `GET /api/me` | Who is signed in |
| `GET /api/documents` | Books available to this student |
| `POST /api/documents` | Upload a PDF (indexed in the background) |
| `GET /api/documents/{id}` | Indexing status |
| `POST /api/sessions` | Start a quiz — kicks off the builder |
| `GET /api/sessions/{id}` | Build progress, for the progress bar |
| `GET /api/sessions/{id}/questions` | The 10 MCQs (**answers withheld**) |
| `POST /api/sessions/{id}/answers` | Submit one answer, get graded |
| `GET /api/sessions/{id}/result` | Score and full review |
| `POST /api/explain` | RAG "tell me more" on a question |

To run a separate JS frontend, set `ALLOWED_ORIGINS=http://localhost:3000` in `.env`
and use `credentials: 'include'` in your fetch calls. `static/main.js` is a small
wrapper showing the shape.

## Running tests

The suite runs against a real Postgres with pgvector — the same `sql/schema.sql`
you deploy — with only the model calls stubbed out, so the SQL and the dedup
queries are genuinely exercised.

```bash
pip install -r requirements-dev.txt
docker run -d --name qf-pg -e POSTGRES_PASSWORD=postgres -p 5433:5432 pgvector/pgvector:pg16

TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/postgres \
QUIZFORGE_FAKE_PROVIDERS=1 pytest -q
```

No Ollama needed, no Supabase credentials needed. GitHub Actions runs exactly this
on every push, using a pgvector service container and **no secrets at all**.

## Project structure

```
app/
  config.py           every setting, in one place
  db.py               asyncpg pool + all SQL
  llm.py              the only place Ollama is constructed (plus test fakes)
  pdf_processor.py    PDF -> pages -> passages -> embeddings -> Postgres
  question_gen.py     one passage -> one validated MCQ
  dedup.py            the never-repeat logic
  session_builder.py  background job that builds a 10-question session
  explain.py          the "tell me more" RAG loop
  deps.py             who's asking, and whether it's their quiz
  schemas.py          API request/response models
  api/routes.py       the JSON API — the whole product surface
  web/routes.py       HTML pages, and nothing else
sql/schema.sql        run this in Supabase
scripts/seed_corpus.py
templates/            start, library, quiz, result
static/main.js        API client used by every page
tests/                pytest, against real pgvector
```

## Troubleshooting

**`connection refused` on port 11434** — Ollama isn't running. Start the desktop app,
or `ollama serve`. Check with `curl http://localhost:11434/api/tags`.

**Database connection hangs or times out** — you're probably using Supabase's
*direct* connection string (`db.<ref>.supabase.co`), which often can't be reached
from home networks. Use the **Session pooler** string instead, from
Project Settings → Database.

**`type "vector" does not exist`** — `sql/schema.sql` hasn't been run against your
project. Paste it into the Supabase SQL editor and run it. The app also issues
`CREATE EXTENSION IF NOT EXISTS vector` at startup, so this usually means it's
pointed at the wrong database.

**"No text found in that PDF"** — the file is scanned page images with no text
layer. It needs OCR before QuizForge can use it.

**Question generation is slow** — expected on CPU: `llama3.1:8b` takes a few seconds
per question, so a 10-question session takes a minute or two. That's why the build
runs up front behind a progress bar. A smaller model (`OLLAMA_CHAT_MODEL=llama3.2:3b`)
is faster but writes weaker distractors.

**Sessions come back `partial`** — you've genuinely worked through most of that
chapter. Add more chapters, or try another book.

## Roadmap

- React frontend against the existing API
- Difficulty tiers (easy / medium / hard) per question
- More subjects: Maths, Social Science
- Teacher view: class-wide weak topics

## License

MIT
