import { useEffect, useMemo, useState } from "react";
import axios from "axios";
import toast from "react-hot-toast";
import {
  Search,
  X,
  LockKeyhole,
  Globe2,
  Star,
  GitFork,
  GitBranch,
  LoaderCircle,
  RefreshCw,
  FolderGit2,
  CheckCircle2,
} from "lucide-react";

import type { GitHubRepository } from "../../types/github";
import {
  useConnectGitHubRepository,
  useGitHubRepositories,
} from "../../hooks/useGitHubRepositories";
import { useRepositories } from "../../hooks/useRepositories";

interface GitHubRepositoryModalProps {
  isOpen: boolean;
  onClose: () => void;
}

function getErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;

    if (typeof detail === "string") {
      return detail;
    }
  }

  return "Something went wrong. Please try again.";
}

function formatDate(value: string | null): string {
  if (!value) return "Date unavailable";

  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return "Date unavailable";
  }

  return new Intl.DateTimeFormat(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

function RepositoryCard({
  repository,
  isConnected,
  isConnecting,
  onConnect,
}: {
  repository: GitHubRepository;
  isConnected: boolean;
  isConnecting: boolean;
  onConnect: (repository: GitHubRepository) => void;
}) {
  return (
    <article className="github-repo-card">
      <div className="github-repo-main">
        <div className="github-repo-icon">
          <FolderGit2 size={20} />
        </div>

        <div className="github-repo-info">
          <div className="github-repo-title">
            <h3>{repository.full_name}</h3>

            <span
              className={`visibility ${
                repository.private ? "private" : "public"
              }`}
            >
              {repository.private ? (
                <LockKeyhole size={11} />
              ) : (
                <Globe2 size={11} />
              )}
              {repository.private ? "Private" : "Public"}
            </span>
          </div>

          <p className="github-repo-description">
            {repository.description || "No description provided."}
          </p>

          <div className="github-repo-meta">
            {repository.language && (
              <span>
                <span className="github-language-dot" />
                {repository.language}
              </span>
            )}

            <span>
              <Star size={13} />
              {repository.stargazers_count}
            </span>

            <span>
              <GitFork size={13} />
              {repository.forks_count}
            </span>

            <span>
              <GitBranch size={13} />
              {repository.default_branch}
            </span>

            <span>Updated {formatDate(repository.updated_at)}</span>
          </div>
        </div>
      </div>

      <button
        className={`github-connect-button ${
          isConnected ? "connected" : ""
        }`}
        type="button"
        disabled={isConnected || isConnecting}
        onClick={() => onConnect(repository)}
      >
        {isConnected ? (
          <>
            <CheckCircle2 size={15} />
            Connected
          </>
        ) : isConnecting ? (
          <>
            <LoaderCircle size={15} className="status-spinner" />
            Connecting...
          </>
        ) : (
          "Connect"
        )}
      </button>
    </article>
  );
}

export default function GitHubRepositoryModal({
  isOpen,
  onClose,
}: GitHubRepositoryModalProps) {
  const [search, setSearch] = useState("");

  const githubQuery = useGitHubRepositories(isOpen);
  const connectedQuery = useRepositories();
  const connectMutation = useConnectGitHubRepository();

  useEffect(() => {
    if (!isOpen) return;

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !connectMutation.isPending) {
        onClose();
      }
    };

    window.addEventListener("keydown", handleKeyDown);

    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, connectMutation.isPending, onClose]);

  const connectedIds = useMemo(
    () =>
      new Set(
        (connectedQuery.data ?? []).map(
          (repository) => repository.github_repo_id,
        ),
      ),
    [connectedQuery.data],
  );

  const filteredRepositories = useMemo(() => {
    const query = search.trim().toLowerCase();

    const repositories = githubQuery.data ?? [];

    if (!query) return repositories;

    return repositories.filter((repository) => {
      const searchableText = [
        repository.full_name,
        repository.description ?? "",
        repository.language ?? "",
        repository.default_branch,
        repository.owner.login,
      ]
        .join(" ")
        .toLowerCase();

      return searchableText.includes(query);
    });
  }, [githubQuery.data, search]);

  const handleConnect = async (repository: GitHubRepository) => {
    try {
      await connectMutation.mutateAsync(repository.id);

      toast.success(`${repository.full_name} connected successfully.`);
      onClose();
    } catch (error) {
      toast.error(getErrorMessage(error));
    }
  };

  if (!isOpen) return null;

  return (
    <div
      className="github-modal-backdrop"
      onMouseDown={(event) => {
        if (
          event.target === event.currentTarget &&
          !connectMutation.isPending
        ) {
          onClose();
        }
      }}
    >
      <section
        className="github-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="github-modal-title"
      >
        <div className="github-modal-header">
          <div className="github-modal-heading">
            <div className="github-modal-icon">
              <FolderGit2 size={21} />
            </div>

            <div>
              <h2 id="github-modal-title">Connect a repository</h2>
              <p>Select a repository from your GitHub account.</p>
            </div>
          </div>

          <button
            className="icon-button github-modal-close"
            type="button"
            onClick={onClose}
            disabled={connectMutation.isPending}
            aria-label="Close dialog"
          >
            <X size={19} />
          </button>
        </div>

        <div className="github-modal-search">
          <Search size={17} />

          <input
            type="text"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search repositories by name or language..."
            aria-label="Search GitHub repositories"
          />

          {search && (
            <button
              type="button"
              onClick={() => setSearch("")}
              aria-label="Clear search"
            >
              <X size={15} />
            </button>
          )}
        </div>

        <div className="github-modal-summary">
          <span>
            {githubQuery.isPending
              ? "Loading repositories..."
              : `${githubQuery.data?.length ?? 0} GitHub repositories`}
          </span>

          <button
            className="github-refresh-button"
            type="button"
            onClick={() => void githubQuery.refetch()}
            disabled={githubQuery.isFetching}
          >
            <RefreshCw
              size={13}
              className={githubQuery.isFetching ? "status-spinner" : ""}
            />
            Refresh
          </button>
        </div>

        <div className="github-modal-list">
          {githubQuery.isPending && (
            <div className="github-modal-state">
              <LoaderCircle size={25} className="status-spinner" />
              <strong>Fetching your GitHub repositories</strong>
              <span>This may take a moment.</span>
            </div>
          )}

          {githubQuery.isError && (
            <div className="github-modal-state github-modal-error">
              <strong>Unable to fetch GitHub repositories</strong>
              <span>{getErrorMessage(githubQuery.error)}</span>
              <button
                className="text-button"
                type="button"
                onClick={() => void githubQuery.refetch()}
              >
                Try again
              </button>
            </div>
          )}

          {!githubQuery.isPending &&
            !githubQuery.isError &&
            filteredRepositories.length === 0 && (
              <div className="github-modal-state">
                <FolderGit2 size={26} />
                <strong>
                  {search
                    ? "No matching repositories"
                    : "No GitHub repositories found"}
                </strong>
                <span>
                  {search
                    ? "Try another repository name or language."
                    : "Your GitHub account does not currently have accessible repositories."}
                </span>
              </div>
            )}

          {!githubQuery.isPending &&
            !githubQuery.isError &&
            filteredRepositories.map((repository) => (
              <RepositoryCard
                key={repository.id}
                repository={repository}
                isConnected={connectedIds.has(repository.id)}
                isConnecting={
                  connectMutation.isPending &&
                  connectMutation.variables === repository.id
                }
                onConnect={handleConnect}
              />
            ))}
        </div>

        <div className="github-modal-footer">
          <span>
            <LockKeyhole size={13} />
            Your repository access is managed through GitHub OAuth.
          </span>

          <button
            className="github-done-button"
            type="button"
            onClick={onClose}
            disabled={connectMutation.isPending}
          >
            Done
          </button>
        </div>
      </section>
    </div>
  );
}
