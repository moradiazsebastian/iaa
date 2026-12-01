export interface AnalysisOptions {
  methods: string[];
  llm_available: boolean;
  llm_provider: string;
  llm_model: string;
  llm_models?: ModelOption[];
  dataset: string;
  dataset_has_labels: boolean;
  history_available?: boolean;
  auth_required?: boolean;
  live_search_available?: boolean;
  background_methods?: string[];
}

export interface ModelOption {
  id: string;
  label: string;
}

export interface AnalysisRequest {
  theme: string;
  keywords: string[] | null;
  method: string;
  n_topics: number | null;
  n_subtopics: number | null;
  depth: number;
  max_tweets: number;
  since: string | null;
  until: string | null;
  use_llm: boolean;
  model?: string | null;
  evaluate: boolean;
  background?: boolean;
  run_id?: string;
}

export interface Topic {
  path: string;
  name: string;
  description: string;
  level: number;
  n_tweets: number;
  share_of_parent: number;
  share_of_total: number;
  sample_tweet_ids: string[];
}

export interface TweetAssignment {
  id: string;
  topic_path: string;
  topic: string;
  subtopic: string;
  text: string;
}

export interface RunStats {
  seconds: number;
  n_tweets: number;
  llm_calls: number;
  llm_cache_hits: number;
  status?: RunStatus;
  tokens_in?: number;
  tokens_out?: number;
  cost_usd?: number;
}

export type RunStatus = "queued" | "running" | "succeeded" | "degraded" | "failed" | "cancelled";

export interface QueuedRun {
  run_id: string;
  status: RunStatus;
}

export interface ClusterMetrics {
  n?: number;
  ari?: number;
  nmi?: number;
  matched_accuracy?: number;
  matching?: Record<string, string>;
  n_pred?: number;
  n_gold?: number;
}

export interface EvaluationMetrics {
  topics?: ClusterMetrics | null;
  subtopics?: ClusterMetrics | null;
}

/** De dónde salieron las keywords y cuántos mensajes trajo cada una (ver schemas.KeywordPlan). */
export interface KeywordPlan {
  source: "user" | "theme" | "llm" | "grounded";
  proposed: string[];
  probe_hits: Record<string, number>;
  n_probe: number | null;
  discarded: string[];
  added: string[];
  final: string[];
  hits: Record<string, number>;
}

export interface AnalysisResult {
  run_id?: string;
  theme: string;
  method: string;
  llm: string | null;
  keywords: string[];
  keyword_plan?: KeywordPlan | null;
  stats: RunStats;
  topics: Topic[];
  assignments: TweetAssignment[];
  metrics: EvaluationMetrics | null;
}

// --- Historial -----------------------------------------------------------------

export interface RunSummary {
  background?: boolean;
  id: string;
  user_email: string | null;
  status: RunStatus;
  theme: string;
  method: string;
  llm: string | null;
  keywords: string[];
  created_at: string;
  finished_at: string | null;
  n_tweets: number | null;
  cost_usd: number | null;
}

export interface RunList {
  runs: RunSummary[];
  total: number;
}

export interface HistoryEntry {
  kind: "quick" | "session";
  id: string;
  theme: string;
  status: string;
  user_email: string | null;
  created_at: string;
  n_tweets: number | null;
  cost_usd: number | null;
  method: string | null;
  llm: string | null;
}

export interface HistoryPage {
  entries: HistoryEntry[];
  total: number;
}

export interface RunDetail extends RunSummary {
  params: Record<string, unknown>;
  /** null en corridas anteriores a que se guardara el plan. */
  keyword_plan: KeywordPlan | null;
  stats: Partial<RunStats>;
  metrics: EvaluationMetrics | null;
  error: string | null;
  topics: Topic[];
  assignments: TweetAssignment[];
}

// --- Traza ---------------------------------------------------------------------

export type SpanKind = "run" | "node" | "llm" | "retrieval" | "clustering" | "event";

export interface TraceSpan {
  id: string;
  parent_id: string | null;
  run_id: string;
  name: string;
  kind: SpanKind;
  started_at: string;
  ended_at: string;
  duration_ms: number;
  status: "ok" | "error";
  error: string | null;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number | null;
  cache_hit: boolean;
  attributes: Record<string, unknown>;
}

export interface TraceSummary {
  status: RunStatus | "incompleta";
  duration_s: number | null;
  spans: number;
  llm_calls: number;
  llm_cache_hits: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  cost_complete: boolean;
  saved_cost_usd: number;
  events: Record<string, number>;
  errors: { span: string; error: string }[];
}

export interface Trace {
  summary: TraceSummary;
  spans: TraceSpan[];
}
