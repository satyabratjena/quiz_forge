"""Provider seam: the only place Ollama is constructed.

Everything else asks for `get_chat_llm()` / `get_embeddings()` and gets back
something with the LangChain interface it expects. When
QUIZFORGE_FAKE_PROVIDERS=1 those are deterministic in-process fakes, which is
what lets the test suite and GitHub Actions run without a model server.

The fake embedder is not a no-op: identical text produces identical vectors and
unrelated text produces near-orthogonal ones, so dedup logic is genuinely
exercised rather than mocked away.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from functools import lru_cache

from app import config

# --- fakes ------------------------------------------------------------------


@lru_cache(maxsize=8192)
def _word_vector(word: str, dim: int) -> tuple[float, ...]:
    """A fixed random direction per word, seeded from its hash."""
    seed = int(hashlib.sha256(word.encode()).hexdigest()[:16], 16)
    rng = random.Random(seed)
    return tuple(rng.gauss(0.0, 1.0) for _ in range(dim))


def _hash_vector(text: str, dim: int) -> list[float]:
    """A deterministic unit vector for `text`.

    Each word contributes a fixed random direction and the sum is normalised, so
    texts sharing most of their words land close together and unrelated texts
    end up near-orthogonal. That is enough structure for the dedup tests to be
    meaningful: a paraphrase really does score higher than an unrelated stem.
    """
    words = re.findall(r"[a-z0-9]+", text.lower()) or ["<empty>"]

    acc = [0.0] * dim
    for word in words:
        wv = _word_vector(word, dim)
        for i in range(dim):
            acc[i] += wv[i]

    norm = math.sqrt(sum(v * v for v in acc)) or 1.0
    return [v / norm for v in acc]


class FakeEmbeddings:
    """Stand-in for OllamaEmbeddings with the same two methods we use."""

    def __init__(self, dim: int):
        self.dim = dim

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [_hash_vector(t, self.dim) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return _hash_vector(text, self.dim)


class FakeChatLLM:
    """Stand-in for OllamaLLM that returns a well-formed MCQ.

    Derives the question from the passage so tests can assert the pipeline used
    the right chunk, and so two different chunks yield two different questions
    (otherwise every dedup test would trivially pass).
    """

    def invoke(self, prompt: str, **_kwargs) -> str:
        marker = "PASSAGE:"
        passage = prompt.rsplit(marker, 1)[-1].strip() if marker in prompt else prompt
        words = re.findall(r"[A-Za-z]{4,}", passage)
        topic = " ".join(words[:6]) if words else "this passage"
        digest = hashlib.sha256(passage.encode()).hexdigest()[:6]

        return json.dumps(
            {
                "stem": f"Which statement about {topic} is correct? [{digest}]",
                "options": [
                    f"The correct fact about {topic}",
                    f"A wrong claim about {topic}",
                    f"Another wrong claim about {topic}",
                    f"A third wrong claim about {topic}",
                ],
                "correct_index": 0,
                "explanation": f"Stated directly in the passage about {topic}.",
            }
        )

    # LangChain's `prompt | llm` pipe expects this.
    def __or__(self, other):  # pragma: no cover - not used by our code paths
        raise NotImplementedError


# --- factories --------------------------------------------------------------


def get_embeddings():
    if config.FAKE_PROVIDERS:
        return FakeEmbeddings(config.EMBED_DIM)

    from langchain_ollama import OllamaEmbeddings

    return OllamaEmbeddings(
        model=config.OLLAMA_EMBED_MODEL, base_url=config.OLLAMA_BASE_URL
    )


def get_chat_llm():
    if config.FAKE_PROVIDERS:
        return FakeChatLLM()

    from langchain_ollama import OllamaLLM

    # format="json" constrains decoding so the model cannot wander off into
    # prose around the JSON object.
    return OllamaLLM(
        model=config.OLLAMA_CHAT_MODEL,
        base_url=config.OLLAMA_BASE_URL,
        format="json",
        temperature=0.8,
    )
