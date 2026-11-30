import assert from "node:assert/strict";
import test from "node:test";
import { monitoringTurns } from "../src/lib/monitoring-thread.ts";

const record = (proposal_id, action) => ({
  decision: { proposal_id, action }, resolved_at: "2026-11-30T13:00:00Z",
});
const proposal = (id) => ({ id, scope: { theme: "Programa del domingo" } });
const result = { stats: { status: "succeeded" } };

test("the conversation restores previous pilots before the next pending proposal", () => {
  const session = {
    messages: [{ content: "Qué pasó en el programa del domingo" }],
    decisions: [record("old-version", "edit"), record("first", "approve"), record("second-draft", "edit")],
    previous_pilots: [{ proposal: proposal("first"), result }],
    proposal: proposal("second"),
    result: null,
  };
  const turns = monitoringTurns(session);
  assert.deepEqual(turns.map(({ id }) => id), [
    "message-0", "decision-old-version-edit", "plan-first", "decision-first-approve",
    "result-first", "decision-second-draft-edit", "plan-second",
  ]);
  assert.deepEqual(turns.filter(({ kind }) => kind === "plan").map(({ current }) => current), [false, true]);
});

test("a result appears after its approval in an existing conversation", () => {
  const turns = monitoringTurns({
    messages: [{ content: "Debate de anoche" }],
    decisions: [record("only", "approve")],
    proposal: proposal("only"),
    result,
  });
  assert.deepEqual(turns.map(({ kind }) => kind), ["message", "plan", "decision", "result"]);
  assert.equal(turns.at(-1).result, result);
});

test("legacy sessions without a stored decision still display their plan and result", () => {
  assert.deepEqual(monitoringTurns({
    messages: [], proposal: proposal("legacy"), result,
  }).map(({ kind }) => kind), ["plan", "result"]);
});
