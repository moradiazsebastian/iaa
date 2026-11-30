import type { AnalysisExecution, AnalysisProposal, ConversationTurn, MonitoringSession, PilotProposal, PilotResult, RecordedDecision } from "./monitoring";

export type MonitoringTurn =
  | { kind: "message"; id: string; content: string }
  | { kind: "reply"; id: string; content: string }
  | { kind: "decision"; id: string; record: RecordedDecision }
  | { kind: "plan"; id: string; proposal: PilotProposal; current: boolean; replaced?: boolean }
  | { kind: "result"; id: string; result: PilotResult }
  | { kind: "analysis"; id: string; proposal: AnalysisProposal; execution?: AnalysisExecution };

export function monitoringTurns(session: MonitoringSession): MonitoringTurn[] {
  const turns: MonitoringTurn[] = session.messages.map(({ content }, index) => ({
    kind: "message", id: `message-${index}`, content,
  }));
  const records = session.decisions ?? [];
  const superseded = new Map((session.superseded_plans ?? []).map((plan) => [plan.id, plan]));
  const followups = new Map<string, ConversationTurn[]>();
  for (const turn of session.turns ?? []) {
    const id = turn.request.proposal_id;
    const group = followups.get(id) ?? [];
    group.push(turn);
    followups.set(id, group);
  }
  const appendFollowups = (id: string, beforeDecision: boolean) => {
    for (const { request, reply, before_decision } of followups.get(id) ?? []) {
      if (before_decision !== beforeDecision) continue;
      turns.push({ kind: "message", id: `turn-user-${request.id}`, content: request.content });
      if (reply) turns.push({ kind: "reply", id: `turn-reply-${request.id}`, content: reply });
    }
  };
  const rounds: { proposal: PilotProposal; result: PilotResult | null; current: boolean }[] =
    (session.previous_pilots ?? []).map(({ proposal, result }) => ({
      proposal, result, current: false,
    }));
  if (session.proposal) {
    rounds.push({ proposal: session.proposal, result: session.result, current: true });
  }

  let cursor = 0;
  const appendDecision = (record: RecordedDecision) => {
    const id = record.decision.proposal_id;
    const execution = session.analysis_executions?.find(({ proposal }) => proposal.id === id);
    if (execution) {
      appendFollowups(id, true);
      turns.push({ kind: "analysis", id: `analysis-${id}`, proposal: execution.proposal, execution });
      appendFollowups(id, false);
      return;
    }
    if (session.pending_analysis?.id === id) return;
    const replaced = superseded.get(id);
    if (replaced) {
      turns.push({ kind: "plan", id: `plan-${id}`, proposal: replaced, current: false, replaced: record.decision.action === "edit" });
      appendFollowups(id, true);
    }
    turns.push({ kind: "decision", id: `decision-${id}-${record.decision.action}`, record });
    if (replaced) appendFollowups(id, false);
  };
  for (const { proposal, result, current } of rounds) {
    const resolved = records.findIndex(({ decision }, index) =>
      index >= cursor && decision.proposal_id === proposal.id,
    );
    const end = resolved === -1 && current ? records.length : resolved;
    while (cursor < end) appendDecision(records[cursor++]);
    turns.push({ kind: "plan", id: `plan-${proposal.id}`, proposal, current });
    appendFollowups(proposal.id, true);
    while (records[cursor]?.decision.proposal_id === proposal.id) appendDecision(records[cursor++]);
    if (result) turns.push({ kind: "result", id: `result-${proposal.id}`, result });
    appendFollowups(proposal.id, false);
  }
  while (cursor < records.length) appendDecision(records[cursor++]);
  if (session.pending_analysis) {
    const { id } = session.pending_analysis;
    turns.push({ kind: "analysis", id: `analysis-${id}`, proposal: session.pending_analysis });
    appendFollowups(id, true);
    appendFollowups(id, false);
  }
  return turns;
}
