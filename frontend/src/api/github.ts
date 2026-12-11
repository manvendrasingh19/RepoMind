import { api } from "../lib/api";
import type { GitHubRepository } from "../types/github";
import type { Repository } from "../types/repository";

export async function fetchGitHubRepositories(): Promise<GitHubRepository[]> {
  const response = await api.get<GitHubRepository[]>("/repositories/github");
  return response.data;
}

export async function connectGitHubRepository(
  githubRepoId: number,
): Promise<Repository> {
  const response = await api.post<Repository>("/repositories/connect", {
    github_repo_id: githubRepoId,
  });

  return response.data;
}
