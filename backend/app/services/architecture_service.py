from pymongo.asynchronous.database import AsyncDatabase

from app.models.indexing_snapshot import SnapshotStatus
from app.models.repository import RepositoryModel


class ArchitectureService:
    """Build an architecture graph from an active READY snapshot."""

    def __init__(self, database: AsyncDatabase):
        self.snapshots = database["indexing_snapshots"]
        self.files = database["indexed_file_versions"]
        self.symbols = database["symbol_versions"]
        self.dependencies = database["dependency_versions"]

    async def get_repository_graph(
        self,
        repository: RepositoryModel,
        max_nodes: int = 500,
        max_edges: int = 1500,
    ) -> dict:
        if not 1 <= max_nodes <= 2000:
            raise ValueError("max_nodes must be between 1 and 2000.")

        if not 1 <= max_edges <= 5000:
            raise ValueError("max_edges must be between 1 and 5000.")

        base_result = {
            "repository_id": str(repository.id),
            "repository_name": repository.full_name,
            "scan_id": None,
            "commit_sha": None,
            "nodes": [],
            "edges": [],
            "total_nodes": 0,
            "total_edges": 0,
            "truncated": False,
        }

        scan_id = repository.active_scan_id

        if scan_id is None:
            return base_result

        # Only the repository's active, successfully completed snapshot
        # is eligible for architecture visualization.
        snapshot = await self.snapshots.find_one(
            {
                "_id": scan_id,
                "repository_id": repository.id,
                "requested_by": repository.user_id,
                "status": SnapshotStatus.READY.value,
            },
            {
                "_id": 1,
                "commit_sha": 1,
            },
        )

        if snapshot is None:
            return base_result

        graph_filter = {
            "repository_id": repository.id,
            "scan_id": scan_id,
        }

        total_nodes = await self.symbols.count_documents(graph_filter)
        total_edges = await self.dependencies.count_documents(graph_filter)

        # Fetch a bounded number of symbols.
        symbol_cursor = (
            self.symbols.find(
                graph_filter,
                {
                    "_id": 1,
                    "file_version_id": 1,
                    "name": 1,
                    "qualified_name": 1,
                    "kind": 1,
                    "signature": 1,
                    "docstring": 1,
                    "start_line": 1,
                    "end_line": 1,
                },
            )
            .sort(
                [
                    ("qualified_name", 1),
                    ("start_line", 1),
                ]
            )
            .limit(max_nodes + 1)
        )

        symbol_documents = await symbol_cursor.to_list(
            length=max_nodes + 1
        )

        truncated = total_nodes > max_nodes or total_edges > max_edges

        symbol_documents = symbol_documents[:max_nodes]

        # Retrieve the source-file metadata for the selected symbols.
        file_ids = list(
            {
                document["file_version_id"]
                for document in symbol_documents
            }
        )

        file_map = {}

        if file_ids:
            file_cursor = self.files.find(
                {
                    "_id": {"$in": file_ids},
                    "repository_id": repository.id,
                    "scan_id": scan_id,
                },
                {
                    "_id": 1,
                    "path": 1,
                    "language": 1,
                },
            )

            file_documents = await file_cursor.to_list(
                length=len(file_ids)
            )

            file_map = {
                document["_id"]: document
                for document in file_documents
            }

        nodes = []
        selected_symbol_ids = set()

        for document in symbol_documents:
            file_document = file_map.get(
                document["file_version_id"]
            )

            if file_document is None:
                continue

            symbol_id = str(document["_id"])
            selected_symbol_ids.add(document["_id"])

            nodes.append(
                {
                    "id": symbol_id,
                    "data": {
                        "label": document["name"],
                        "kind": str(document["kind"]),
                        "qualified_name": document["qualified_name"],
                        "file_path": file_document["path"],
                        "language": file_document.get("language"),
                        "start_line": document["start_line"],
                        "end_line": document["end_line"],
                        "signature": document.get("signature"),
                        "docstring": document.get("docstring"),
                    },
                }
            )

        # Fetch a bounded number of dependency relationships.
        dependency_cursor = (
            self.dependencies.find(
                graph_filter,
                {
                    "_id": 1,
                    "source_symbol_version_id": 1,
                    "target_symbol_version_id": 1,
                    "relation": 1,
                },
            )
            .sort(
                [
                    ("source_symbol_version_id", 1),
                    ("target_symbol_version_id", 1),
                ]
            )
            .limit(max_edges + 1)
        )

        dependency_documents = await dependency_cursor.to_list(
            length=max_edges + 1
        )

        dependency_documents = dependency_documents[:max_edges]

        edges = []

        for document in dependency_documents:
            source_id = document["source_symbol_version_id"]
            target_id = document["target_symbol_version_id"]

            # Do not return relationships pointing outside the node set.
            if (
                source_id not in selected_symbol_ids
                or target_id not in selected_symbol_ids
            ):
                continue

            edges.append(
                {
                    "id": str(document["_id"]),
                    "source": str(source_id),
                    "target": str(target_id),
                    "relation": str(document["relation"]),
                }
            )

        return {
            "repository_id": str(repository.id),
            "repository_name": repository.full_name,
            "scan_id": str(scan_id),
            "commit_sha": snapshot.get("commit_sha"),
            "nodes": nodes,
            "edges": edges,
            "total_nodes": total_nodes,
            "total_edges": total_edges,
            "truncated": truncated,
        }
