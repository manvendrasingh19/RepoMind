export type IndexingJobStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed";

export interface IndexingJob {
  id: string;
  repository_id: string;
  status: IndexingJobStatus;
  progress: number;
  error: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}
