from pydantic import BaseModel, Field


class ArchitectureNodeData(BaseModel):
    label: str
    kind: str
    qualified_name: str
    file_path: str
    language: str | None = None
    start_line: int
    end_line: int
    signature: str | None = None
    docstring: str | None = None


class ArchitectureNode(BaseModel):
    id: str
    data: ArchitectureNodeData


class ArchitectureEdge(BaseModel):
    id: str
    source: str
    target: str
    relation: str


class ArchitectureGraphResponse(BaseModel):
    repository_id: str
    repository_name: str
    scan_id: str | None = None
    commit_sha: str | None = None
    nodes: list[ArchitectureNode] = Field(default_factory=list)
    edges: list[ArchitectureEdge] = Field(default_factory=list)
    total_nodes: int = Field(ge=0)
    total_edges: int = Field(ge=0)
    truncated: bool = False
