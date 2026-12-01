import assert from "node:assert/strict";

export default async function checkMonitoringInitialPlanOrder(page) {
  const fixtureId = `initial-plan-order-${Date.now()}`;
  const prompt = "Quiero analizar la conversación sobre el debate.";
  const narration = "Voy a revisar las reacciones al debate.";
  await page.addInitScript(({ id, prompt, narration }) => {
    const originalFetch = window.fetch;
    const path = `/api/sessions/${id}`;
    const session = {
      id, use_llm: true, status: "awaiting_approval", result: null, decisions: [],
      messages: [{ content: prompt }], initial_plan_id: "initial", initial_narration: narration,
      proposal: {
        id: "initial", dataset: "Dataset", reason: narration, models: {}, max_llm_calls: 1,
        scope: { theme: "Debate", source: "dataset", keywords: ["debate"], max_tweets: 80 },
      },
    };
    window.fetch = (input, options) => {
      const url = new URL(typeof input === "string" ? input : input.url, location.origin);
      if (url.pathname === "/api/options") {
        return Promise.resolve(Response.json({ llm_available: true, history_available: true }));
      }
      if (url.pathname === "/api/sessions" && options?.method === "POST") {
        return Promise.resolve(Response.json({ id }));
      }
      if (url.pathname === path) return Promise.resolve(Response.json(session));
      if (url.pathname === `${path}/messages`) {
        if (new Headers(options.headers).get("Accept") !== "text/event-stream") throw new Error("Missing SSE header");
        return Promise.resolve(new Response(new ReadableStream({
          start(controller) {
            const send = (name, data) =>
              controller.enqueue(new TextEncoder().encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`));
            send("text_delta", "Voy a revisar");
            window.finishInitialPlanFixture = () => {
              send("text_delta", " las reacciones al debate.");
              send("final", { id });
              controller.close();
            };
          },
        }), { headers: { "Content-Type": "text/event-stream" } }));
      }
      return originalFetch(input, options);
    };
  }, { id: fixtureId, prompt, narration });

  await page.goto("http://127.0.0.1:3000/");
  const question = page.getByRole("textbox", { name: "Escribí un mensaje" });
  await question.waitFor();
  await page.getByRole("button", { name: "Enviar" }).waitFor({ state: "attached" });
  await question.fill(prompt);
  await page.getByRole("button", { name: "Enviar" }).click();
  await page.getByText("Voy a revisar", { exact: true }).waitFor();
  assert.equal(await page.getByRole("region", { name: "Propuesta de búsqueda" }).count(), 0);

  await page.evaluate(() => window.finishInitialPlanFixture());
  await page.waitForURL(`**/monitoreo/${fixtureId}`);
  const checkMessages = async () => {
    const messages = page.getByRole("article", { name: "Foco Social" });
    const plan = page.getByRole("region", { name: "Propuesta de búsqueda" });
    await plan.waitFor();
    assert.equal(await messages.count(), 2);
    assert.equal(await messages.nth(0).getByText(narration, { exact: true }).count(), 1);
    assert.equal(await messages.nth(1).getByRole("region", { name: "Propuesta de búsqueda" }).count(), 1);
    assert.equal(await page.getByText(narration, { exact: true }).count(), 1);
  };
  await checkMessages();
  await page.reload();
  await checkMessages();
  return "La narración permanece antes del widget y ambos quedan en entradas separadas";
}
