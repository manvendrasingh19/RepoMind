import logging

from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase
from qdrant_client import AsyncQdrantClient

from app.core.config import settings
from app.models.embedding_index import EmbeddingIndexModel
from app.models.symbol_version import SymbolVersionModel
from app.repositories.embedding_index_repository import (
    EmbeddingIndexRepository,
)
from app.services.ollama_client import OllamaClient
from app.services.repository_chunking_service import (
    RepositoryChunkingService,
)
from app.services.repository_indexing_service import (
    SnapshotFileRegistrationResult,
)
from app.services.repository_scanner_service import RepositoryScanResult
from app.services.vector_store_service import VectorStoreService

logger = logging.getLogger(__name__)


class RepositoryEmbeddingService:
    """Create snapshot-specific semantic embeddings for repository code."""

    EMBEDDING_BATCH_SIZE = 8

    def __init__(
        self,
        database: AsyncDatabase,
        qdrant_client: AsyncQdrantClient,
    ):
        self.indexes = EmbeddingIndexRepository(database)
        self.chunker = RepositoryChunkingService()
        self.vectors = VectorStoreService(qdrant_client)

    async def index_snapshot(
        self,
        scan: RepositoryScanResult,
        registration: SnapshotFileRegistrationResult,
        symbols: list[SymbolVersionModel],
        scan_id: ObjectId,
        user_id: ObjectId,
    ) -> dict:
        """Index one BUILDING snapshot without failing AST indexing."""

        repository_id = scan.repository_id
        ollama = OllamaClient()

        total_chunks = 0
        indexed_chunks = 0

        status_record = EmbeddingIndexModel(
            repository_id=repository_id,
            scan_id=scan_id,
            embedding_model=settings.embedding_model,
            embedding_dimension=settings.embedding_dimension,
        )

        try:
            await self.indexes.start_indexing(
                record=status_record,
                user_id=user_id,
            )

            # Source reads are hash-verified by the existing indexing service.
            chunks = self.chunker.build_chunks(
                scan=scan,
                registration=registration,
                symbols=symbols,
                scan_id=scan_id,
            )

            total_chunks = len(chunks)

            await self.vectors.ensure_collection()

            initial_progress_saved = await self.indexes.update_progress(
                repository_id=repository_id,
                scan_id=scan_id,
                user_id=user_id,
                total_chunks=total_chunks,
                indexed_chunks=0,
            )

            if not initial_progress_saved:
                raise RuntimeError(
                    "Unable to initialize embedding progress."
                )

            # Keep batches bounded for local Ollama resources.
            for offset in range(
                0,
                total_chunks,
                self.EMBEDDING_BATCH_SIZE,
            ):
                batch = chunks[
                    offset:offset + self.EMBEDDING_BATCH_SIZE
                ]

                embeddings = await ollama.embed(
                    [chunk.embedding_text for chunk in batch]
                )

                inserted = await self.vectors.upsert_chunks(
                    repository_id=str(repository_id),
                    user_id=str(user_id),
                    scan_id=str(scan_id),
                    chunks=batch,
                    embeddings=embeddings,
                )

                indexed_chunks += inserted

                progress_saved = await self.indexes.update_progress(
                    repository_id=repository_id,
                    scan_id=scan_id,
                    user_id=user_id,
                    total_chunks=total_chunks,
                    indexed_chunks=indexed_chunks,
                )

                if not progress_saved:
                    raise RuntimeError(
                        "Unable to persist embedding progress."
                    )

            completed = await self.indexes.mark_completed(
                repository_id=repository_id,
                scan_id=scan_id,
                user_id=user_id,
                total_chunks=total_chunks,
                indexed_chunks=indexed_chunks,
            )

            if not completed:
                raise RuntimeError(
                    "Unable to confirm embedding-index completion."
                )

            logger.info(
                "Repository embeddings completed: repository=%s "
                "snapshot=%s chunks=%s",
                repository_id,
                scan_id,
                indexed_chunks,
            )

            return {
                "status": "completed",
                "total_chunks": total_chunks,
                "indexed_chunks": indexed_chunks,
            }

        except Exception as exc:
            logger.exception(
                "Repository embedding indexing failed: "
                "repository=%s snapshot=%s",
                repository_id,
                scan_id,
            )

            try:
                await self.indexes.mark_failed(
                    repository_id=repository_id,
                    scan_id=scan_id,
                    user_id=user_id,
                    error=str(exc),
                )
            except Exception:
                logger.exception(
                    "Unable to persist embedding-index failure status."
                )

            return {
                "status": "failed",
                "total_chunks": total_chunks,
                "indexed_chunks": indexed_chunks,
                "error": str(exc)[:1000],
            }

        finally:
            await ollama.aclose()
