import hashlib
from uuid import uuid4

import pytest
import pytest_asyncio
from bson import ObjectId
from qdrant_client import AsyncQdrantClient

from app.core.config import settings
from app.models.embedding_index import EmbeddingIndexStatus
from app.models.indexed_file_version import (
    FileVersionParsingStatus,
    IndexedFileVersionModel,
)
from app.models.indexing_snapshot import (
    IndexingSnapshotModel,
    SnapshotStatus,
)
from app.models.message import MessageRole
from app.models.repository import RepositoryModel
from app.models.symbol import SymbolKind
from app.models.symbol_version import SymbolVersionModel
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.services.assistant_service import AssistantService
from app.services.repository_embedding_service import (
    RepositoryEmbeddingService,
)
from app.services.repository_indexing_service import (
    SnapshotFileRegistrationResult,
)
from app.services.repository_scanner_service import (
    RepositoryScanResult,
    ScannedRepositoryFile,
)

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def isolated_qdrant_client(monkeypatch):
    """Use a unique collection without touching production embeddings."""

    collection_name = f"repomind_rag_it_{uuid4().hex}"

    monkeypatch.setattr(
        settings,
        "qdrant_collection",
        collection_name,
    )

    client = AsyncQdrantClient(
        url=settings.qdrant_url,
        timeout=10,
    )

    connected = False

    try:
        await client.get_collections()
        connected = True

        yield client

    finally:
        try:
            if (
                connected
                and await client.collection_exists(collection_name)
            ):
                await client.delete_collection(collection_name)
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_repository_source_to_grounded_rag_answer(
    test_database,
    test_user,
    test_repository,
    tmp_path,
    isolated_qdrant_client,
):
    # ---------------------------------------------------------------
    # 1. Prepare an actual source file in an isolated workspace.
    # ---------------------------------------------------------------

    relative_path = "src/calculator.py"

    source = (
        "def calculate_total(price, quantity):\n"
        "    subtotal = price * quantity\n"
        "    return subtotal * 1.08\n"
    )

    source_bytes = source.encode("utf-8")
    content_hash = hashlib.sha256(source_bytes).hexdigest()

    source_path = tmp_path / relative_path
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_bytes)

    scan_id = ObjectId()
    commit_sha = "a" * 40

    # ---------------------------------------------------------------
    # 2. Persist a READY AST snapshot and activate it.
    # ---------------------------------------------------------------

    snapshot = IndexingSnapshotModel(
        id=scan_id,
        repository_id=test_repository.id,
        requested_by=test_user.id,
        commit_sha=commit_sha,
        status=SnapshotStatus.READY,
        discovered_file_count=1,
        eligible_file_count=1,
        indexed_file_count=1,
    )

    await test_database["indexing_snapshots"].insert_one(
        snapshot.model_dump(
            by_alias=True,
            mode="python",
        )
    )

    await test_database["repositories"].update_one(
        {
            "_id": test_repository.id,
            "user_id": test_user.id,
        },
        {
            "$set": {
                "active_scan_id": scan_id,
                "indexed_commit_sha": commit_sha,
            }
        },
    )

    repository_document = await test_database["repositories"].find_one(
        {"_id": test_repository.id}
    )

    repository = RepositoryModel.model_validate(repository_document)

    assert repository.active_scan_id == scan_id

    # ---------------------------------------------------------------
    # 3. Persist the indexed file version and AST symbol.
    # ---------------------------------------------------------------

    file_version = IndexedFileVersionModel(
        repository_id=test_repository.id,
        scan_id=scan_id,
        path=relative_path,
        language="python",
        blob_sha="b" * 40,
        content_hash=content_hash,
        size=len(source_bytes),
        parsing_status=FileVersionParsingStatus.COMPLETED,
    )

    await test_database["indexed_file_versions"].insert_one(
        file_version.model_dump(
            by_alias=True,
            mode="python",
        )
    )

    symbol = SymbolVersionModel(
        repository_id=test_repository.id,
        scan_id=scan_id,
        file_version_id=file_version.id,
        name="calculate_total",
        qualified_name="calculator.calculate_total",
        kind=SymbolKind.FUNCTION,
        signature="calculate_total(price, quantity)",
        docstring="Calculate the total including 8% tax.",
        start_line=1,
        end_line=3,
    )

    await test_database["symbol_versions"].insert_one(
        symbol.model_dump(
            by_alias=True,
            mode="python",
        )
    )

    # ---------------------------------------------------------------
    # 4. Construct the real scanner and registration result contracts.
    # The chunker will read and verify the actual file and its SHA-256.
    # ---------------------------------------------------------------

    scanned_file = ScannedRepositoryFile(
        path=relative_path,
        language="python",
        blob_sha="b" * 40,
        content_hash=content_hash,
        size=len(source_bytes),
    )

    scan = RepositoryScanResult(
        repository_id=test_repository.id,
        root=tmp_path,
        commit_sha=commit_sha,
        discovered_file_count=1,
        files=(scanned_file,),
        excluded_file_count=0,
        oversized_file_count=0,
        binary_file_count=0,
    )

    registration = SnapshotFileRegistrationResult(
        files_by_path={
            relative_path: file_version,
        },
        total_files=1,
        supported_files=1,
        skipped_files=0,
        persistence_stats={
            "submitted": 1,
            "matched": 0,
            "modified": 0,
            "upserted": 1,
        },
    )

    # ---------------------------------------------------------------
    # 5. Run the actual embedding service:
    # source verification -> AST-aware chunking -> Ollama embedding
    # -> Qdrant upsert -> MongoDB embedding completion.
    # ---------------------------------------------------------------

    embedding_service = RepositoryEmbeddingService(
        database=test_database,
        qdrant_client=isolated_qdrant_client,
    )

    embedding_result = await embedding_service.index_snapshot(
        scan=scan,
        registration=registration,
        symbols=[symbol],
        scan_id=scan_id,
        user_id=test_user.id,
    )

    assert embedding_result["status"] == "completed", embedding_result
    assert embedding_result["total_chunks"] >= 1
    assert embedding_result["indexed_chunks"] == (
        embedding_result["total_chunks"]
    )

    embedding_document = await test_database["embedding_indexes"].find_one(
        {
            "repository_id": test_repository.id,
            "scan_id": scan_id,
        }
    )

    assert embedding_document is not None
    assert embedding_document["status"] == (
        EmbeddingIndexStatus.COMPLETED.value
    )

    # Verify that the snapshot remains AST-ready independently.
    stored_snapshot = await test_database["indexing_snapshots"].find_one(
        {"_id": scan_id}
    )
    assert stored_snapshot["status"] == SnapshotStatus.READY.value

    # ---------------------------------------------------------------
    # 6. Execute an actual repository question using AssistantService.
    # This uses real Ollama embeddings, Qdrant retrieval and Ollama chat.
    # ---------------------------------------------------------------

    assistant = AssistantService(
        database=test_database,
        qdrant_client=isolated_qdrant_client,
    )

    question = (
        "Explain the exact formula used by calculate_total. "
        "How does it calculate the subtotal and include tax? "
        "Use the retrieved source and cite it using its [number] marker."
    )

    response = await assistant.chat(
        repository=repository,
        user_id=test_user.id,
        message=question,
    )

    assert response.answer.strip()
    assert response.retrieved_chunks >= 1

    assert "calculate_total" in response.answer

    # The model is instructed by the system prompt to cite its evidence.
    assert len(response.citations) >= 1

    citation = response.citations[0]

    assert citation.file_id == str(file_version.id)
    assert citation.file_path == relative_path
    assert citation.start_line == 1
    assert citation.end_line == 3
    assert citation.symbol_id == str(symbol.id)
    assert citation.qualified_name == "calculator.calculate_total"
    assert citation.relevance_score is not None

    # ---------------------------------------------------------------
    # 7. Verify that the complete exchange was persisted in MongoDB.
    # ---------------------------------------------------------------

    conversation_id = ObjectId(response.conversation_id)

    conversation = await ConversationRepository(
        test_database
    ).get_by_id(
        conversation_id=conversation_id,
        user_id=test_user.id,
    )

    assert conversation is not None
    assert conversation.repository_id == test_repository.id
    assert conversation.title == question[:80]

    messages = await MessageRepository(
        test_database
    ).list_by_conversation(
        conversation_id=conversation_id,
        user_id=test_user.id,
    )

    assert len(messages) == 2

    user_message, assistant_message = messages

    assert user_message.role == MessageRole.USER
    assert user_message.content == question

    assert assistant_message.role == MessageRole.ASSISTANT
    assert assistant_message.content == response.answer
    assert len(assistant_message.citations) >= 1

    stored_citation = assistant_message.citations[0]

    assert stored_citation.file_id == file_version.id
    assert stored_citation.file_path == relative_path
    assert stored_citation.symbol_id == symbol.id
    assert stored_citation.start_line == 1
    assert stored_citation.end_line == 3

    assert assistant_message.id == ObjectId(response.assistant_message_id)
    assert user_message.id == ObjectId(response.user_message_id)
