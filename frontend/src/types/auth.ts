export interface CurrentUser {
  id: string;
  github_id: number;
  username: string;
  email: string | null;
  avatar_url: string | null;
}
