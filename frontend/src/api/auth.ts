import axios from "axios";
import { api } from "../lib/api";
import type { CurrentUser } from "../types/auth";

export async function fetchCurrentUser(): Promise<CurrentUser | null> {
  try {
    const response = await api.get<CurrentUser>("/auth/me");
    return response.data;
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.status === 401) {
      return null;
    }

    throw error;
  }
}

export function startGitHubLogin(): void {
  window.location.assign("/api/v1/auth/github/login");
}

export async function logout(): Promise<void> {
  await api.post("/auth/logout");
}
