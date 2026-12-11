import { useQuery } from "@tanstack/react-query";

import { fetchArchitectureGraph } from "../api/architecture";

export const architectureQueryKey = ["architecture"] as const;

export function useArchitecture(repositoryId: string) {
  return useQuery({
    queryKey: [...architectureQueryKey, repositoryId],
    queryFn: () => fetchArchitectureGraph(repositoryId),
    enabled: Boolean(repositoryId),
    staleTime: 30_000,
    retry: 1,
  });
}
