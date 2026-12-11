import { api } from "../lib/api";
import type { ArchitectureGraph } from "../types/architecture";

export async function fetchArchitectureGraph(
  repositoryId: string,
): Promise<ArchitectureGraph> {
  const response = await api.get<ArchitectureGraph>(
    `/repositories/${repositoryId}/architecture`,
    {
      params: {
        max_nodes: 500,
        max_edges: 1500,
      },
    },
  );

  return response.data;
}
