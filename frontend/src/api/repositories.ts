import { api } from "../lib/api";
import type { Repository } from "../types/repository";

export async function fetchRepositories(): Promise<Repository[]> {
  const response = await api.get<Repository[]>("/repositories");
  return response.data;
}

import type { IndexingJob } from "../types/indexing";

export async function startRepositoryIndexing(
  repositoryId: string,
): Promise<IndexingJob> {
  const response = await api.post<IndexingJob>(
    `/repositories/${repositoryId}/index`,
  );

  return response.data;
}

export async function fetchIndexingJob(
  repositoryId: string,
  jobId: string,
): Promise<IndexingJob> {
  const response = await api.get<IndexingJob>(
    `/repositories/${repositoryId}/jobs/${jobId}`,
  );

  return response.data;
}

export async function fetchLatestIndexingJob(
  repositoryId: string,
): Promise<IndexingJob | null> {
  const response = await api.get<IndexingJob | null>(
    `/repositories/${repositoryId}/jobs`,
  );

  return response.data;
}
