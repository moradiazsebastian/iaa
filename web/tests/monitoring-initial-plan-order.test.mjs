import assert from "node:assert/strict";
import test from "node:test";
import { initialPlanReplyId, monitoringTurns } from "../src/lib/monitoring-thread.ts";

const proposal = { id: "initial", scope: { theme: "Debate" } };
const narration = "Voy a revisar el debate.";
const session = {
  messages: [{ content: "¿Qué se dijo en el debate?" }],
  decisions: [],
  initial_plan_id: proposal.id,
  initial_narration: narration,
  proposal,
  result: null,
};

test("initial plan narration keeps a separate message before the widget when hydrated", () => {
  const turns = monitoringTurns(JSON.parse(JSON.stringify(session)));

  assert.deepEqual(turns.map(({ kind }) => kind), ["message", "reply", "plan"]);
  assert.deepEqual(turns[1], { kind: "reply", id: initialPlanReplyId, content: narration });
  assert.equal(turns[2].narrated, true);
});

test("the narration stays with the original plan when it is replaced", () => {
  const turns = monitoringTurns({
    ...session,
    superseded_plans: [proposal],
    decisions: [{ decision: { proposal_id: proposal.id, action: "edit" } }],
    proposal: { ...proposal, id: "revised" },
  });

  assert.deepEqual(turns.map(({ id }) => id), [
    "message-0", initialPlanReplyId, "plan-initial", "decision-initial-edit", "plan-revised",
  ]);
  assert.equal(turns[2].narrated, true);
  assert.equal(turns[4].narrated, false);
});
