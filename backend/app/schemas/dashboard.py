from pydantic import BaseModel, Field


class JobAnalytics(BaseModel):
    total: int = Field(ge=0)
    queued: int = Field(ge=0)
    running: int = Field(ge=0)
    completed: int = Field(ge=0)
    failed: int = Field(ge=0)


class LanguageAnalytics(BaseModel):
    language: str
    file_count: int = Field(ge=0)


class DashboardAnalyticsResponse(BaseModel):
    connected_repositories: int = Field(ge=0)
    indexed_files: int = Field(ge=0)
    code_symbols: int = Field(ge=0)
    analysis_jobs: JobAnalytics
    languages: list[LanguageAnalytics]
