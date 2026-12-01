import assert from "node:assert/strict";
import test from "node:test";
import { readEvents } from "../src/lib/event-stream.ts";

test("SSE preserves UTF-8 text split across chunks and ignores heartbeats", async () => {
  const source = ': listo\n\nevent: text_delta\r\ndata: "Reacción"\r\n\r\nevent: final\ndata: {"id":"abc"}\n\n';
  const bytes = new TextEncoder().encode(source);
  const stream = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  });
  const events = [];
  for await (const event of readEvents(stream)) events.push(event);
  assert.deepEqual(events, [
    { name: "text_delta", data: "Reacción" },
    { name: "final", data: { id: "abc" } },
  ]);
});
