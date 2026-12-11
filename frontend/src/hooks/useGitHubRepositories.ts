import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import {
  connectGitHubRepository,
  fetchGitHubRepositories,
} from "../api/github";

import { repositoriesQueryKey } from "./useRepositories";
import { dashboardAnalyticsQueryKey } from "./useDashboardAnalytics";

export const githubRepositoriesQueryKey = ["github-repositories"];

export function useGitHubRepositories(enabled = true) {
  return useQuery({
    queryKey: githubRepositoriesQueryKey,
    queryFn: fetchGitHubRepositories,
    enabled,
    staleTime: 60_000,
    retry: 1,
  });
}

export function useConnectGitHubRepository() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: connectGitHubRepository,

    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: repositoriesQueryKey,
      });

      await queryClient.invalidateQueries({
        queryKey: githubRepositoriesQueryKey,
      });
      await queryClient.invalidateQueries({
        queryKey: dashboardAnalyticsQueryKey,
      });
    },
  });
}
