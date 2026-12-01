import assert from "node:assert/strict";

export default async function checkMonitoringProgressPosition(page) {
  const state = {
    id: "progress-position-test", use_llm: true, status: "running", execution_step: "downloading",
    messages: [{ content: "Investigá el anuncio." }], proposal: null, decisions: [], result: null,
  };
  const originalViewport = page.viewportSize();
  await page.route("**/api/sessions/progress-position-test", (route) => route.fulfill({ json: state }));
  try {
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("http://127.0.0.1:3000/monitoreo/progress-position-test");
      const progress = page.getByRole("status").filter({ hasText: "Descargando mensajes de la fuente…" });
      const composer = page.getByRole("textbox", { name: "Escribí un mensaje" });
      await progress.waitFor();
      assert.equal(await progress.getByRole("article", { name: "Foco Social" }).count(), 1);
      assert.equal(await page.locator(".chat-session-heading .monitor-status-spinner").count(), 0);
      assert.equal(await progress.evaluate((message) => message.nextElementSibling?.matches(".monitor-composer")), true);
      assert.ok((await progress.boundingBox()).y < (await composer.boundingBox()).y);
    }
    state.execution_step = "grouping";
    await page.getByRole("status").filter({ hasText: "Agrupando los mensajes por tópico…" }).waitFor();
    state.status = "completed";
    state.execution_step = null;
    await page.locator(".monitor-status-spinner").waitFor({ state: "detached" });
  } finally {
    if (originalViewport) await page.setViewportSize(originalViewport);
  }
  return "Posición, etapas y cierre verificados en escritorio y móvil";
}
