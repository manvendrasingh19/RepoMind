import math
from collections.abc import Sequence
from typing import Any

import httpx

from app.core.config import settings


class OllamaError(RuntimeError):
    """Raised when Ollama requests fail or return invalid data."""


class OllamaClient:
    """Asynchronous client for local Ollama chat and embedding APIs."""

    def __init__(self, llm_model: str | None = None) -> None:
        self.base_url = settings.ollama_base_url.rstrip("/")
        self.llm_model = llm_model or settings.llm_model
        self.embedding_model = settings.embedding_model
        self.embedding_dimension = settings.embedding_dimension

        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(
                float(settings.ollama_chat_timeout_seconds),
                connect=5.0,
            ),
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Generate and validate embeddings for one or more text chunks."""

        if not texts:
            raise ValueError("At least one text is required for embedding.")

        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise ValueError("Embedding inputs must be non-empty strings.")

        try:
            response = await self._http.post(
                f"{self.base_url}/api/embed",
                json={
                    "model": self.embedding_model,
                    "input": list(texts),
                },
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()

        except httpx.HTTPStatusError as exc:
            raise OllamaError(
                f"Ollama embedding request failed "
                f"({exc.response.status_code}): {exc.response.text[:500]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Unable to reach Ollama embedding API: {exc}") from exc
        except ValueError as exc:
            raise OllamaError("Ollama returned invalid embedding JSON.") from exc

        if not isinstance(payload, dict):
            raise OllamaError(
                "Ollama returned invalid embedding JSON: "
                "expected a JSON object."
            )

        embeddings = payload.get("embeddings")

        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise OllamaError("Ollama returned an unexpected number of embeddings.")

        validated: list[list[float]] = []

        for index, vector in enumerate(embeddings):
            if not isinstance(vector, list):
                raise OllamaError(f"Embedding {index} is not a vector.")

            if len(vector) != self.embedding_dimension:
                raise OllamaError(
                    f"Embedding {index} has {len(vector)} dimensions; "
                    f"expected {self.embedding_dimension}."
                )

            if any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                for value in vector
            ):
                raise OllamaError(f"Embedding {index} contains invalid values.")

            validated.append([float(value) for value in vector])

        return validated

    async def chat(
        self,
        messages: Sequence[dict[str, str]],
        temperature: float = 0.2,
    ) -> str:
        """Generate a non-streaming chat completion."""

        if not messages:
            raise ValueError("At least one chat message is required.")

        for message in messages:
            if message.get("role") not in {"system", "user", "assistant"}:
                raise ValueError("Chat messages contain an unsupported role.")

            if not isinstance(message.get("content"), str):
                raise TypeError("Every chat message must contain text.")

        try:
            response = await self._http.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.llm_model,
                    "messages": list(messages),
                    "stream": False,
                    "think": False,
                    "keep_alive": "5m",
                    "options": {
                        "temperature": temperature,
                        "num_ctx": settings.ollama_num_ctx,
                        "num_predict": settings.ollama_num_predict,
                    },
                },
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()

        except httpx.HTTPStatusError as exc:
            raise OllamaError(
                f"Ollama chat request failed "
                f"({exc.response.status_code}): {exc.response.text[:500]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Unable to reach Ollama chat API: {exc}") from exc
        except ValueError as exc:
            raise OllamaError("Ollama returned invalid chat JSON.") from exc

        if not isinstance(payload, dict):
            raise OllamaError(
                "Ollama returned invalid chat JSON: "
                "expected a JSON object."
            )

        message = payload.get("message")
        content = message.get("content") if isinstance(message, dict) else None

        if not isinstance(content, str) or not content.strip():
            done_reason = payload.get("done_reason", "unknown")
            raise OllamaError(
                "Ollama returned no final answer content "
                f"(done_reason={done_reason}). "
                "Check the model's thinking configuration and output limit."
            )

        return content.strip()
