import { useQuery } from "@tanstack/react-query";
import { fetchRepositories } from "../api/repositories";

export const repositoriesQueryKey = ["repositories"];

export function useRepositories() {
  return useQuery({
    queryKey: repositoriesQueryKey,
    queryFn: fetchRepositories,
    refetchInterval: (query) => {
      const repositories = query.state.data;

      const hasActiveIndexing = repositories?.some(
        (repository) =>
          repository.indexing_status === "queued" ||
          repository.indexing_status === "indexing",
      );

      return hasActiveIndexing ? 3000 : false;
    },
  });
}
