import { useQuery } from "@tanstack/react-query";

import { fetchDashboardAnalytics } from "../api/dashboard";

export const dashboardAnalyticsQueryKey = ["dashboard-analytics"] as const;

export function useDashboardAnalytics() {
  return useQuery({
    queryKey: dashboardAnalyticsQueryKey,
    queryFn: fetchDashboardAnalytics,
    staleTime: 15_000,
    retry: 1,
    refetchInterval: (query) => {
      const jobs = query.state.data?.analysis_jobs;

      return jobs && (jobs.queued > 0 || jobs.running > 0)
        ? 3000
        : false;
    },
  });
}
