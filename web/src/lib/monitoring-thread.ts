import type { AnalysisExecution, AnalysisProposal, ConversationTurn, MonitoringSession, PilotProposal, PilotResult, RecordedDecision } from "./monitoring";

export type MonitoringTurn =
  | { kind: "message"; id: string; content: string }
  | { kind: "reply"; id: string; content: string }
  | { kind: "decision"; id: string; record: RecordedDecision }
  | { kind: "plan"; id: string; proposal: PilotProposal; current: boolean; replaced?: boolean; narrated?: boolean }
  | { kind: "result"; id: string; result: PilotResult; current: boolean }
  | { kind: "review"; id: string; review: NonNullable<MonitoringSession["review"]>; current: boolean }
  | { kind: "analysis"; id: string; proposal: AnalysisProposal; execution?: AnalysisExecution };

export const initialPlanReplyId = "initial-plan-reply";

export function monitoringTurns(session: MonitoringSession): MonitoringTurn[] {
  const turns: MonitoringTurn[] = [];
  const openingIds = new Set<string>();
  for (const { request, reply } of session.opening_turns ?? []) {
    openingIds.add(request.id);
    turns.push({ kind: "message", id: `turn-user-${request.id}`, content: request.content });
    if (reply) turns.push({ kind: "reply", id: `turn-reply-${request.id}`, content: reply });
  }
  for (const [index, message] of session.messages.entries()) {
    if (message.id && openingIds.has(message.id)) continue;
    turns.push({ kind: "message", id: `message-${index}`, content: message.content });
  }
  const records = session.decisions ?? [];
  const superseded = new Map((session.superseded_plans ?? []).map((plan) => [plan.id, plan]));
  const followups = new Map<string, ConversationTurn[]>();
  for (const turn of session.turns ?? []) {
    const id = turn.after_analysis_id ?? turn.request.proposal_id;
    const group = followups.get(id) ?? [];
    group.push(turn);
    followups.set(id, group);
  }
  const planReplies = new Map<string, MonitoringTurn>();
  const appendPlan = (proposal: PilotProposal, current: boolean, replaced?: boolean) => {
    const narration = proposal.id === session.initial_plan_id
      ? session.initial_plan_explanation ?? session.initial_narration
      : null;
    if (narration) {
      turns.push({ kind: "reply", id: initialPlanReplyId, content: narration });
    }
    turns.push({ kind: "plan", id: `plan-${proposal.id}`, proposal, current, replaced, narrated: Boolean(narration) });
    const reply = planReplies.get(proposal.id);
    if (reply) turns.push(reply);
  };
  const appendFollowups = (id: string, beforeDecision: boolean, afterAnalysis = false) => {
    for (const { request, reply, before_decision, after_analysis_id, proposed_search_id } of followups.get(id) ?? []) {
      if (Boolean(after_analysis_id) !== afterAnalysis || before_decision !== beforeDecision) continue;
      turns.push({ kind: "message", id: `turn-user-${request.id}`, content: request.content });
      if (reply) {
        const response = { kind: "reply" as const, id: `turn-reply-${request.id}`, content: reply };
        if (proposed_search_id) planReplies.set(proposed_search_id, response);
        else turns.push(response);
      }
    }
  };
  const rounds: { proposal: PilotProposal; result: PilotResult | null; review?: MonitoringSession["review"]; current: boolean }[] =
    (session.previous_pilots ?? []).map(({ proposal, result, review }) => ({
      proposal, result, review, current: false,
    }));
  if (session.proposal) {
    rounds.push({ proposal: session.proposal, result: session.result, review: session.review, current: true });
  }
  const analysisReviews = new Map<string, MonitoringTurn>();

  let cursor = 0;
  const appendDecision = (record: RecordedDecision) => {
    const id = record.decision.proposal_id;
    const execution = session.analysis_executions?.find(({ proposal }) => proposal.id === id);
    if (execution) {
      appendFollowups(id, true);
      turns.push({ kind: "analysis", id: `analysis-${id}`, proposal: execution.proposal, execution });
      const review = analysisReviews.get(id);
      if (review) turns.push(review);
      appendFollowups(id, false);
      appendFollowups(id, false, true);
      return;
    }
    if (session.pending_analysis?.id === id) return;
    const replaced = superseded.get(id);
    if (replaced) {
      appendPlan(replaced, false, record.decision.action === "edit");
      appendFollowups(id, true);
    }
    turns.push({ kind: "decision", id: `decision-${id}-${record.decision.action}`, record });
    if (replaced) appendFollowups(id, false);
  };
  for (const { proposal, result, review, current } of rounds) {
    const resolved = records.findIndex(({ decision }, index) =>
      index >= cursor && decision.proposal_id === proposal.id,
    );
    const end = resolved === -1 && current ? records.length : resolved;
    while (cursor < end) appendDecision(records[cursor++]);
    appendPlan(proposal, current);
    appendFollowups(proposal.id, true);
    while (records[cursor]?.decision.proposal_id === proposal.id) appendDecision(records[cursor++]);
    if (result) turns.push({ kind: "result", id: `result-${proposal.id}`, result, current });
    if (review) {
      const turn = { kind: "review" as const, id: `review-${proposal.id}`, review, current };
      const version = result?.topic_version_id;
      if (version && session.analysis_executions?.some(({ proposal }) => proposal.id === version)) {
        analysisReviews.set(version, turn);
      } else {
        turns.push(turn);
      }
    }
    appendFollowups(proposal.id, false);
  }
  while (cursor < records.length) appendDecision(records[cursor++]);
  if (session.pending_analysis && !session.analysis_executions?.some(
    ({ proposal }) => proposal.id === session.pending_analysis?.id,
  )) {
    const { id } = session.pending_analysis;
    turns.push({ kind: "analysis", id: `analysis-${id}`, proposal: session.pending_analysis });
    appendFollowups(id, true);
    appendFollowups(id, false);
  }
  return turns;
}
