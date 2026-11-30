import assert from "node:assert/strict";
import test from "node:test";
import { editedDateTime, localDateTime, splitKeywords, validKeywords } from "../src/lib/monitoring-input.ts";

test("keywords entered in chat become a bounded, deduplicated list", () => {
  const keywords = splitKeywords(" debate, propuestas económicas \n debate, ");
  assert.deepEqual(keywords, ["debate", "propuestas económicas"]);
  assert.equal(validKeywords(keywords), true);
  assert.equal(validKeywords(splitKeywords("  ,  ")), false);
  assert.equal(validKeywords(["x".repeat(101)]), false);
  assert.equal(validKeywords(Array.from({ length: 21 }, (_, i) => String(i))), false);
});

test("editing the tweet limit preserves the exact approved timestamps", () => {
  const original = "2026-10-12T17:30:45.123+02:00";
  assert.equal(editedDateTime(localDateTime(original), original), original);
  assert.equal(editedDateTime("", original), null);
  const edited = "2026-10-13T14:00";
  assert.equal(localDateTime(editedDateTime(edited, original)), edited);
});
