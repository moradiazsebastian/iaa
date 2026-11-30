import { requestJson } from "@/lib/api";
import type { Topic, TweetAssignment } from "@/lib/types";

export interface PilotScope {
  theme: string;
  keywords: string[];
  since: string | null;
  until: string | null;
  max_tweets: number;
}

export type Decision =
  | { proposal_id: string; action: "approve" | "reject" }
  | { proposal_id: string; action: "edit"; scope: PilotScope };

export interface PilotProposal {
  id: string;
  scope: PilotScope;
  reason: string;
  dataset: string;
  models: Record<string, string>;
  max_cost_usd: number | null;
  max_llm_calls: number;
}

export interface PilotResult {
  topics: Topic[];
  assignments: TweetAssignment[];
  stats: {
    n_tweets: number;
    status: "succeeded" | "degraded" | "no_matches";
    seconds?: number;
  };
  trace: {
    llm_calls?: number;
    cost_complete?: boolean;
    cost_usd?: number;
  };
}

export interface MonitoringSession {
  id: string;
  use_llm: boolean;
  status: "draft" | "planning" | "awaiting_approval" | "running" | "completed" | "rejected" | "failed";
  messages: { content: string; keywords: string[] | null }[];
  proposal: PilotProposal | null;
  decisions: { decision: Decision; resolved_at: string }[];
  result: PilotResult | null;
  error: string | null;
}

export const sessionPath = (id: string) => `/api/sessions/${encodeURIComponent(id)}`;

export function createSession(useLlm: boolean) {
  return requestJson<MonitoringSession>("/api/sessions", {
    method: "POST",
    body: JSON.stringify({ use_llm: useLlm }),
  });
}

export function sendSituation(id: string, content: string, keywords: string[] | null) {
  return requestJson<MonitoringSession>(`${sessionPath(id)}/messages`, {
    method: "POST",
    body: JSON.stringify({ content, keywords }),
  });
}

export function resolveProposal(id: string, decision: Decision) {
  return requestJson<MonitoringSession>(`${sessionPath(id)}/decisions`, {
    method: "POST",
    body: JSON.stringify(decision),
  });
}
