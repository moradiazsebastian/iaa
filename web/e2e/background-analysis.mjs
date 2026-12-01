import assert from "node:assert/strict";

export default async function checkBackgroundAnalysis(page) {
  let status = "queued";
  let cancelled = false;
  let runId = "worker-browser-test";
  const runRoutes = /\/api\/runs\/[^/?]+(?:\/(?:trace|cancel))?$/;
  await page.route("**/api/options", (route) => route.fulfill({ json: {
    methods: ["kmeans", "lda", "bertopic"], background_methods: ["kmeans", "bertopic"],
    llm_available: false, dataset: "fixture.csv", dataset_has_labels: false, history_available: true,
  } }));
  await page.route("**/api/runs", (route) => {
    const request = route.request().postDataJSON();
    assert.equal(request.method, "bertopic");
    assert.equal(request.background, true);
    runId = request.run_id;
    return route.fulfill({ status: 202, json: { run_id: runId, status } });
  });
  await page.route(runRoutes, (route) => {
    const url = route.request().url();
    if (url.endsWith("/cancel")) {
      cancelled = true;
      status = "cancelled";
      return route.fulfill({ json: { run_id: runId, status } });
    }
    if (url.endsWith("/trace")) return route.fulfill({ json: { summary: { status: "incompleta" }, spans: [] } });
    return route.fulfill({ json: {
      id: runId, status, background: true, theme: "Elecciones",
      created_at: "2026-11-30T12:00:00Z", stats: {}, topics: [], assignments: [],
    } });
  });
  try {
    await page.goto("http://127.0.0.1:3000/corridas/worker-browser-test");
    await page.goto("http://127.0.0.1:3000/analisis");
    await page.getByLabel("Palabras clave").fill("debate, voto");
    await page.getByText("Parámetros avanzados", { exact: true }).click();
    await page.getByLabel("Método de agrupamiento").selectOption("bertopic");
    assert.equal(await page.getByRole("checkbox", { name: /Ejecutar en segundo plano/ }).isChecked(), true);
    await page.locator("form button[type=submit]").click();
    await page.getByRole("button", { name: "Cancelar corrida" }).waitFor();
    await page.getByText("La corrida comenzará cuando haya un worker disponible.").waitFor();
    await page.getByRole("button", { name: "Cancelar corrida" }).click();
    await page.getByText("Cancelada", { exact: true }).waitFor();
    assert.equal(cancelled, true);
  } finally {
    await page.unroute("**/api/options");
    await page.unroute("**/api/runs");
    await page.unroute(runRoutes);
  }
  return "La web envía BERTopic a la cola y actualiza el estado al cancelar";
}
