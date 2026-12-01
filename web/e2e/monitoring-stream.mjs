import assert from "node:assert/strict";

export default async function checkMonitoringStream(page) {
  const fixtureId = `chat-stream-test-${Date.now()}`;
  await page.addInitScript((id) => {
    const originalFetch = window.fetch;
    const path = `/api/sessions/${id}`;
    const scope = { theme: "Debate", source: "dataset", keywords: ["debate"], max_tweets: 80 };
    const state = {
      id, use_llm: true, status: "awaiting_approval",
      proposal: { id: "plan", scope, dataset: "Dataset", reason: "", models: {}, max_llm_calls: 1 },
      messages: [{ content: "Investigá el debate." }], result: null, decisions: [],
    };
    window.fetch = (input, options) => {
      const url = new URL(typeof input === "string" ? input : input.url, location.origin);
      if (url.pathname === path) {
        return Promise.resolve(Response.json({ ...state, turns: JSON.parse(sessionStorage.getItem(id) ?? "[]") }));
      }
      if (url.pathname === `${path}/turns`) {
        const request = JSON.parse(options.body);
        if (new Headers(options.headers).get("Accept") !== "text/event-stream") throw new Error("Missing SSE header");
        return Promise.resolve(new Response(new ReadableStream({
          start(controller) {
            const send = (name, data) => controller.enqueue(new TextEncoder().encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`));
            send("text_delta", "El plan incluye");
            window.finishMonitoringFixture = () => {
              sessionStorage.setItem(id, JSON.stringify([{
                request, reply: "El plan incluye el debate de la mañana.", before_decision: true,
              }]));
              send("text_delta", " el debate de la mañana.");
              send("final", { id });
              controller.close();
            };
          },
        }), { headers: { "Content-Type": "text/event-stream" } }));
      }
      return originalFetch(input, options);
    };
  }, fixtureId);
  await page.goto(`http://127.0.0.1:3000/monitoreo/${fixtureId}`);
  const question = page.getByRole("textbox", { name: "Escribí un mensaje" });
  await question.fill("¿Qué incluye el plan?");
  await question.press("Enter");
  await page.getByText("El plan incluye", { exact: true }).waitFor();
  assert.equal(await page.getByText("El plan incluye el debate de la mañana.", { exact: true }).count(), 0);
  await page.evaluate(() => window.finishMonitoringFixture());
  await page.getByText("El plan incluye el debate de la mañana.", { exact: true }).waitFor();
  await page.reload();
  await page.getByText("El plan incluye el debate de la mañana.", { exact: true }).waitFor();
  assert.equal(await page.getByText("El plan incluye el debate de la mañana.", { exact: true }).count(), 1);
  return "El chat muestra el fragmento antes del cierre y el texto guardado una sola vez";
}
