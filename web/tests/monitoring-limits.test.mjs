import assert from "node:assert/strict";
import test from "node:test";
import { monitoringLimits } from "../src/lib/monitoring-input.ts";

test("editing uses backend limits for messages, downloads and classification", () => {
  assert.deepEqual(monitoringLimits({
    scope: { source: "twitterapi" },
    max_tweet_limit: 1200,
    max_classified: 600,
    classification_batch_size: 10,
    live_search: { max_request_limit: 60 },
  }), { messages: 1200, requests: 60, classified: 600, batchSize: 10 });
});

test("saved proposals without limit metadata can use the expanded ceilings", () => {
  assert.deepEqual(monitoringLimits({ scope: { source: "twitterapi" } }), {
    messages: 2000, requests: 100, classified: 2000, batchSize: 20,
  });
  assert.equal(monitoringLimits({ scope: { source: "dataset" } }).messages, 5000);
  assert.equal(monitoringLimits({ scope: {}, max_tweet_limit: null }).messages, 5000);
  assert.equal(monitoringLimits({ scope: {}, live_search: { max_request_limit: 10 } }).requests, 10);
});
