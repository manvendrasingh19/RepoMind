export interface ArchitectureNodeData extends Record<string, unknown> {
  label: string;
  kind: string;
  qualified_name: string;
  file_path: string;
  language: string | null;
  start_line: number;
  end_line: number;
  signature: string | null;
  docstring: string | null;
}

export interface ArchitectureNode {
  id: string;
  data: ArchitectureNodeData;
}

export interface ArchitectureEdge {
  id: string;
  source: string;
  target: string;
  relation: string;
}

export interface ArchitectureGraph {
  repository_id: string;
  repository_name: string;
  scan_id: string | null;
  commit_sha: string | null;
  nodes: ArchitectureNode[];
  edges: ArchitectureEdge[];
  total_nodes: number;
  total_edges: number;
  truncated: boolean;
}
