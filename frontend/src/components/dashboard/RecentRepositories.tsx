import axios from "axios";
import toast from "react-hot-toast";
import {
  CheckCircle2,
  Clock3,
  ExternalLink,
  FolderGit2,
  GitBranch,
  Globe2,
  LoaderCircle,
  LockKeyhole,
  Play,
  RefreshCw,
  RotateCcw,
  XCircle,
} from "lucide-react";

import { useRepositories } from "../../hooks/useRepositories";
import {
  useLatestIndexingJob,
  useStartRepositoryIndexing,
} from "../../hooks/useIndexing";
import type { Repository } from "../../types/repository";

function getErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;

    if (typeof detail === "string") return detail;
  }

  return "Something went wrong. Please try again.";
}

function formatDate(value: string): string {
  const date = new Date(value);

  if (Number.isNaN(date.getTime())) return "Date unavailable";

  return new Intl.DateTimeFormat(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

function getStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    pending: "Not indexed",
    queued: "Queued",
    indexing: "Indexing",
    running: "Indexing",
    completed: "Indexed",
    failed: "Failed",
  };

  return labels[status] ?? status;
}

function RepositoryRow({ repo }: { repo: Repository }) {
  const startMutation = useStartRepositoryIndexing();

  // Restore the latest job from MongoDB, including after a browser refresh.
  const {
    data: job,
    isError: isJobError,
    refetch: refetchJob,
  } = useLatestIndexingJob(repo.id);

  const status =
    job?.status === "running"
      ? "indexing"
      : job?.status ?? repo.indexing_status;

  const isActive =
    job?.status === "queued" ||
    job?.status === "running" ||
    status === "indexing";

  const handleStartIndexing = async () => {
    try {
      await startMutation.mutateAsync(repo.id);
      toast.success(`Indexing queued for ${repo.full_name}.`);
    } catch (error) {
      toast.error(getErrorMessage(error));
    }
  };

  return (
    <div className="repository-row">
      <div className="repo-icon">
        <FolderGit2 size={20} />
      </div>

      <div className="repo-details">
        <div className="repo-title">
          <strong>{repo.full_name}</strong>

          <span
            className={`visibility ${
              repo.is_private ? "private" : "public"
            }`}
          >
            {repo.is_private ? (
              <LockKeyhole size={11} />
            ) : (
              <Globe2 size={11} />
            )}
            {repo.is_private ? "Private" : "Public"}
          </span>
        </div>

        <p>{repo.description || "No repository description provided."}</p>

        <div className="repo-meta">
          <span className="repo-language">
            <GitBranch size={13} />
            {repo.default_branch}
          </span>

          <span>Updated {formatDate(repo.updated_at)}</span>

          <span className={`indexing-status status-${status}`}>
            {isActive ? (
              <LoaderCircle size={12} className="status-spinner" />
            ) : status === "completed" ? (
              <CheckCircle2 size={12} />
            ) : status === "failed" ? (
              <XCircle size={12} />
            ) : (
              <Clock3 size={12} />
            )}
            {getStatusLabel(status)}
          </span>
        </div>

        {job && (
          <div className="indexing-progress">
            <div className="indexing-progress-heading">
              <span>
                {job.status === "queued"
                  ? "Waiting for indexing worker"
                  : job.status === "running"
                    ? "Analyzing repository"
                    : job.status === "completed"
                      ? "Indexing completed"
                      : "Indexing failed"}
              </span>

              <strong>{job.progress}%</strong>
            </div>

            <div
              className="indexing-progress-track"
              role="progressbar"
              aria-valuenow={job.progress}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label={`Indexing progress for ${repo.full_name}`}
            >
              <div
                className={`indexing-progress-fill ${
                  job.status === "failed" ? "progress-failed" : ""
                }`}
                style={{ width: `${job.progress}%` }}
              />
            </div>

            {job.status === "failed" && job.error && (
              <p className="indexing-error-message">{job.error}</p>
            )}
          </div>
        )}

        {isJobError && (
          <div className="indexing-query-error">
            Unable to retrieve the latest indexing job.
            <button
              type="button"
              onClick={() => void refetchJob()}
            >
              Retry
            </button>
          </div>
        )}
      </div>

      <div className="repository-actions">
        <button
          className={`index-repository-button ${
            isActive ? "indexing" : ""
          }`}
          type="button"
          disabled={isActive || startMutation.isPending}
          onClick={() => void handleStartIndexing()}
          title={
            isActive
              ? "Repository indexing is already in progress"
              : "Start repository indexing"
          }
        >
          {isActive ? (
            <>
              <LoaderCircle size={14} className="status-spinner" />
              {job?.status === "queued" ? "Queued" : "Indexing"}
            </>
          ) : startMutation.isPending ? (
            <>
              <LoaderCircle size={14} className="status-spinner" />
              Starting...
            </>
          ) : status === "completed" || status === "failed" ? (
            <>
              <RotateCcw size={14} />
              Re-index
            </>
          ) : (
            <>
              <Play size={14} />
              Index
            </>
          )}
        </button>

        <a
          className="icon-button repo-more"
          href={repo.html_url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open ${repo.full_name} on GitHub`}
          title="Open on GitHub"
        >
          <ExternalLink size={17} />
        </a>
      </div>
    </div>
  );
}

export default function RecentRepositories() {
  const {
    data: repositories = [],
    isPending,
    isError,
    error,
    refetch,
    isFetching,
  } = useRepositories();

  const errorMessage = getErrorMessage(error);

  return (
    <div className="panel repository-panel">
      <div className="panel-heading">
        <div>
          <h3>Recent repositories</h3>
          <p>
            {isPending && !isError
              ? "Loading your connected codebases..."
              : `${repositories.length} connected ${
                  repositories.length === 1 ? "repository" : "repositories"
                }`}
          </p>
        </div>

        <button
          className="icon-button"
          type="button"
          onClick={() => void refetch()}
          disabled={isFetching}
          aria-label="Refresh repositories"
          title="Refresh repositories"
        >
          <RefreshCw
            size={16}
            className={isFetching ? "status-spinner" : ""}
          />
        </button>
      </div>

      <div className="repository-list">
        {isPending && !isError && (
          <div className="repository-state">
            <LoaderCircle size={22} className="status-spinner" />
            <span>Fetching connected repositories...</span>
          </div>
        )}

        {isError && (
          <div className="repository-state repository-error-state">
            <p>
              <strong>Unable to load repositories.</strong>
              <span>{errorMessage}</span>
            </p>

            <button
              className="text-button"
              type="button"
              onClick={() => void refetch()}
            >
              Try again
            </button>
          </div>
        )}

        {!isPending && !isError && repositories.length === 0 && (
          <div className="repository-state">
            <FolderGit2 size={25} />
            <strong>No repositories connected yet</strong>
            <span>
              Connect a GitHub repository to start understanding your codebase.
            </span>
          </div>
        )}

        {!isPending &&
          !isError &&
          repositories.map((repo) => (
            <RepositoryRow key={repo.id} repo={repo} />
          ))}
      </div>

      <div className="repository-footer">
        <GitBranch size={15} />
        <span>Repository data synced from your RepoMind workspace</span>
      </div>
    </div>
  );
}
