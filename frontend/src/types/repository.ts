export type IndexingStatus =
  | "pending"
  | "queued"
  | "indexing"
  | "completed"
  | "failed";

export interface Repository {
  id: string;
  github_repo_id: number;
  full_name: string;
  description: string | null;
  owner: string;
  name: string;
  default_branch: string;
  is_private: boolean;
  html_url: string;
  indexed_commit_sha: string | null;
  active_scan_id: string | null;
  indexing_status: IndexingStatus;
  created_at: string;
  updated_at: string;
}
