export default async function checkSharedSidebar(page) {
  const expected = ["Nueva sesión", "Historial", "Análisis rápido (legacy)"];
  const originalViewport = page.viewportSize();
  try {
    for (const width of [1280, 768, 390]) {
      await page.setViewportSize({ width, height: 800 });
      for (const path of ["/", "/historial", "/analisis"]) {
        await page.goto(`http://127.0.0.1:3000${path}`);
        const sidebar = page.getByRole("complementary", { name: "Navegación principal" });
        if (width === 390) await sidebar.locator("summary").click();
        const menu = sidebar.getByRole("navigation", { name: "Secciones" });
        const links = menu.getByRole("link");
        await links.last().waitFor();
        const labels = (await links.allTextContents()).map((text) => text.trim());
        if (labels.join() !== expected.join()) throw new Error(`Menú distinto en ${path}: ${labels.join(", ")}`);

        const sizes = await links.evaluateAll((items) => items.map((link) => link.getBoundingClientRect().width));
        if (Math.max(...sizes) - Math.min(...sizes) > 1) throw new Error(`Anchos distintos en ${path} a ${width}px`);
        await menu.getByRole("link", { name: expected[2] }).locator("svg").waitFor();
      }
    }
  } finally {
    if (originalViewport) await page.setViewportSize(originalViewport);
  }
  return "Menú común verificado en las tres vistas y los tres anchos";
}
