import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import {
  fetchIndexingJob,
  fetchLatestIndexingJob,
  startRepositoryIndexing,
} from "../api/repositories";

import { repositoriesQueryKey } from "./useRepositories";
import { dashboardAnalyticsQueryKey } from "./useDashboardAnalytics";

export function useStartRepositoryIndexing() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: startRepositoryIndexing,

    onSuccess: async (_job, repositoryId) => {
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: repositoriesQueryKey,
        }),
        queryClient.invalidateQueries({
          queryKey: dashboardAnalyticsQueryKey,
        }),
        queryClient.invalidateQueries({
          queryKey: ["latest-indexing-job", repositoryId],
        }),
      ]);
    },
  });
}

export function useIndexingJob(
  repositoryId: string,
  jobId: string | null,
) {
  return useQuery({
    queryKey: ["indexing-job", repositoryId, jobId],
    queryFn: () => {
      if (!jobId) {
        throw new Error("Indexing job ID is missing.");
      }

      return fetchIndexingJob(repositoryId, jobId);
    },
    enabled: Boolean(repositoryId && jobId),

    refetchInterval: (query) => {
      const status = query.state.data?.status;

      return status === "queued" || status === "running"
        ? 2000
        : false;
    },
    retry: 1,
  });
}

export function useLatestIndexingJob(repositoryId: string) {
  return useQuery({
    queryKey: ["latest-indexing-job", repositoryId],
    queryFn: () => fetchLatestIndexingJob(repositoryId),
    enabled: Boolean(repositoryId),
    staleTime: 0,
    retry: 1,
    refetchOnMount: "always",

    refetchInterval: (query) => {
      const status = query.state.data?.status;

      return status === "queued" || status === "running"
        ? 2000
        : false;
    },
  });
}
