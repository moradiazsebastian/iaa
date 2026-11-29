"use client";

import type { KeywordPlan } from "@/lib/types";
import { formatNumber } from "@/lib/format";

const sourceLabels: Record<KeywordPlan["source"], string> = {
  user: "Escritas por vos",
  theme: "Solo la temática",
  llm: "Propuestas por la IA",
  grounded: "Propuestas por la IA y ajustadas con los datos",
};

interface KeywordPlanViewProps {
  keywords: string[];
  plan?: KeywordPlan | null;
}

/** Con qué se buscó, cuántos mensajes trajo cada keyword y cómo se armó la lista. */
export function KeywordPlanView({ keywords, plan }: KeywordPlanViewProps) {
  if (!plan) {
    // Corridas guardadas antes de que existiera el plan: solo la lista final
    if (!keywords.length) return null;
    return (
      <div className="keyword-row">
        <span>ESCUCHA</span>
        <div>{keywords.map((keyword) => <span className="keyword-pill" key={keyword}>{keyword}</span>)}</div>
      </div>
    );
  }

  const hasHits = Object.keys(plan.hits).length > 0;
  const empty = plan.final.filter((keyword) => plan.hits[keyword] === 0);
  // La primera lista solo aporta si hubo sondeo: si no, es igual a la final
  const showProposed = plan.n_probe !== null;

  return (
    <section className="keyword-plan" aria-label="Palabras clave de la búsqueda">
      <div className="keyword-plan-head">
        <span className="keyword-plan-kicker">ESCUCHA</span>
        <span className="keyword-plan-source">{sourceLabels[plan.source]}</span>
        {empty.length > 0 && (
          <span className="keyword-plan-warning">
            {empty.length === 1 ? "1 sin resultados" : `${empty.length} sin resultados`}
          </span>
        )}
        {plan.added.length > 0 && (
          <span className="keyword-legend">
            <i aria-hidden="true" /> agregadas a partir de los datos
          </span>
        )}
        {hasHits && <span className="keyword-legend">el número: mensajes que la contienen</span>}
      </div>

      <ul className="keyword-pills">
        {plan.final.map((keyword) => {
          const count = plan.hits[keyword];
          const isEmpty = count === 0;
          const isAdded = plan.added.includes(keyword);
          return (
            <li
              key={keyword}
              className={`keyword-pill${isEmpty ? " is-empty" : ""}${isAdded ? " is-added" : ""}`}
              title={
                isEmpty
                  ? "No trajo ningún mensaje"
                  : `${formatNumber(count ?? 0)} mensajes recuperados la contienen${isAdded ? " · agregada a partir de los datos" : ""}`
              }
            >
              {keyword}
              {hasHits && <span className="keyword-count">{formatNumber(count ?? 0)}</span>}
            </li>
          );
        })}
      </ul>

      {(plan.added.length > 0 || plan.discarded.length > 0 || showProposed) && (
        <details className="keyword-plan-details">
          <summary>Cómo se armó la búsqueda</summary>
          {plan.added.length > 0 && (
            <p>
              <strong>Agregadas a partir de los datos:</strong> {plan.added.join(", ")}.{" "}
              Son términos frecuentes en los mensajes que la primera lista no cubría.
            </p>
          )}
          {plan.discarded.length > 0 && (
            <div>
              <strong>Descartadas:</strong>
              <ul className="keyword-pills">
                {plan.discarded.map((keyword) => {
                  const probe = plan.probe_hits[keyword];
                  return (
                    <li key={keyword} className="keyword-pill is-discarded">
                      <s>{keyword}</s>
                      <span className="keyword-reason">
                        {probe === 0 ? "sin resultados" : `la quitó la IA · ${formatNumber(probe ?? 0)}`}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {showProposed && plan.proposed.length > 0 && (
            <p className="keyword-plan-note">
              <strong>Primera lista de la IA</strong>
              {plan.n_probe !== null && ` (mensajes en un sondeo de ${formatNumber(plan.n_probe)})`}:{" "}
              {plan.proposed
                .map((keyword) =>
                  keyword in plan.probe_hits ? `${keyword} (${formatNumber(plan.probe_hits[keyword])})` : keyword,
                )
                .join(", ")}
            </p>
          )}
        </details>
      )}
    </section>
  );
}
