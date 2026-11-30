import type { MonitoringSession, PilotProposal, PilotResult, RecordedDecision } from "./monitoring";

export type MonitoringTurn =
  | { kind: "message"; id: string; content: string }
  | { kind: "decision"; id: string; record: RecordedDecision }
  | { kind: "plan"; id: string; proposal: PilotProposal; current: boolean }
  | { kind: "result"; id: string; result: PilotResult };

export function monitoringTurns(session: MonitoringSession): MonitoringTurn[] {
  const turns: MonitoringTurn[] = session.messages.map(({ content }, index) => ({
    kind: "message", id: `message-${index}`, content,
  }));
  const records = session.decisions ?? [];
  const rounds: { proposal: PilotProposal; result: PilotResult | null; current: boolean }[] =
    (session.previous_pilots ?? []).map(({ proposal, result }) => ({
      proposal, result, current: false,
    }));
  if (session.proposal) {
    rounds.push({ proposal: session.proposal, result: session.result, current: true });
  }

  let cursor = 0;
  const appendDecision = (record: RecordedDecision) => turns.push({
    kind: "decision", id: `decision-${record.decision.proposal_id}-${record.decision.action}`, record,
  });
  for (const { proposal, result, current } of rounds) {
    const resolved = records.findIndex(({ decision }, index) =>
      index >= cursor && decision.proposal_id === proposal.id,
    );
    const end = resolved === -1 && current ? records.length : resolved;
    while (cursor < end) appendDecision(records[cursor++]);
    turns.push({ kind: "plan", id: `plan-${proposal.id}`, proposal, current });
    while (records[cursor]?.decision.proposal_id === proposal.id) appendDecision(records[cursor++]);
    if (result) turns.push({ kind: "result", id: `result-${proposal.id}`, result });
  }
  while (cursor < records.length) appendDecision(records[cursor++]);
  return turns;
}
