import math

import pytest

from app.core.config import settings
from app.services.ollama_client import OllamaClient

pytestmark = pytest.mark.integration


@pytest.fixture
def ollama_client():
    return OllamaClient()


async def test_live_embedding_generation(ollama_client):
    """Verify real Ollama embeddings and configured dimensions."""

    texts = [
        "def calculate_total(price, quantity): return price * quantity",
        "class UserRepository: async def get_by_id(self, user_id): pass",
    ]

    try:
        embeddings = await ollama_client.embed(texts)

        assert len(embeddings) == len(texts)

        for vector in embeddings:
            assert len(vector) == settings.embedding_dimension
            assert all(
                isinstance(value, float) and math.isfinite(value)
                for value in vector
            )

        assert embeddings[0] != embeddings[1]

    finally:
        await ollama_client.aclose()


async def test_live_chat_completion(ollama_client):
    """Verify real chat generation with the configured Ollama model."""

    messages = [
        {
            "role": "system",
            "content": (
                "You are a helpful programming assistant. "
                "Answer briefly and accurately."
            ),
        },
        {
            "role": "user",
            "content": "What does the Python len() function do? "
            "Answer in one sentence.",
        },
    ]

    try:
        answer = await ollama_client.chat(messages)

        assert isinstance(answer, str)
        assert answer.strip()
        assert len(answer) <= 12000

    finally:
        await ollama_client.aclose()
