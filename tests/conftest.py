"""Test fixtures.

Everything runs against a real Postgres with pgvector — the same schema.sql that
gets applied to Supabase — so the SQL is genuinely exercised. Only the model
calls are faked, via QUIZFORGE_FAKE_PROVIDERS.

Locally:
    docker run -d -e POSTGRES_PASSWORD=postgres -p 5432:5432 pgvector/pgvector:pg16
    export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres
"""

from __future__ import annotations

import os
import uuid

import pytest

os.environ["QUIZFORGE_FAKE_PROVIDERS"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret")

TEST_DSN = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.asyncio


def pytest_configure(config):
    config.addinivalue_line("markers", "asyncio: async test")


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session", autouse=True)
def _require_db():
    if not TEST_DSN:
        pytest.skip(
            "TEST_DATABASE_URL not set — start a pgvector container first "
            "(see tests/conftest.py)",
            allow_module_level=True,
        )


@pytest.fixture
async def pool():
    from app import db

    await db.close_pool()
    p = await db.init_pool(TEST_DSN)
    await db.apply_schema(p)
    async with p.acquire() as conn:
        await conn.execute(
            "TRUNCATE responses, questions, sessions, chunks, documents, students "
            "RESTART IDENTITY CASCADE"
        )
    yield p
    await db.close_pool()


@pytest.fixture
async def client(pool):
    """An HTTP client bound to the app in-process, sharing the test pool.

    The app's lifespan is skipped so it does not open a second pool against the
    real Supabase; `pool` has already initialised the module-level one.
    """
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", follow_redirects=False
    ) as c:
        yield c


@pytest.fixture
async def student(client):
    """A signed-in Class 9 student. The client keeps the session cookie."""
    res = await client.post(
        "/api/students", json={"name": "Asha", "class_level": 9}
    )
    assert res.status_code == 200, res.text
    return res.json()


# Lexically distinct passages. Real textbook chunks differ from each other, and
# the fake generator derives its question from the passage wording — reusing one
# template for every chunk would make every question a near-duplicate and the
# dedup layer would (correctly) reject them all.
TOPICS = [
    "Photosynthesis converts sunlight into glucose inside chloroplasts of green leaves.",
    "Newton stated that acceleration depends on applied force divided by mass.",
    "Sound travels as longitudinal waves requiring a material medium to propagate.",
    "Atoms contain protons neutrons within nucleus surrounded by orbiting electrons.",
    "Mitochondria release energy through respiration producing adenosine triphosphate molecules.",
    "Gravitation attracts every object toward earth causing uniform downward acceleration.",
    "Evaporation cools surfaces because faster molecules escape leaving slower ones behind.",
    "Reflection occurs when light bounces off polished surfaces obeying angle equality.",
    "Tissues group similar cells performing specialised functions inside multicellular organisms.",
    "Chemical equations balance atoms ensuring mass conservation during reactions.",
    "Ohm related potential difference across conductors to current through resistance.",
    "Sexual reproduction combines gametes creating offspring showing genetic variation.",
    "Metals conduct electricity readily because delocalised electrons move freely.",
    "Diffusion spreads particles from higher concentration regions toward lower ones.",
    "Magnets produce fields exerting forces upon nearby moving charged particles.",
    "Digestion breaks complex food molecules into simpler absorbable nutrient forms.",
    "Ecosystems transfer energy through producers herbivores carnivores decomposer organisms.",
    "Refraction bends light rays entering denser transparent media at angles.",
    "Acids release hydrogen ions while bases release hydroxide ions in water.",
    "Nitrogen cycles through soil bacteria plants animals returning via decomposition.",
    "Velocity measures displacement per unit time including its direction component.",
    "Chromosomes carry hereditary information encoded within long deoxyribonucleic acid strands.",
    "Combustion requires fuel oxygen heat releasing carbon dioxide plus water.",
    "Lenses converge diverge light forming real virtual images at focal points.",
    "Xylem transports water upward while phloem distributes dissolved sugars downward.",
    "Momentum equals mass multiplied by velocity conserved during isolated collisions.",
    "Antibiotics target bacterial cell walls leaving viral infections entirely unaffected.",
    "Electromagnetic induction generates current whenever magnetic flux through coils changes.",
    "Osmosis moves solvent across semipermeable membranes toward concentrated solute regions.",
    "Periodic table arranges elements by increasing atomic number showing recurring properties.",
    "Kidneys filter blood removing urea excess salts forming excretory urine.",
    "Work equals force multiplied by displacement measured along the same direction.",
    "Pollination transfers pollen grains from anthers onto receptive stigma surfaces.",
    "Alloys mix metals improving hardness corrosion resistance compared with pure samples.",
    "Neurons transmit electrical impulses across synapses using chemical neurotransmitter molecules.",
    "Echoes result from sound reflecting off distant surfaces returning delayed.",
    "Catalysts accelerate reactions without being consumed by lowering activation energy.",
    "Biodiversity hotspots shelter endemic species threatened by habitat destruction pressures.",
    "Fuses protect circuits melting whenever excessive current flows through them.",
    "Fermentation converts sugars into ethanol carbon dioxide under anaerobic conditions.",
]


async def make_document(
    pool, *, doc_id: str | None = None, n_chunks: int = 12, owner_id=None
):
    """Insert a ready document with embedded chunks, skipping the PDF path."""
    from app import db
    from app.llm import get_embeddings

    doc_id = doc_id or uuid.uuid4().hex
    await db.upsert_document(
        doc_id,
        title="Test Chapter",
        class_level=9,
        subject="Science",
        chapter="Ch 1",
        source="seed",
        owner_id=owner_id,
    )

    texts = [TOPICS[i % len(TOPICS)] for i in range(n_chunks)]
    vectors = get_embeddings().embed_documents(texts)
    await db.insert_chunks(
        doc_id,
        [(i, i + 1, texts[i], vectors[i]) for i in range(n_chunks)],
    )
    await db.set_document_status(doc_id, "ready", n_chunks=n_chunks)
    return doc_id


def make_pdf_bytes(pages: int = 3) -> bytes:
    """A small real PDF, built in memory."""
    import fitz

    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text(
            (72, 100),
            f"Page {i + 1}. Photosynthesis converts light energy into chemical "
            f"energy stored in glucose molecules number {i}.",
            fontsize=11,
        )
    data = doc.tobytes()
    doc.close()
    return data
