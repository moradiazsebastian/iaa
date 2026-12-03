import { ApiError, requestJson, requestSessionStream } from "@/lib/api";
import type { Topic, TraceSpan, TraceSummary, TweetAssignment } from "@/lib/types";

export type Classifier = "local" | "structured" | "decisions";
export type TweetSource = "dataset" | "twitterapi";
export type LiveSearchClause = { mode: "all" | "phrase"; terms: string[] };
export type ExecutionStep = "queued" | "queued_grouping" | "queued_explorer" | "exploring_topics" | "grouped" | "labeling" | "preparing_search" | "exploring_x" | "downloading" | "classifying" | "grouping" | "reviewing" | "splitting" | "reclassifying";

interface LiveQuery {
  query: string;
  since: string;
  until: string;
}

interface LiveSearchPlan {
  queries: LiveQuery[];
  max_requests: number;
  max_request_limit?: number;
  max_cost_usd: number;
  sampled_windows: boolean;
  max_duration_seconds?: number;
}

export interface LiveCoverage {
  queries: {
    query: LiveQuery;
    status: "pending" | "finished" | "no_progress" | "provider_error";
    requests: number;
    received: number;
    unique?: number | null;
    relevant?: number | null;
    additional_unique?: number | null;
    additional_relevant?: number | null;
  }[];
  requests: number;
  received: number;
  duplicates: number;
  invalid: number;
  unique: number;
  estimated_cost_usd: number;
  partial: boolean;
  reason: "complete" | "tweet_limit" | "request_limit" | "time_limit" | "provider_error" | "no_progress";
  provider_error: string | null;
  rate_limit_hits?: number;
  retry_after_seconds?: number | null;
}

export interface PilotScope {
  theme: string;
  keywords: string[];
  since: string | null;
  until: string | null;
  max_tweets: number;
  max_download_requests?: number | null;
  source?: TweetSource;
  live_clauses?: LiveSearchClause[] | null;
  broadening_terms?: string[] | null;
  classification?: Classifier;
  sentiment_target?: string | null;
}

export type Decision =
  | { proposal_id: string; action: "approve" | "reject" }
  | { proposal_id: string; action: "edit"; scope: PilotScope };

export interface RecordedDecision {
  decision: Decision;
  resolved_at: string;
}

export interface FollowupRequest {
  id: string;
  proposal_id: string;
  content: string;
  time_zone: string;
}

export interface ConversationTurn {
  request: FollowupRequest;
  reply: string;
  before_decision: boolean;
  after_analysis_id?: string | null;
  proposed_search_id?: string | null;
}

export interface PilotProposal {
  id: string;
  scope: PilotScope;
  reason: string;
  dataset: string;
  models: Record<string, string>;
  max_cost_usd: number | null;
  max_llm_calls: number;
  max_tweet_limit?: number | null;
  max_classified?: number;
  classification_batch_size?: number;
  classification_options?: Classifier[];
  live_search?: LiveSearchPlan | null;
  topic_backend?: "kmeans" | "bertopic" | "bertopic_worker" | null;
}

export type AnalysisRequest =
  | {kind: "split_topic"; topic_path: string}
  | {kind: "explore_topics"; round_number?: number | null; sample_size?: number}
  | {kind: "reclassify"; classification: Classifier; sentiment_target?: string | null};

export interface AnalysisProposal {
  id: string;
  search_id: string;
  result_version_id: string;
  scope: AnalysisRequest;
  reason: string;
  messages: number;
  models: Record<string, string>;
  max_llm_calls: number;
  max_cost_usd: number | null;
  estimated_llm_cost_usd: number | null;
}

export interface AnalysisExecution {
  proposal: AnalysisProposal;
  status: "completed" | "unchanged" | "rejected" | "failed";
  reason: string;
  trace?: Omit<TraceSummary, "errors"> | null;
  trace_spans?: TraceSpan[];
  explorer_topics?: {
    topic_id: number; count: number; pct: number; name: string;
    description?: string | null; keywords: string[]; representative_docs: string[];
  }[] | null;
}

export interface TweetReview {
  id: string;
  text: string;
  mentions: string[];
  hashtags: string[];
  relevance: "relevant" | "irrelevant" | "uncertain";
  relevance_source: "rule" | "model";
  sentiment: "positive" | "negative" | "neutral" | "uncertain" | null;
}

export interface Coverage {
  retrieved: number;
  duplicates: number;
  included: number;
  relevance: Record<TweetReview["relevance"], number>;
  retrieved_by_keyword: Record<string, number>;
  included_by_keyword: Record<string, number>;
  classified_by_model: number;
}

export interface PilotResult {
  topics: Topic[];
  assignments: TweetAssignment[];
  stats: {
    n_tweets: number;
    status: "succeeded" | "degraded" | "no_matches" | "no_relevant" | "incomplete_search" | "source_error" | "analysis_error";
    seconds?: number;
  };
  tweet_reviews?: TweetReview[];
  coverage?: Coverage | null;
  live_coverage?: LiveCoverage | null;
  trace: Omit<TraceSummary, "status" | "errors"> & { status: PilotResult["stats"]["status"] };
  trace_spans?: TraceSpan[];
  topic_version_id?: string | null;
  topic_versions?: { id: string; topics: Topic[]; assignments: Record<string, string> }[];
}

export interface MonitoringSession {
  id: string;
  use_llm: boolean;
  source?: TweetSource;
  status: "draft" | "planning" | "awaiting_approval" | "running" | "completed" | "rejected" | "failed";
  execution_step?: ExecutionStep | null;
  messages: { id?: string | null; content: string; keywords: string[] | null }[];
  opening_turns?: { request: { id: string; content: string }; reply: string | null }[];
  initial_narration?: string | null;
  initial_plan_explanation?: string | null;
  initial_plan_id?: string | null;
  proposal: PilotProposal | null;
  decisions: RecordedDecision[];
  result: PilotResult | null;
  error: string | null;
  review?: {
    reason: string; narration?: string | null; next_scope: PilotScope | null; split_topic_path?: string | null; explorer_suggested?: boolean;
    trace?: Omit<TraceSummary, "errors"> | null; trace_spans?: TraceSpan[];
  } | null;
  previous_pilots?: { proposal: PilotProposal; result: PilotResult; review?: MonitoringSession["review"] }[];
  turns?: ConversationTurn[];
  superseded_plans?: PilotProposal[];
  pending_analysis?: AnalysisProposal | null;
  analysis_executions?: AnalysisExecution[];
  summary?: MonitoringSummary;
  initial_exploration?: {
    coverage: LiveCoverage;
    terms: string[];
    references: string[];
  } | null;
}

export interface MonitoringSummary {
  rounds: { search_id: string; unique_messages: number; new_messages: number; new_relevant: number | null; new_topic_labels: string[]; coverage_gap: string | null }[];
  unique_messages: number;
  unique_relevant: number;
  llm_cost_usd: number;
  download_cost_usd: number;
  exploration_cost_usd?: number;
  known_total_usd: number;
  llm_calls: number;
  cost_complete: boolean;
  limit_usd: number | null;
  remaining_usd: number | null;
}

export const sessionPath = (id: string) => `/api/sessions/${encodeURIComponent(id)}`;

export async function fetchMonitoringSession(path: string) {
  const session = await requestJson<MonitoringSession>(path);
  if (session.status === "running" && session.execution_step === "grouped") {
    return requestJson<MonitoringSession>(`${path}/resume-grouping`, { method: "POST" });
  }
  return session;
}

export function createSession() {
  return requestJson<MonitoringSession>("/api/sessions", {
    method: "POST",
    body: JSON.stringify({ use_llm: true, source: "auto" }),
  });
}

async function streamOperation(
  id: string, route: string, payload: unknown,
  onText: (text: string) => void, recover: (session: MonitoringSession) => boolean,
) {
  const path = sessionPath(id);
  const reload = () => requestJson<MonitoringSession>(path);
  try {
    return await requestSessionStream(`${path}/${route}`, payload, reload, onText);
  } catch (err) {
    if (err instanceof ApiError && err.status !== 409 && err.status < 500) throw err;
    const fresh = await reload().catch(() => undefined);
    if (fresh && recover(fresh)) return fresh;
    throw err;
  }
}

export function sendSituation(id: string, requestId: string, content: string, onText: (text: string) => void) {
  return streamOperation(id, "messages", {
    id: requestId, content, keywords: null, time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  }, onText, (session) => Boolean(session.opening_turns?.some((turn) => turn.request.id === requestId)));
}

export function resolveProposal(id: string, decision: Decision, onText: (text: string) => void) {
  return streamOperation(id, "decisions", decision, onText, (session) =>
    decision.action === "approve" && session.decisions.some(({ decision: saved }) =>
      saved.proposal_id === decision.proposal_id && saved.action === "approve"));
}

export function sendFollowup(id: string, request: FollowupRequest, onText: (text: string) => void) {
  return streamOperation(id, "turns", request, onText, (session) =>
    Boolean(session.turns?.some((turn) => turn.request.id === request.id && turn.request.content === request.content)));
}

export function proposeAnalysis(id: string, request: AnalysisRequest) {
  return requestJson<MonitoringSession>(`${sessionPath(id)}/analysis-actions`, {
    method: "POST",
    body: JSON.stringify(request),
  });
}
