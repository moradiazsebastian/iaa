import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import test from "node:test";
import { ChatMarkdown } from "../src/components/chat-markdown.ts";

function render(text) {
  return renderToStaticMarkup(createElement(ChatMarkdown, null, text));
}

test("chat text renders emphasis, paragraphs, nested lists, headings and quotes", () => {
  const html = render("## Resumen\n\n**Resultado** y *detalle*.\n\n1. Primero\n   - Evidencia\n2. Segundo\n\n> Una cita");
  assert.match(html, /<h2>Resumen<\/h2>/);
  assert.match(html, /<strong>Resultado<\/strong> y <em>detalle<\/em>/);
  assert.match(html, /<ol>[\s\S]*<ul>[\s\S]*Evidencia[\s\S]*<\/ul>[\s\S]*<\/ol>/);
  assert.match(html, /<blockquote>[\s\S]*Una cita/);
});

test("GFM tables, task lists, strikethrough and code are rendered", () => {
  const html = render("| Tema | Cantidad |\n| --- | ---: |\n| **Debate** | 12 |\n\n- [x] Listo\n- [ ] Pendiente\n\n~~Anterior~~ y `max_tweets`.\n\n```python\nprint('<texto>')\n```");
  assert.match(html, /role="region" aria-label="Tabla"/);
  assert.match(html, /<table>[\s\S]*<th>Tema<\/th>[\s\S]*<strong>Debate<\/strong>/);
  assert.match(html, /type="checkbox" disabled="" checked=""/);
  assert.match(html, /<del>Anterior<\/del>/);
  assert.match(html, /<code>max_tweets<\/code>/);
  assert.match(html, /<pre><code class="language-python">print\(&#x27;&lt;texto&gt;&#x27;\)/);
});

test("safe links work while raw HTML, executable URLs and remote images stay inert", () => {
  const html = render("[Fuente](https://example.test/evidencia)\n\n[No ejecutar](javascript:alert%281%29)\n\n<img src=x onerror=alert(1)>\n\n<script>alert('raw')</script>\n\n![Texto alternativo](https://example.test/tracking.png)");
  assert.match(html, /href="https:\/\/example.test\/evidencia"[^>]*rel="noopener noreferrer"/);
  assert.doesNotMatch(html, /href="javascript:|<img|<script|onerror=|tracking\.png|alert\('raw'\)/i);
  assert.match(html, /Texto alternativo/);
});

test("literal characters and multiline paragraphs remain readable", () => {
  const html = render("Primera línea\nSegunda línea\n\nUn valor: 2 < 3 & 4 > 1.\n\n\\*sin énfasis\\*");
  assert.match(html, /Primera línea\nSegunda línea/);
  assert.match(html, /2 &lt; 3 &amp; 4 &gt; 1/);
  assert.match(html, /\*sin énfasis\*/);
});
