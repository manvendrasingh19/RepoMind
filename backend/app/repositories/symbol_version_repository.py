
from bson import ObjectId
from pymongo import ASCENDING, UpdateOne
from pymongo.asynchronous.database import AsyncDatabase

from app.models.indexing_snapshot import SnapshotStatus
from app.models.symbol_version import SymbolVersionModel


class SymbolVersionRepository:
    BULK_BATCH_SIZE = 500

    def __init__(self, database: AsyncDatabase):
        self.collection = database["symbol_versions"]
        self.snapshots = database["indexing_snapshots"]
        self.files = database["indexed_file_versions"]
        self.repositories = database["repositories"]

    async def _verify_snapshot_access(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        require_building: bool = False,
    ) -> bool:
        """Verify ownership of a repository and its snapshot."""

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
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"_id": 1},
        )

        return repository is not None

    async def create_many(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        symbols: list[SymbolVersionModel],
        user_id: ObjectId,
    ) -> dict[str, int]:
        """Bulk persist symbols belonging to a building snapshot."""

        has_access = await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
            require_building=True,
        )

        if not has_access:
            raise PermissionError(
                "Building snapshot access denied."
            )

        if any(
            symbol.repository_id != repository_id
            or symbol.scan_id != scan_id
            for symbol in symbols
        ):
            raise ValueError(
                "All symbols must belong to the specified snapshot."
            )

        symbol_keys = [
            (
                symbol.file_version_id,
                symbol.qualified_name,
                symbol.start_line,
            )
            for symbol in symbols
        ]

        if len(symbol_keys) != len(set(symbol_keys)):
            raise ValueError(
                "Duplicate symbol identities found in the batch."
            )

        statistics = {
            "submitted": len(symbols),
            "matched": 0,
            "modified": 0,
            "upserted": 0,
        }

        if not symbols:
            return statistics

        file_ids = {
            symbol.file_version_id
            for symbol in symbols
        }

        valid_file_count = await self.files.count_documents(
            {
                "_id": {"$in": list(file_ids)},
                "repository_id": repository_id,
                "scan_id": scan_id,
            }
        )

        if valid_file_count != len(file_ids):
            raise ValueError(
                "One or more symbols reference invalid file versions."
            )

        for offset in range(
            0,
            len(symbols),
            self.BULK_BATCH_SIZE,
        ):
            batch = symbols[
                offset:offset + self.BULK_BATCH_SIZE
            ]

            operations = []

            for symbol in batch:
                document = symbol.model_dump(
                    by_alias=True,
                    mode="python",
                )

                created_at = document.pop("created_at")
                symbol_id = document.pop("_id")

                operations.append(
                    UpdateOne(
                        {
                            "repository_id": repository_id,
                            "scan_id": scan_id,
                            "file_version_id": symbol.file_version_id,
                            "qualified_name": symbol.qualified_name,
                            "start_line": symbol.start_line,
                        },
                        {
                            "$set": document,
                            "$setOnInsert": {
                                "_id": symbol_id,
                                "created_at": created_at,
                            },
                        },
                        upsert=True,
                    )
                )

            result = await self.collection.bulk_write(
                operations,
                ordered=False,
            )

            statistics["matched"] += result.matched_count
            statistics["modified"] += result.modified_count
            statistics["upserted"] += result.upserted_count

        return statistics

    async def list_by_file_version(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        file_version_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 100,
    ) -> list[SymbolVersionModel]:
        """Retrieve symbols extracted from a specific file version."""

        if skip < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid pagination parameters.")

        if not await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
        ):
            return []

        file_exists = await self.files.find_one(
            {
                "_id": file_version_id,
                "repository_id": repository_id,
                "scan_id": scan_id,
            },
            {"_id": 1},
        )

        if file_exists is None:
            return []

        cursor = (
            self.collection.find(
                {
                    "repository_id": repository_id,
                    "scan_id": scan_id,
                    "file_version_id": file_version_id,
                }
            )
            .sort(
                [
                    ("start_line", ASCENDING),
                    ("qualified_name", ASCENDING),
                ]
            )
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            SymbolVersionModel.model_validate(document)
            for document in documents
        ]

    async def list_by_snapshot(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 100,
    ) -> list[SymbolVersionModel]:
        """Retrieve symbols belonging to an authorized snapshot."""

        if skip < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid pagination parameters.")

        if not await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
        ):
            return []

        cursor = (
            self.collection.find(
                {
                    "repository_id": repository_id,
                    "scan_id": scan_id,
                }
            )
            .sort(
                [
                    ("file_version_id", ASCENDING),
                    ("start_line", ASCENDING),
                ]
            )
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            SymbolVersionModel.model_validate(document)
            for document in documents
        ]
