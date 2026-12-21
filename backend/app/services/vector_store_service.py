import math
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models

from app.core.config import settings


@dataclass(frozen=True)
class CodeChunk:
    """A source-code chunk and its exact repository location."""

    content: str
    file_path: str
    language: str | None
    file_version_id: str
    start_line: int
    end_line: int
    chunk_index: int
    symbol_id: str | None = None
    symbol_kind: str | None = None
    qualified_name: str | None = None
    signature: str | None = None
    docstring: str | None = None

    @property
    def embedding_text(self) -> str:
        """Add source metadata as context for semantic embedding."""

        metadata = [
            f"Repository file: {self.file_path}",
            f"Language: {self.language or 'unknown'}",
        ]

        if self.symbol_kind:
            metadata.append(f"Symbol kind: {self.symbol_kind}")

        if self.qualified_name:
            metadata.append(f"Symbol: {self.qualified_name}")

        if self.signature:
            metadata.append(f"Signature: {self.signature}")

        if self.docstring:
            metadata.append(f"Documentation: {self.docstring}")

        return "\n".join(metadata) + "\n\n" + self.content


class VectorStoreError(RuntimeError):
    """Raised when vector storage or retrieval fails validation."""


class VectorStoreService:
    """Store and retrieve repository code embeddings in Qdrant."""

    UPSERT_BATCH_SIZE = 64
    PAYLOAD_INDEX_FIELDS = (
        "repository_id",
        "user_id",
        "scan_id",
        "file_path",
        "language",
        "symbol_id",
    )

    def __init__(
        self,
        client: AsyncQdrantClient,
    ):
        self.client = client
        self.collection_name = settings.qdrant_collection
        self.dimension = settings.embedding_dimension

    async def ensure_collection(self) -> None:
        """Create the collection if needed and validate its vector schema."""

        collections = await self.client.get_collections()
        names = {item.name for item in collections.collections}

        if self.collection_name not in names:
            await self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config=models.VectorParams(
                    size=self.dimension,
                    distance=models.Distance.COSINE,
                ),
            )

        info = await self.client.get_collection(self.collection_name)
        vectors = info.config.params.vectors

        if not isinstance(vectors, models.VectorParams):
            raise VectorStoreError(
                "The configured collection must use one unnamed dense vector."
            )

        if vectors.size != self.dimension:
            raise VectorStoreError(
                f"Qdrant collection dimension is {vectors.size}; "
                f"configured embedding dimension is {self.dimension}. "
                "The existing collection was not modified."
            )

        if vectors.distance != models.Distance.COSINE:
            raise VectorStoreError(
                "Qdrant collection uses an unexpected distance metric."
            )

        for field in self.PAYLOAD_INDEX_FIELDS:
            await self.client.create_payload_index(
                collection_name=self.collection_name,
                field_name=field,
                field_schema=models.PayloadSchemaType.KEYWORD,
                wait=True,
            )

    @staticmethod
    def _point_id(
        repository_id: str,
        scan_id: str,
        chunk: CodeChunk,
    ) -> str:
        """Generate a stable point ID so retries safely overwrite points."""

        identity = (
            f"{repository_id}:{scan_id}:{chunk.file_version_id}:"
            f"{chunk.symbol_id or 'file'}:{chunk.chunk_index}"
        )

        return str(uuid5(NAMESPACE_URL, f"repomind:{identity}"))

    async def upsert_chunks(
        self,
        repository_id: str,
        user_id: str,
        scan_id: str,
        chunks: list[CodeChunk],
        embeddings: list[list[float]],
    ) -> int:
        """Persist validated embeddings and their source metadata."""

        if len(chunks) != len(embeddings):
            raise ValueError("Chunk and embedding counts do not match.")

        if not chunks:
            return 0

        points = []

        for chunk, vector in zip(chunks, embeddings):
            if not chunk.content.strip():
                raise ValueError("Cannot index an empty source chunk.")

            if chunk.start_line < 1 or chunk.end_line < chunk.start_line:
                raise ValueError("Invalid source line range.")

            if len(vector) != self.dimension:
                raise ValueError("Embedding dimension mismatch.")

            if any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                for value in vector
            ):
                raise ValueError("Embedding contains invalid values.")

            points.append(
                models.PointStruct(
                    id=self._point_id(repository_id, scan_id, chunk),
                    vector=[float(value) for value in vector],
                    payload={
                        "repository_id": repository_id,
                        "user_id": user_id,
                        "scan_id": scan_id,
                        "file_version_id": chunk.file_version_id,
                        "symbol_id": chunk.symbol_id,
                        "file_path": chunk.file_path,
                        "language": chunk.language,
                        "symbol_kind": chunk.symbol_kind,
                        "qualified_name": chunk.qualified_name,
                        "start_line": chunk.start_line,
                        "end_line": chunk.end_line,
                        "chunk_index": chunk.chunk_index,
                        "content": chunk.content,
                    },
                )
            )

        for offset in range(0, len(points), self.UPSERT_BATCH_SIZE):
            batch = points[offset:offset + self.UPSERT_BATCH_SIZE]

            await self.client.upsert(
                collection_name=self.collection_name,
                points=batch,
                wait=True,
            )

        return len(points)

    async def search(
        self,
        repository_id: str,
        user_id: str,
        scan_id: str,
        query_vector: list[float],
        limit: int = 8,
    ) -> list[dict]:
        """Search only within the specified user's repository snapshot."""

        if len(query_vector) != self.dimension:
            raise ValueError("Query embedding dimension mismatch.")

        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in query_vector
        ):
            raise ValueError("Query embedding contains invalid values.")

        if not 1 <= limit <= 50:
            raise ValueError("Search limit must be between 1 and 50.")

        query_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="repository_id",
                    match=models.MatchValue(value=repository_id),
                ),
                models.FieldCondition(
                    key="user_id",
                    match=models.MatchValue(value=user_id),
                ),
                models.FieldCondition(
                    key="scan_id",
                    match=models.MatchValue(value=scan_id),
                ),
            ]
        )

        response = await self.client.query_points(
            collection_name=self.collection_name,
            query=[float(value) for value in query_vector],
            query_filter=query_filter,
            limit=limit,
            with_payload=True,
            with_vectors=False,
        )

        return [
            {
                "score": point.score,
                "payload": point.payload or {},
            }
            for point in response.points
        ]


    async def scroll_symbol_chunks(
        self,
        repository_id: str,
        user_id: str,
        scan_id: str,
        symbol_ids: list[str],
        limit: int = 48,
    ) -> list[dict]:
        """Retrieve bounded, snapshot-scoped chunks for selected AST symbols."""

        if not 1 <= limit <= 128:
            raise ValueError("Symbol scroll limit must be between 1 and 128.")

        if not symbol_ids:
            return []

        if any(
            not isinstance(symbol_id, str) or not symbol_id.strip()
            for symbol_id in symbol_ids
        ):
            raise ValueError("Symbol IDs must be non-empty strings.")

        unique_symbol_ids = list(dict.fromkeys(symbol_ids))

        if len(unique_symbol_ids) > 32:
            raise ValueError("At most 32 symbols can be expanded at once.")

        query_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="repository_id",
                    match=models.MatchValue(value=repository_id),
                ),
                models.FieldCondition(
                    key="user_id",
                    match=models.MatchValue(value=user_id),
                ),
                models.FieldCondition(
                    key="scan_id",
                    match=models.MatchValue(value=scan_id),
                ),
                models.FieldCondition(
                    key="symbol_id",
                    match=models.MatchAny(any=unique_symbol_ids),
                ),
            ]
        )

        results = []
        offset = None

        while len(results) < limit:
            page_limit = min(64, limit - len(results))

            points, next_offset = await self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=query_filter,
                limit=page_limit,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )

            if not points:
                break

            for point in points:
                payload = point.payload or {}

                # Fail closed if a point does not match the requested namespace.
                if (
                    payload.get("repository_id") != repository_id
                    or payload.get("user_id") != user_id
                    or payload.get("scan_id") != scan_id
                    or payload.get("symbol_id") not in unique_symbol_ids
                ):
                    continue

                results.append({
                    "point_id": str(point.id),
                    "score": None,
                    "payload": payload,
                })

                if len(results) >= limit:
                    break

            if len(results) >= limit or next_offset is None:
                break

            if next_offset == offset:
                raise VectorStoreError(
                    "Qdrant symbol pagination did not advance."
                )

            offset = next_offset

        symbol_order = {
            symbol_id: index
            for index, symbol_id in enumerate(unique_symbol_ids)
        }

        def sort_key(item: dict) -> tuple:
            payload = item["payload"]

            def numeric_value(field: str) -> int:
                value = payload.get(field)
                return value if isinstance(value, int) else 0

            return (
                symbol_order.get(payload.get("symbol_id"), len(symbol_order)),
                numeric_value("chunk_index"),
                numeric_value("start_line"),
                numeric_value("end_line"),
                str(payload.get("file_path", "")),
            )

        results.sort(key=sort_key)
        return results
