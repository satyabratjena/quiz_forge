-- QuizForge schema. Run once in the Supabase SQL editor
-- (Dashboard -> SQL Editor -> New query -> paste -> Run).
-- Idempotent: safe to re-run after edits.
--
-- The test suite applies this same file to a local pgvector container, so CI
-- verifies the schema you actually deploy.

create extension if not exists vector;

-- A student. No password: they type a name and pick a class, and a signed
-- cookie carries the id. Names are not unique — two "Asha"s in Class 9 are
-- distinct rows unless they reuse the same browser.
create table if not exists students (
    id          uuid primary key default gen_random_uuid(),
    name        text not null,
    class_level int  not null check (class_level in (9, 10)),
    created_at  timestamptz not null default now()
);

-- A textbook or uploaded PDF. id is the sha256 of the file bytes, so the same
-- file uploaded twice is the same document and is never re-indexed.
create table if not exists documents (
    id          text primary key,
    title       text not null,
    class_level int  not null,
    subject     text,
    chapter     text,
    source      text not null check (source in ('seed', 'upload')),
    -- null for seeded textbooks: those are visible to every student.
    owner_id    uuid references students(id) on delete cascade,
    status      text not null default 'pending'
                check (status in ('pending', 'indexing', 'ready', 'failed')),
    error       text,
    n_chunks    int  not null default 0,
    created_at  timestamptz not null default now()
);

-- One retrievable passage. idx is its position in the document, which is what
-- lets the session builder spread 10 questions across the whole chapter.
create table if not exists chunks (
    id        bigserial primary key,
    doc_id    text not null references documents(id) on delete cascade,
    idx       int  not null,
    page      int,
    content   text not null,
    embedding vector(768)
);

-- One sitting: 10 MCQs for one student on one document.
create table if not exists sessions (
    id         uuid primary key default gen_random_uuid(),
    student_id uuid not null references students(id) on delete cascade,
    doc_id     text not null references documents(id) on delete cascade,
    status     text not null default 'pending'
               check (status in ('pending', 'building', 'ready', 'partial', 'failed')),
    progress   int  not null default 0,
    total      int  not null default 10,
    error      text,
    created_at timestamptz not null default now()
);

-- A generated MCQ. norm_hash catches exact repeats cheaply; embedding catches
-- paraphrases. Both are scoped per student at query time via sessions.
create table if not exists questions (
    id          bigserial primary key,
    session_id  uuid   not null references sessions(id) on delete cascade,
    chunk_id    bigint references chunks(id) on delete set null,
    q_index     int    not null,   -- 0..9, order within the session
    stem        text   not null,
    opt_a       text   not null,
    opt_b       text   not null,
    opt_c       text   not null,
    opt_d       text   not null,
    correct_opt char(1) not null check (correct_opt in ('a', 'b', 'c', 'd')),
    explanation text,
    source_page int,
    norm_hash   text   not null,
    embedding   vector(768),
    created_at  timestamptz not null default now()
);

-- One answer. Unique per question: a student answers each question once.
create table if not exists responses (
    id          bigserial primary key,
    question_id bigint not null unique references questions(id) on delete cascade,
    chosen_opt  char(1) not null check (chosen_opt in ('a', 'b', 'c', 'd')),
    is_correct  boolean not null,
    answered_at timestamptz not null default now()
);

-- HNSW for cosine distance (<=>): retrieval over chunks, dedup over questions.
create index if not exists chunks_embedding_idx
    on chunks using hnsw (embedding vector_cosine_ops);
create index if not exists questions_embedding_idx
    on questions using hnsw (embedding vector_cosine_ops);

create index if not exists chunks_doc_idx        on chunks (doc_id, idx);
create index if not exists documents_class_idx   on documents (class_level, source);
create index if not exists documents_owner_idx   on documents (owner_id);
create index if not exists sessions_student_idx  on sessions (student_id, doc_id);
create index if not exists questions_session_idx on questions (session_id, q_index);
create index if not exists questions_hash_idx    on questions (norm_hash);
