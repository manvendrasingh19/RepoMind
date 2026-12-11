import { useQuery } from "@tanstack/react-query";
import { fetchCurrentUser } from "../api/auth";

export const currentUserQueryKey = ["current-user"] as const;

export function useAuth() {
  return useQuery({
    queryKey: currentUserQueryKey,
    queryFn: fetchCurrentUser,
    retry: false,
    staleTime: 60_000,
  });
}
