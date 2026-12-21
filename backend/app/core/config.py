
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_name: str = "RepoMind"
    environment: str = "development"
    debug: bool = True

    frontend_url: str = "http://localhost:5173"
    backend_url: str = "http://localhost:8000"
    api_v1_prefix: str = "/api/v1"

    mongodb_uri: str = "mongodb://localhost:27018"
    mongodb_database: str = "repomind"

    # Repository indexing workspace
    repository_workspace_dir: Path = Path.home() / "repomind-workspaces"

    # Repository scanner limits
    repository_max_file_size_bytes: int = Field(
        default=2_000_000,
        ge=1,
    )
    repository_max_tracked_files: int = Field(
        default=50_000,
        ge=1,
    )

    redis_url: str = "redis://localhost:6381/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "repository_code_embeddings"

    # Local Ollama models
    ollama_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen3:4b"
    embedding_model: str = "qwen3-embedding:0.6b"
    embedding_dimension: int = Field(default=1024, ge=1)
    ollama_chat_timeout_seconds: int = Field(default=300, ge=30)
    ollama_num_ctx: int = Field(default=4096, ge=1024)
    ollama_num_predict: int = Field(default=768, ge=128)

    # GitHub OAuth
    github_client_id: str = ""
    github_client_secret: str = ""
    github_webhook_secret: str = ""
    github_callback_url: str = (
        "http://localhost:8000/api/v1/auth/github/callback"
    )
    oauth_state_ttl_seconds: int = 600

    # Token encryption
    token_encryption_key: str = ""

    # Authentication sessions
    session_ttl_seconds: int = 604800
    session_cookie_name: str = "repomind_session"
    cookie_secure: bool = False

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
