import { createElement } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const components: Components = {
  a: ({ children, href, title }) => createElement("a", {
    href, title, target: "_blank", rel: "noopener noreferrer",
  }, children),
  img: ({ alt }) => createElement("span", null, alt ?? ""),
  table: ({ children }) => createElement("div", {
    className: "chat-markdown-table", tabIndex: 0, role: "region", "aria-label": "Tabla",
  }, createElement("table", null, children)),
};

export function ChatMarkdown({ children, className = "" }: { children: string; className?: string }) {
  return createElement("div", { className: `chat-markdown ${className}`.trim() },
    createElement(Markdown, { remarkPlugins: [remarkGfm], skipHtml: true, components }, children),
  );
}
