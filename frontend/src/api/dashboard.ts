import { api } from "../lib/api";
import type { DashboardAnalytics } from "../types/dashboard";

export async function fetchDashboardAnalytics(): Promise<DashboardAnalytics> {
  const response = await api.get<DashboardAnalytics>(
    "/repositories/analytics",
  );

  return response.data;
}
