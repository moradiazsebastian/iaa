import assert from "node:assert/strict";
import test from "node:test";
import { monitoringTurns } from "../src/lib/monitoring-thread.ts";

test("a search recommendation stays with its results when the user sends a follow-up", () => {
  const review = {
    reason: "Faltó cubrir la reacción de la mañana.",
    next_scope: { theme: "Anuncio de transporte" },
  };
  const session = {
    messages: [{ content: "Investigá el anuncio de transporte" }],
    proposal: { id: "search", scope: { theme: "Anuncio de transporte" } },
    decisions: [{ decision: { proposal_id: "search", action: "approve" } }],
    result: { stats: { status: "succeeded" } },
    review,
  };
  const initial = monitoringTurns(session);
  assert.deepEqual(initial.slice(-2).map(({ id }) => id), ["result-search", "review-search"]);

  const followup = monitoringTurns({
    ...session,
    turns: [{
      request: { id: "question", proposal_id: "search", content: "¿Cuántos mensajes recuperaste?" },
      reply: "Recuperé 28 mensajes.",
      before_decision: false,
    }],
  });
  assert.deepEqual(followup.slice(-4).map(({ id }) => id), [
    "result-search", "review-search", "turn-user-question", "turn-reply-question",
  ]);
  assert.equal(followup.at(-3).review, review);
});

test("when another search is prepared, the earlier recommendation stays in its round", () => {
  const review = { reason: "Faltó la reacción de la mañana.", next_scope: { theme: "Transporte" } };
  const turns = monitoringTurns({
    messages: [],
    previous_pilots: [{ proposal: { id: "first", scope: {} }, result: {}, review }],
    proposal: { id: "second", scope: {} },
    result: null,
  });
  assert.deepEqual(turns.map(({ id }) => id), ["plan-first", "result-first", "review-first", "plan-second"]);
  assert.equal(turns[2].current, false);
});

test("a completed action stays unique while the orchestrator is reviewing it", () => {
  const action = { id: "split", scope: { kind: "split_topic", topic_path: "1" } };
  const turns = monitoringTurns({
    messages: [],
    proposal: { id: "first", scope: {} },
    result: {},
    decisions: [{ decision: { proposal_id: "split", action: "approve" } }],
    pending_analysis: action,
    analysis_executions: [{ proposal: action, status: "completed", reason: "División completada" }],
  });
  assert.equal(turns.filter(({ id }) => id === "analysis-split").length, 1);
});
