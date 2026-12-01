import assert from "node:assert/strict";

export default async function checkMonitoringChatUx(page) {
  const scope = { theme: "Anuncio de transporte", source: "dataset", keywords: ["transporte"], max_tweets: 80 };
  const plan = (id) => ({ id, scope, reason: "", dataset: "Dataset", models: {}, max_cost_usd: null, max_llm_calls: 0 });
  const result = {
    topics: [], assignments: [], stats: { n_tweets: 1, status: "succeeded" }, trace: {},
    tweet_reviews: [{ id: "test-post", text: "Anuncio de transporte", mentions: [], hashtags: [], relevance: "relevant" }],
  };
  const review = { reason: "Conviene incluir las reacciones de la mañana.", next_scope: scope };
  const state = {
    id: "chat-ux-test", use_llm: true, status: "completed", proposal: plan("first"),
    messages: [{ content: "Investigá el anuncio." }], result, review, decisions: [],
    summary: {
      rounds: [{ search_id: "first", new_messages: 1, unique_messages: 1, new_topic_labels: [] }],
      unique_messages: 1, unique_relevant: 1, cost_complete: true, known_total_usd: 0,
      download_cost_usd: 0, llm_cost_usd: 0, llm_calls: 0,
    },
  };
  const requests = [];
  const viewport = page.viewportSize();
  const routePattern = "**/api/sessions/chat-ux-test**";
  await page.route(routePattern, async (route) => {
    if (route.request().method() === "POST") {
      requests.push(new URL(route.request().url()).pathname.split("/").at(-1));
      const request = route.request().postDataJSON();
      assert.equal(request.proposal_id, "first");
      assert.equal(request.content, "Prepará la búsqueda sugerida");
      state.previous_pilots = [{ proposal: state.proposal, result, review }];
      state.proposal = plan("suggested");
      state.result = state.review = null;
      state.status = "awaiting_approval";
      state.turns = [{
        request, before_decision: false, proposed_search_id: "suggested",
        reply: "Preparé la búsqueda sugerida. Revisá el alcance antes de aprobarla.",
      }];
    }
    await route.fulfill({ json: state });
  });
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("http://127.0.0.1:3000/monitoreo/chat-ux-test");
    const summary = page.getByRole("region", { name: "Resumen de la sesión" });
    const trigger = page.getByRole("button", { name: "Resumen de la sesión" });
    const thread = page.getByRole("region", { name: "Hilo de la conversación" });
    const last = thread.locator(".chat-message-row").last();
    await trigger.waitFor();
    assert.equal(await summary.isVisible(), false);
    await trigger.hover();
    await summary.waitFor();
    await page.mouse.move(0, 0);
    await summary.waitFor({ state: "hidden" });
    await page.setViewportSize({ width: 390, height: 800 });
    await trigger.press("Enter");
    await summary.waitFor();
    const bounds = await summary.boundingBox();
    assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 390);
    await trigger.press("Escape");
    await summary.waitFor({ state: "hidden" });
    assert.equal(await thread.getByRole("region", { name: "Resumen de la sesión", includeHidden: true }).count(), 0);
    assert.equal(await thread.locator(".monitor-results").getByText("Reclasificar mensajes guardados").count(), 1);
    await last.getByText(review.reason).waitFor();
    assert.equal(await thread.getByRole("button", { name: /Preparar otra búsqueda/ }).count(), 0);
    const composer = page.getByRole("textbox", { name: "Escribí un mensaje" });
    await composer.fill("Prepará la búsqueda sugerida");
    await composer.press("Enter");
    await last.getByText("Preparé la búsqueda sugerida.", { exact: false }).waitFor();
    assert.equal(await thread.getByRole("button", { name: "Aprobar y ejecutar" }).count(), 1);
    assert.deepEqual(requests, ["turns"]);
  } finally {
    await page.unroute(routePattern);
    if (viewport) await page.setViewportSize(viewport);
  }
  return "Resumen, alineación y continuidad por chat verificados";
}
