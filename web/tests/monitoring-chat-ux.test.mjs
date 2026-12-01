import assert from "node:assert/strict";
import test from "node:test";
import { monitoringTurns } from "../src/lib/monitoring-thread.ts";

test("an analysis review and later replies follow the completed action", () => {
  const action = { id: "reclassify", search_id: "first" };
  const turns = monitoringTurns({
    messages: [],
    proposal: { id: "first", scope: {} },
    result: { topic_version_id: action.id },
    review: { reason: "Encontré tres tópicos relevantes." },
    decisions: [{ decision: { proposal_id: "first", action: "approve" } },
      { decision: { proposal_id: action.id, action: "approve" } }],
    analysis_executions: [{ proposal: action, status: "completed" }],
    turns: [{
      request: { id: "question", proposal_id: "first", content: "¿Qué cambió?" },
      reply: "Cambiaron las etiquetas.",
      before_decision: false,
      after_analysis_id: action.id,
    }],
  });
  assert.deepEqual(turns.slice(-5).map(({ id }) => id), [
    "result-first", "analysis-reclassify", "review-first", "turn-user-question", "turn-reply-question",
  ]);
});

test("the agent closes a suggested search turn after showing the new plan", () => {
  const turns = monitoringTurns({
    messages: [],
    previous_pilots: [{
      proposal: { id: "first", scope: {} }, result: {},
      review: { reason: "Conviene ampliar el período." },
    }],
    proposal: { id: "suggested", scope: {} },
    result: null,
    turns: [{
      request: { id: "request", proposal_id: "first", content: "Prepará la búsqueda sugerida" },
      reply: "Revisá el alcance del plan.",
      before_decision: false,
      proposed_search_id: "suggested",
    }],
  });
  assert.deepEqual(turns.slice(-4).map(({ id }) => id), [
    "review-first", "turn-user-request", "plan-suggested", "turn-reply-request",
  ]);
});
