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

test("text corrections and explicit approvals render in order around their plan versions", () => {
  const turns = monitoringTurns({
    messages: [{ content: "Programa del domingo" }],
    superseded_plans: [proposal("old")],
    decisions: [record("old", "edit"), record("new", "approve")],
    proposal: proposal("new"),
    result,
    turns: [
      { request: { id: "u1", proposal_id: "old", content: "Desde las 22" }, reply: "Ajusté el plan.", before_decision: true },
      { request: { id: "u2", proposal_id: "new", content: "Aprobá" }, reply: "", before_decision: true },
      { request: { id: "u3", proposal_id: "new", content: "¿Cuántos?" }, reply: "Cuatro.", before_decision: false },
    ],
  });
  assert.deepEqual(turns.map(({ id }) => id), [
    "message-0", "plan-old", "turn-user-u1", "turn-reply-u1", "decision-old-edit",
    "plan-new", "turn-user-u2", "decision-new-approve", "result-new", "turn-user-u3", "turn-reply-u3",
  ]);
  assert.equal(turns[1].replaced, true);
});
