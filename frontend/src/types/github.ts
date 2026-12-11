export interface GitHubRepositoryOwner {
  login: string;
  avatar_url: string | null;
  html_url: string | null;
}

export interface GitHubRepository {
  id: number;
  name: string;
  full_name: string;
  description: string | null;
  private: boolean;
  html_url: string;
  language: string | null;
  default_branch: string;
  stargazers_count: number;
  forks_count: number;
  updated_at: string | null;
  owner: GitHubRepositoryOwner;
}
