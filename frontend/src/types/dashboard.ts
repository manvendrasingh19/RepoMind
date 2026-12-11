export interface JobAnalytics {
  total: number;
  queued: number;
  running: number;
  completed: number;
  failed: number;
}

export interface LanguageAnalytics {
  language: string;
  file_count: number;
}

export interface DashboardAnalytics {
  connected_repositories: number;
  indexed_files: number;
  code_symbols: number;
  analysis_jobs: JobAnalytics;
  languages: LanguageAnalytics[];
}
