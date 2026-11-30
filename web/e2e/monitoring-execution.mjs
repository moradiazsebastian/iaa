import assert from "node:assert/strict";

export default async function checkMonitoringExecution(page) {
  const span = (id, parentId, name, kind) => ({
    id, parent_id: parentId, run_id: "approved-search", name, kind,
    started_at: "2026-11-30T13:00:01Z", ended_at: "2026-11-30T13:00:02Z", duration_ms: 1000,
    status: "ok", error: null, input: {}, output: {}, attributes: {},
    tokens_in: 0, tokens_out: 0, cost_usd: null, cache_hit: false,
  });
  const result = {
    topics: [], assignments: [], stats: { n_tweets: 4, status: "succeeded" },
    trace: {
      status: "succeeded", duration_s: 1, spans: 3, llm_calls: 0, llm_cache_hits: 0,
      tokens_in: 0, tokens_out: 0, cost_usd: 0, cost_complete: true, saved_cost_usd: 0,
      events: {},
    },
  };
  for (const includeSteps of [true, false]) {
    const id = includeSteps ? "recorded-execution" : "legacy-execution";
    await page.route(`**/api/sessions/${id}`, (route) => route.fulfill({ json: {
      id, use_llm: true, status: "completed", messages: [], decisions: [], turns: [],
      proposal: {
        id: "approved-search", scope: { theme: "Programa del domingo", keywords: ["programa"], max_tweets: 80 },
        dataset: "X", reason: "", models: {}, max_cost_usd: null, max_llm_calls: 0,
      },
      result: includeSteps ? { ...result, trace_spans: [
        span("review", "root", "review_tweets", "retrieval"),
        span("topics", "root", "split_topic", "node"),
        span("root", null, "run", "run"),
      ] } : result,
    } }));
    await page.goto(`http://127.0.0.1:3000/monitoreo/${id}`);
    await page.getByRole("heading", { name: "Resultados de la búsqueda" }).waitFor();
    await page.getByRole("button", { name: "Ejecución", exact: true }).click();
    if (includeSteps) {
      const timeline = page.getByRole("region", { name: "Ejecución paso a paso" });
      await timeline.getByText("Revisar relevancia y sentimiento", { exact: true }).waitFor();
      await timeline.getByText("Detectar y refinar tópicos", { exact: true }).waitFor();
    } else {
      await page.getByText("Esta búsqueda no tiene pasos de ejecución guardados.").waitFor();
    }
    assert.equal(await page.locator(".monitor-status").count(), 0);
    assert.equal(await page.getByText("API activa", { exact: false }).count(), 0);
  }
  for (const path of ["/historial", "/analisis"]) {
    await page.goto(`http://127.0.0.1:3000${path}`);
    await page.locator(".topbar").waitFor();
    assert.equal(await page.getByText("API activa", { exact: false }).count(), 0);
    assert.equal(await page.getByText("FUENTE ACTUAL", { exact: true }).count(), 0);
  }
  return "Ejecución con y sin traza, chip de resultado y navegación verificados";
}
