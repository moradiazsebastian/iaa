import assert from "node:assert/strict";
import test from "node:test";
import { monitoringTurns } from "../src/lib/monitoring-thread.ts";

test("a local analysis action keeps its own approval and result in the conversation", () => {
  const proposal = { id: "search", scope: {} };
  const action = { id: "split", scope: { kind: "split_topic", topic_path: "1" } };
  const record = (proposal_id) => ({ decision: { proposal_id, action: "approve" } });
  const base = { messages: [], proposal, result: {}, decisions: [record("search")] };
  const pending = monitoringTurns({ ...base, pending_analysis: action });
  assert.deepEqual(pending.map(({ id }) => id), ["plan-search", "decision-search-approve", "result-search", "analysis-split"]);
  assert.equal(pending.at(-1).execution, undefined);
  const execution = { proposal: action, status: "completed", reason: "Se guardó una nueva versión." };
  const resolved = monitoringTurns({
    ...base, decisions: [...base.decisions, record("split")], analysis_executions: [execution],
    turns: [{ request: { id: "say", proposal_id: "split", content: "Aprobado" }, reply: "", before_decision: true }],
  });
  assert.deepEqual(resolved.slice(-3).map(({ id }) => id), ["result-search", "turn-user-say", "analysis-split"]);
  assert.equal(resolved.at(-1).execution, execution);
});
