import {
  GitBranch,
  FileCode2,
  Network,
  Activity,
  Sparkles,
  ArrowRight,
  CircleCheck,
  LoaderCircle,
  CircleX,
  Clock3,
} from "lucide-react";

import { lazy, Suspense } from "react";

import StatCard from "../components/dashboard/StatCard";
import RecentRepositories from "../components/dashboard/RecentRepositories";
import { useDashboardAnalytics } from "../hooks/useDashboardAnalytics";

const LanguageChart = lazy(
  () => import("../components/dashboard/LanguageChart"),
);

function formatNumber(value: number): string {
  return value.toLocaleString();
}

export default function DashboardPage() {
  const {
    data: analytics,
    isPending,
    isError,
    error,
  } = useDashboardAnalytics();

  const displayValue = (value?: number) => {
    if (isPending) return "…";
    if (isError || value === undefined) return "—";
    return formatNumber(value);
  };

  const jobs = analytics?.analysis_jobs;

  const jobDescription = isPending
    ? "Loading job statistics"
    : isError
      ? "Analytics unavailable"
      : jobs
        ? `${jobs.completed} completed · ${jobs.running + jobs.queued} active · ${jobs.failed} failed`
        : "No indexing jobs yet";

  return (
    <div className="dashboard">
      <section className="welcome-section">
        <div>
          <div className="eyebrow">
            <Sparkles size={14} />
            YOUR DEVELOPER WORKSPACE
          </div>

          <h1>
            Welcome to RepoMind<span>.</span>
          </h1>

          <p>
            Understand your codebase. Explore its architecture.
            Build with confidence.
          </p>
        </div>

        <div className="welcome-date">
          <span className="status-dot" />
          Workspace ready
        </div>
      </section>

      {isError && (
        <div className="analytics-error-banner" role="alert">
          <CircleX size={17} />
          <span>
            Dashboard analytics could not be loaded.
            {error instanceof Error ? ` ${error.message}` : ""}
          </span>
        </div>
      )}

      <section className="stats-grid">
        <StatCard
          title="Connected repositories"
          value={displayValue(analytics?.connected_repositories)}
          description={
            isPending
              ? "Loading workspace"
              : "Connected GitHub repositories"
          }
          icon={GitBranch}
          accent="blue"
        />

        <StatCard
          title="Indexed files"
          value={displayValue(analytics?.indexed_files)}
          description="Across active indexed snapshots"
          icon={FileCode2}
          accent="purple"
        />

        <StatCard
          title="Code symbols"
          value={displayValue(analytics?.code_symbols)}
          description="Extracted from active snapshots"
          icon={Network}
          accent="cyan"
        />

        <StatCard
          title="Analysis jobs"
          value={displayValue(jobs?.total)}
          description={jobDescription}
          icon={Activity}
          accent="orange"
        />
      </section>

      <section className="content-grid">
        <RecentRepositories />

        <Suspense
          fallback={
            <div className="panel">
              <p>Loading language analytics...</p>
            </div>
          }
        >
          <LanguageChart
            languages={analytics?.languages ?? []}
            isLoading={isPending}
            isError={isError}
          />
        </Suspense>
      </section>

      <section className="bottom-grid">
        <div className="panel activity-panel">
          <div className="panel-heading">
            <div>
              <h3>Indexing overview</h3>
              <p>Actual indexing job status across your workspace</p>
            </div>

            <button
              className="icon-button"
              type="button"
              aria-label="Indexing overview"
            >
              <Clock3 size={18} />
            </button>
          </div>

          {isPending && (
            <div className="repository-state">
              <LoaderCircle size={21} className="status-spinner" />
              <span>Loading indexing statistics...</span>
            </div>
          )}

          {isError && (
            <div className="repository-state">
              <span>Indexing statistics are unavailable.</span>
            </div>
          )}

          {analytics && !isError && (
            <>
              <div className="activity-item">
                <div className="activity-icon success">
                  <CircleCheck size={17} />
                </div>

                <div>
                  <strong>Completed jobs</strong>
                  <p>Successfully completed indexing operations</p>
                </div>

                <span className="activity-time">
                  {formatNumber(analytics.analysis_jobs.completed)}
                </span>
              </div>

              <div className="activity-item">
                <div className="activity-icon processing">
                  <LoaderCircle size={17} />
                </div>

                <div>
                  <strong>Active jobs</strong>
                  <p>Queued or currently running</p>
                </div>

                <span className="activity-time">
                  {formatNumber(
                    analytics.analysis_jobs.queued +
                      analytics.analysis_jobs.running,
                  )}
                </span>
              </div>

              <div className="activity-item">
                <div className="activity-icon failure">
                  <CircleX size={17} />
                </div>

                <div>
                  <strong>Failed jobs</strong>
                  <p>Operations that require attention</p>
                </div>

                <span className="activity-time">
                  {formatNumber(analytics.analysis_jobs.failed)}
                </span>
              </div>
            </>
          )}
        </div>

        <div className="ai-banner">
          <div className="ai-banner-icon">
            <Sparkles size={23} />
          </div>

          <span className="ai-label">INTRODUCING REPOMIND AI</span>

          <h3>Your codebase, understood.</h3>

          <p>
            Ask questions, discover dependencies, and understand
            complex code without manually exploring every file.
          </p>

          <button className="ai-button" type="button">
            Explore AI assistant
            <ArrowRight size={16} />
          </button>
        </div>
      </section>

      <footer className="dashboard-footer">
        <span>RepoMind © 2026</span>
        <span>Built for developers, by developers.</span>
      </footer>
    </div>
  );
}
