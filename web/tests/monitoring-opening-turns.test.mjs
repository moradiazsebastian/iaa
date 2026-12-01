import assert from "node:assert/strict";
import test from "node:test";
import { monitoringTurns } from "../src/lib/monitoring-thread.ts";

test("opening replies and clarification stay ahead of the first plan", () => {
  const conversation = {
    opening_turns: [
      { request: { id: "greet", content: "Hola" }, reply: "Hola, ¿qué tema te interesa?" },
      { request: { id: "topic", content: "El anuncio" }, reply: "¿Qué anuncio?" },
    ],
    messages: [],
  };
  assert.deepEqual(monitoringTurns(conversation).map(({ kind }) => kind), ["message", "reply", "message", "reply"]);
  const turns = monitoringTurns({
    ...conversation,
    opening_turns: [...conversation.opening_turns, { request: { id: "answer", content: "El de trenes" } }],
    messages: [{ id: "answer", content: "Analizar el anuncio de trenes." }],
    initial_plan_id: "plan",
    initial_plan_explanation: "Te propongo esta búsqueda.",
    proposal: { id: "plan" },
    result: null,
  });
  assert.deepEqual(turns.map(({ kind }) => kind), ["message", "reply", "message", "reply", "message", "reply", "plan"]);
  assert.equal(turns[4].content, "El de trenes");
});
