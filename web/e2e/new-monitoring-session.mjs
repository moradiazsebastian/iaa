export default async function checkNewMonitoringSession(page) {
  let created = 0;
  const sessions = new Map();
  await page.route("**/api/options", (route) => route.fulfill({
    json: { llm_available: true, history_available: true },
  }));
  await page.route("**/api/sessions", async (route) => {
    const id = String(++created);
    const session = {
      id, use_llm: route.request().postDataJSON().use_llm, status: "draft",
      messages: [], proposal: null, error: null, result: null,
    };
    sessions.set(id, session);
    await route.fulfill({ status: 201, json: session });
  });
  await page.route("**/api/sessions/**", async (route) => {
    const [, id, resource] = new URL(route.request().url()).pathname.match(
      /^\/api\/sessions\/([^/]+)(?:\/([^/]+))?$/,
    );
    const session = sessions.get(id);
    if (resource === "messages") {
      session.messages.push(route.request().postDataJSON());
      session.status = "awaiting_approval";
      session.proposal = {
        id: `plan-${id}`, reason: "", dataset: "tweets.csv", models: {},
        scope: { theme: `Tema de prueba ${id}`, keywords: ["debate"], max_tweets: 12 },
        max_cost_usd: null, max_llm_calls: 0,
      };
    }
    await route.fulfill({ json: session });
  });

  const situation = page.getByRole("textbox", { name: /Qué situación/ });
  const prepare = page.getByRole("button", { name: "Preparar plan", exact: true });
  const edit = page.getByRole("button", { name: "Editar plan", exact: true });
  await page.goto("http://127.0.0.1:3000/");
  await situation.fill("Quiero monitorear el debate presidencial.");
  await prepare.click();
  await edit.click();
  await page.getByRole("button", { name: "Guardar cambios" }).waitFor();
  await page.getByRole("link", { name: "Nueva sesión" }).click();
  await situation.waitFor();
  await prepare.waitFor({ timeout: 5000 });
  if (!(await prepare.isEnabled()) || !(await page.getByRole("checkbox", { name: "Preparar el plan con IA" }).isEnabled())) {
    throw new Error("Los controles de la nueva sesión quedaron bloqueados.");
  }
  if (await situation.inputValue()) throw new Error("La nueva sesión conservó el mensaje anterior.");
  await situation.fill("Quiero monitorear un segundo tema.");
  await prepare.click();
  await page.getByText("Tema de prueba 2", { exact: true }).waitFor();
  if (created !== 2) throw new Error(`Se crearon ${created} sesiones, se esperaban 2.`);
  return { created, firstProposalStatus: sessions.get("1").status };
}
