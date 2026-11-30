export default async function checkMonitoringFollowup(page, approval = "text") {
  const scope = { theme: "Programa del domingo", keywords: ["programa"], max_tweets: 80 };
  const plan = (id) => ({ id, scope, dataset: "X", reason: "", models: {}, max_cost_usd: null, max_llm_calls: 0 });
  const state = {
    id: "multi-turn", use_llm: true, status: "awaiting_approval", proposal: plan("initial"),
    messages: [{ content: "Quiero revisar el programa del domingo." }],
    decisions: [], turns: [], superseded_plans: [], result: null,
  };
  const sent = [];
  await page.route("**/api/sessions/multi-turn**", async (route) => {
    if (route.request().method() === "POST") {
      const request = route.request().postDataJSON();
      sent.push(request);
      if (request.proposal_id !== state.proposal.id) throw new Error("Se usó un identificador de plan desactualizado.");
      const editing = request.proposal_id === "initial";
      if (request.content) {
        state.turns.push({ request, reply: editing ? "La búsqueda empezará a las 22." : "", before_decision: true });
      } else if (request.action !== "approve") {
        throw new Error("El widget debe enviar una aprobación.");
      }
      state.decisions.push({
        decision: { proposal_id: request.proposal_id, action: editing ? "edit" : "approve" },
        resolved_at: "2026-11-30T13:00:00Z",
      });
      if (editing) {
        state.superseded_plans.push(state.proposal);
        state.proposal = plan("revised");
      } else {
        state.status = "completed";
        state.result = { topics: [], assignments: [], stats: { n_tweets: 4, status: "succeeded" }, trace: {} };
      }
    }
    await route.fulfill({ json: state });
  });
  await page.goto("http://127.0.0.1:3000/monitoreo/multi-turn");
  const input = page.getByRole("textbox", { name: "Escribí un mensaje" });
  await input.fill("Buscá desde las 22.");
  await input.press("Enter");
  await page.getByText("La búsqueda empezará a las 22.").waitFor();
  await page.getByText("Plan reemplazado", { exact: false }).click();
  if (await page.getByRole("button", { name: "Aprobar y ejecutar" }).count() !== 1) {
    throw new Error("Solo debe poder aprobarse el plan vigente.");
  }
  if (approval === "widget") {
    await page.getByRole("button", { name: "Aprobar y ejecutar" }).click();
  } else {
    await input.fill("Aprobá este plan.");
    await input.press("Enter");
  }
  await page.getByRole("heading", { name: "Resultados de la búsqueda" }).waitFor();
  await page.reload();
  await page.getByText("Aprobaste el plan", { exact: true }).waitFor();
  await page.getByText("Buscá desde las 22.", { exact: true }).waitFor();
  await page.getByRole("heading", { name: "Resultados de la búsqueda" }).waitFor();
  if (sent.length !== 2) throw new Error("Se esperaban dos turnos.");
  return { requests: sent.length, approved: state.proposal.id, approval };
}
