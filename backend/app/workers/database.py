
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import settings


class WorkerDatabase:
    """Manage MongoDB connections independently for Celery workers."""

    def __init__(self):
        self.client: AsyncMongoClient | None = None
        self.database: AsyncDatabase | None = None

    async def connect(self) -> AsyncDatabase:
        if self.client is not None and self.database is not None:
            return self.database

        client = AsyncMongoClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=5000,
            maxPoolSize=10,
            minPoolSize=1,
        )

        try:
            await client.admin.command("ping")
        except Exception:
            await client.close()
            raise

        self.client = client
        self.database = client[settings.mongodb_database]

        print("Celery worker MongoDB connection established.")

        return self.database

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()
            self.client = None
            self.database = None

            print("Celery worker MongoDB connection closed.")
