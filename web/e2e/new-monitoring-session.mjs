export default async function checkNewMonitoringSession(page) {
  let created = 0;
  const sessions = new Map();
  await page.route("**/api/options", (route) => route.fulfill({
    json: { llm_available: true, history_available: true },
  }));
  await page.route("**/api/sessions", async (route) => {
    const request = route.request().postDataJSON();
    if (request.source !== "auto" || request.use_llm !== true) {
      throw new Error("La sesión del chat debe usar IA y resolver la fuente en el servidor.");
    }
    const id = String(++created);
    const session = {
      id, use_llm: request.use_llm, status: "draft",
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

  const situation = page.getByRole("textbox", { name: "Escribí un mensaje" });
  const prepare = page.getByRole("button", { name: "Enviar", exact: true });
  const edit = page.getByRole("button", { name: "Editar plan", exact: true });
  await page.goto("http://127.0.0.1:3000/");
  await situation.fill("Quiero monitorear el debate.");
  await situation.press("End");
  await situation.press("Control+Enter");
  if (!(await situation.inputValue()).endsWith("\n") || created !== 0) {
    throw new Error("Ctrl+Enter debe insertar una línea sin enviar.");
  }
  await situation.pressSequentially("Solo las reacciones.");
  await situation.press("Enter");
  await edit.click();
  if (!(await situation.isVisible()) || !(await situation.isEditable())) {
    throw new Error("El campo debe seguir visible y editable al revisar un plan.");
  }
  if (sessions.get("1").messages[0].content !== "Quiero monitorear el debate.\nSolo las reacciones.") {
    throw new Error("Enter debe enviar el mensaje y conservar el salto de línea.");
  }
  await page.getByRole("button", { name: "Guardar cambios" }).waitFor();
  await page.getByRole("link", { name: "Nueva sesión" }).click();
  await page.getByRole("heading", { name: "¿Qué conversación querés entender?" }).waitFor();
  await situation.waitFor();
  await prepare.waitFor({ timeout: 5000 });
  if (!(await situation.isEditable()) || !(await prepare.isDisabled())) {
    throw new Error("La nueva sesión debe tener el campo desbloqueado y Enviar deshabilitado mientras esté vacío.");
  }
  if (await situation.inputValue()) throw new Error("La nueva sesión conservó el mensaje anterior.");
  await situation.fill("Quiero monitorear un segundo tema.");
  if (!(await prepare.isEnabled())) throw new Error("Enviar debe habilitarse al escribir.");
  await prepare.click();
  await page.getByRole("heading", { name: "Tema de prueba 2", exact: true }).waitFor();
  if (created !== 2) throw new Error(`Se crearon ${created} sesiones, se esperaban 2.`);
  return { created, firstProposalStatus: sessions.get("1").status };
}
