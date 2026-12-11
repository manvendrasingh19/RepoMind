from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.models.indexed_file_version import FileVersionParsingStatus
from app.models.indexing_job import JobStatus
from app.models.indexing_snapshot import SnapshotStatus


class DashboardAnalyticsService:
    """Calculate dashboard metrics from successfully activated snapshots."""

    def __init__(self, database: AsyncDatabase):
        self.repositories = database["repositories"]
        self.snapshots = database["indexing_snapshots"]
        self.files = database["indexed_file_versions"]
        self.symbols = database["symbol_versions"]
        self.jobs = database["indexing_jobs"]

    async def get_user_analytics(self, user_id: ObjectId) -> dict:
        connected_repositories = await self.repositories.count_documents(
            {"user_id": user_id}
        )

        # Collect active snapshot IDs only from this user's repositories.
        repository_cursor = self.repositories.find(
            {
                "user_id": user_id,
                "active_scan_id": {"$type": "objectId"},
            },
            {"active_scan_id": 1},
        )

        active_scan_ids = []

        async for repository in repository_cursor:
            scan_id = repository.get("active_scan_id")
            if isinstance(scan_id, ObjectId):
                active_scan_ids.append(scan_id)

        ready_snapshots = []

        if active_scan_ids:
            snapshot_cursor = self.snapshots.find(
                {
                    "_id": {"$in": active_scan_ids},
                    "requested_by": user_id,
                    "status": SnapshotStatus.READY.value,
                },
                {
                    "_id": 1,
                    "indexed_file_count": 1,
                },
            )

            ready_snapshots = await snapshot_cursor.to_list(length=None)

        ready_scan_ids = [
            snapshot["_id"]
            for snapshot in ready_snapshots
        ]

        indexed_files = sum(
            snapshot.get("indexed_file_count", 0)
            for snapshot in ready_snapshots
        )

        code_symbols = 0
        languages = []

        if ready_scan_ids:
            code_symbols = await self.symbols.count_documents(
                {"scan_id": {"$in": ready_scan_ids}}
            )

            language_pipeline = [
                {
                    "$match": {
                        "scan_id": {"$in": ready_scan_ids},
                        "parsing_status": (
                            FileVersionParsingStatus.COMPLETED.value
                        ),
                        "language": {"$nin": [None, ""]},
                    }
                },
                {
                    "$group": {
                        "_id": "$language",
                        "file_count": {"$sum": 1},
                    }
                },
                {
                    "$sort": {
                        "file_count": -1,
                        "_id": 1,
                    }
                },
            ]

            language_cursor = await self.files.aggregate(language_pipeline)

            async for item in language_cursor:
                languages.append(
                    {
                        "language": item["_id"],
                        "file_count": item["file_count"],
                    }
                )

        job_pipeline = [
            {"$match": {"requested_by": user_id}},
            {
                "$group": {
                    "_id": "$status",
                    "count": {"$sum": 1},
                }
            },
        ]

        job_cursor = await self.jobs.aggregate(job_pipeline)

        job_counts = {
            JobStatus.QUEUED.value: 0,
            JobStatus.RUNNING.value: 0,
            JobStatus.COMPLETED.value: 0,
            JobStatus.FAILED.value: 0,
        }

        async for item in job_cursor:
            status = item["_id"]
            if status in job_counts:
                job_counts[status] = item["count"]

        return {
            "connected_repositories": connected_repositories,
            "indexed_files": indexed_files,
            "code_symbols": code_symbols,
            "analysis_jobs": {
                "total": sum(job_counts.values()),
                **job_counts,
            },
            "languages": languages,
        }
