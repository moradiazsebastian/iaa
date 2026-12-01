import assert from "node:assert/strict";
import test from "node:test";
import { effectiveSearchLabels } from "../src/lib/monitoring-input.ts";

test("X plan labels follow revised clauses when analysis keywords stay unchanged", () => {
  const scope = {
    source: "twitterapi",
    keywords: ["programa del domingo"],
    live_clauses: [{ mode: "phrase", terms: ["programa del domingo"] }],
  };
  const revised = {
    ...scope,
    live_clauses: [
      { mode: "all", terms: ["entrevista", "Rebord"] },
      { mode: "phrase", terms: ["domingo  en vivo"] },
      { mode: "all", terms: ["entrevista", "Rebord"] },
    ],
  };
  assert.deepEqual(effectiveSearchLabels(scope), ['"programa del domingo"']);
  assert.deepEqual(effectiveSearchLabels(revised), ["entrevista Rebord", '"domingo en vivo"']);
});

test("X plans without explicit clauses search the keywords as exact phrases", () => {
  assert.deepEqual(
    effectiveSearchLabels({ source: "twitterapi", keywords: ["debate electoral"], live_clauses: null }),
    ['"debate electoral"'],
  );
});

test("dataset plans still show their literal keyword labels", () => {
  assert.deepEqual(
    effectiveSearchLabels({ source: "dataset", keywords: ["debate", "voto"] }),
    ["debate", "voto"],
  );
});
