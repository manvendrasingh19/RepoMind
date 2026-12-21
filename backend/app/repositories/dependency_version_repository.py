from bson import ObjectId
from pymongo import ASCENDING, UpdateOne
from pymongo.asynchronous.database import AsyncDatabase

from app.models.dependency import DependencyType
from app.models.dependency_version import DependencyVersionModel
from app.models.indexing_snapshot import SnapshotStatus


class DependencyVersionRepository:
    BULK_BATCH_SIZE = 500

    def __init__(self, database: AsyncDatabase):
        self.collection = database["dependency_versions"]
        self.snapshots = database["indexing_snapshots"]
        self.symbols = database["symbol_versions"]
        self.files = database["indexed_file_versions"]
        self.repositories = database["repositories"]

    async def _verify_snapshot_access(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        require_building: bool = False,
    ) -> bool:
        """Verify repository ownership and snapshot access."""
        snapshot_filter = {
            "_id": scan_id,
            "repository_id": repository_id,
            "requested_by": user_id,
        }

        if require_building:
            snapshot_filter["status"] = SnapshotStatus.BUILDING.value

        snapshot = await self.snapshots.find_one(
            snapshot_filter,
            {"_id": 1},
        )
        if snapshot is None:
            return False

        repository = await self.repositories.find_one(
            {"_id": repository_id, "user_id": user_id},
            {"_id": 1},
        )
        return repository is not None

    async def create_many(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        dependencies: list[DependencyVersionModel],
        user_id: ObjectId,
    ) -> dict[str, int]:
        """Persist dependencies after validating their symbol references."""
        has_access = await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
            require_building=True,
        )
        if not has_access:
            raise PermissionError(
                "You do not have access to this building snapshot."
            )

        stats = {
            "submitted": len(dependencies),
            "matched": 0,
            "modified": 0,
            "upserted": 0,
        }

        if not dependencies:
            return stats

        dependency_keys = [
            (
                dependency.source_symbol_version_id,
                dependency.target_symbol_version_id,
                dependency.relation,
            )
            for dependency in dependencies
        ]

        if len(dependency_keys) != len(set(dependency_keys)):
            raise ValueError("Duplicate dependencies were submitted.")

        for dependency in dependencies:
            if (
                dependency.repository_id != repository_id
                or dependency.scan_id != scan_id
            ):
                raise ValueError(
                    "Every dependency must belong to the specified "
                    "repository and snapshot."
                )

        symbol_ids = {
            symbol_id
            for dependency in dependencies
            for symbol_id in (
                dependency.source_symbol_version_id,
                dependency.target_symbol_version_id,
            )
        }

        symbol_documents = await self.symbols.find(
            {
                "_id": {"$in": list(symbol_ids)},
                "repository_id": repository_id,
                "scan_id": scan_id,
            },
            {"_id": 1, "file_version_id": 1},
        ).to_list(length=len(symbol_ids))

        if len(symbol_documents) != len(symbol_ids):
            raise ValueError(
                "One or more dependency symbols do not belong to "
                "this repository snapshot."
            )

        symbol_file_map = {
            document["_id"]: document["file_version_id"]
            for document in symbol_documents
        }

        file_ids = set()

        for dependency in dependencies:
            expected_source_file = symbol_file_map[
                dependency.source_symbol_version_id
            ]
            expected_target_file = symbol_file_map[
                dependency.target_symbol_version_id
            ]

            if (
                dependency.source_file_version_id != expected_source_file
                or dependency.target_file_version_id != expected_target_file
            ):
                raise ValueError(
                    "Dependency file references do not match "
                    "their corresponding symbols."
                )

            file_ids.add(dependency.source_file_version_id)
            file_ids.add(dependency.target_file_version_id)

        stored_files = await self.files.count_documents(
            {
                "_id": {"$in": list(file_ids)},
                "repository_id": repository_id,
                "scan_id": scan_id,
            }
        )

        if stored_files != len(file_ids):
            raise ValueError(
                "One or more dependency files do not belong "
                "to this repository snapshot."
            )

        for start in range(0, len(dependencies), self.BULK_BATCH_SIZE):
            batch = dependencies[start : start + self.BULK_BATCH_SIZE]
            operations = []

            for dependency in batch:
                document = dependency.model_dump(
                    by_alias=True,
                    mode="python",
                )
                created_at = document.pop("created_at")
                document.pop("_id", None)

                operations.append(
                    UpdateOne(
                        {
                            "repository_id": repository_id,
                            "scan_id": scan_id,
                            "source_symbol_version_id": (
                                dependency.source_symbol_version_id
                            ),
                            "target_symbol_version_id": (
                                dependency.target_symbol_version_id
                            ),
                            "relation": dependency.relation,
                        },
                        {
                            "$set": document,
                            "$setOnInsert": {"created_at": created_at},
                        },
                        upsert=True,
                    )
                )

            result = await self.collection.bulk_write(
                operations,
                ordered=False,
            )

            stats["matched"] += result.matched_count
            stats["modified"] += result.modified_count
            stats["upserted"] += len(result.upserted_ids)

        return stats

    async def list_by_snapshot(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 100,
    ) -> list[DependencyVersionModel]:
        """Retrieve dependencies belonging to a specific snapshot."""
        if skip < 0 or limit < 1:
            raise ValueError("Invalid pagination parameters.")

        has_access = await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
        )
        if not has_access:
            raise PermissionError(
                "You do not have access to this repository snapshot."
            )

        cursor = (
            self.collection.find(
                {
                    "repository_id": repository_id,
                    "scan_id": scan_id,
                }
            )
            .sort(
                [
                    ("source_file_version_id", ASCENDING),
                    ("source_symbol_version_id", ASCENDING),
                    ("target_symbol_version_id", ASCENDING),
                ]
            )
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            DependencyVersionModel.model_validate(document)
            for document in documents
        ]

    async def list_calls_from_symbols(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        source_symbol_ids: list[ObjectId],
        limit: int = 24,
    ) -> list[DependencyVersionModel]:
        """Retrieve bounded outgoing CALLS edges from authorized symbols."""

        if not 1 <= limit <= 100:
            raise ValueError("Dependency lookup limit must be between 1 and 100.")

        if any(
            not isinstance(symbol_id, ObjectId)
            for symbol_id in source_symbol_ids
        ):
            raise ValueError("Every source symbol ID must be a BSON ObjectId.")

        unique_ids = list(dict.fromkeys(source_symbol_ids))

        if not unique_ids:
            return []

        if len(unique_ids) > 32:
            raise ValueError("At most 32 source symbols can be queried.")

        has_access = await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
        )

        if not has_access:
            raise PermissionError(
                "You do not have access to this repository snapshot."
            )

        query = {
            "repository_id": repository_id,
            "scan_id": scan_id,
            "source_symbol_version_id": {"$in": unique_ids},
            "relation": DependencyType.CALLS.value,
        }

        cursor = (
            self.collection.find(query)
            .sort([
                ("source_symbol_version_id", ASCENDING),
                ("target_symbol_version_id", ASCENDING),
            ])
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        dependencies = []

        for document in documents:
            # Defend against malformed or unexpectedly scoped records.
            if (
                document.get("repository_id") != repository_id
                or document.get("scan_id") != scan_id
                or document.get("source_symbol_version_id") not in unique_ids
                or document.get("relation") != DependencyType.CALLS.value
            ):
                continue

            dependencies.append(
                DependencyVersionModel.model_validate(document)
            )

        return dependencies
