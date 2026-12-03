"use client";

import { useState, type FormEvent } from "react";
import { Check, Pencil } from "lucide-react";
import { ChatMarkdown } from "@/components/chat-markdown";
import { formatNumber, formatUsd } from "@/lib/format";
import type { Classifier, Decision, LiveSearchClause, PilotProposal } from "@/lib/monitoring";
import { editedDateTime, effectiveSearchLabels, localDateTime, monitoringLimits, splitKeywords, validKeywords } from "@/lib/monitoring-input";

function dateLabel(value: string) {
  return new Intl.DateTimeFormat("es-AR", { dateStyle: "medium", timeStyle: "short" })
    .format(new Date(value));
}

interface Props {
  proposal: PilotProposal;
  pending: boolean;
  busy: boolean;
  narrated?: boolean;
  onDecision: (decision: Decision) => void;
}

const classifierLabels: Record<Classifier, string> = {
  local: "Reglas locales",
  structured: "Modelo con salida estructurada",
  decisions: "API Decisions",
};

export function MonitoringProposal({ proposal, pending, busy, narrated, onDecision }: Props) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const { scope } = proposal;
  const live = scope.source === "twitterapi";
  const searchLabels = effectiveSearchLabels(scope);
  const limits = monitoringLimits(proposal);
  const maxTweets = limits.messages;
  const [classifier, setClassifier] = useState<Classifier>(scope.classification ?? "local");
  const models = [...new Set(Object.values(proposal.models))];

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setError("");
    const data = new FormData(event.currentTarget);
    const theme = String(data.get("theme") ?? "").trim();
    const keywords = splitKeywords(String(data.get("keywords") ?? ""));
    const liveClauses: LiveSearchClause[] = String(data.get("live-clauses") ?? "").split("\n")
      .map((line) => line.trim()).filter(Boolean).map((line) => {
        const phrase = line.match(/^"(.+)"$/);
        return phrase ? { mode: "phrase", terms: [phrase[1]] } : { mode: "all", terms: line.split(/\s+/) };
      });
    const broadeningTerms = splitKeywords(String(data.get("broadening-terms") ?? ""));
    const limit = Number(data.get("limit"));
    const requests = proposal.live_search ? Number(data.get("download-limit")) : null;
    const from = String(data.get("since") ?? "");
    const to = String(data.get("until") ?? "");
    if (theme.length < 2 || !validKeywords(keywords)) {
      setError("Escribí un tema y entre 1 y 20 palabras clave de hasta 100 caracteres.");
      return;
    }
    if (!Number.isInteger(limit) || limit < 12 || limit > maxTweets) {
      setError(`El límite debe estar entre 12 y ${maxTweets} mensajes.`);
      return;
    }
    if (proposal.live_search && (requests === null || !Number.isInteger(requests) || requests < 1 || requests > limits.requests)) {
      setError(`Ingresá entre 1 y ${limits.requests} solicitudes de descarga.`);
      return;
    }
    if (live && (liveClauses.length > 20 || liveClauses.some(({ terms }) => terms.length > 5 || !validKeywords(terms)))) {
      setError("Usá hasta 20 alternativas, con un máximo de cinco términos por línea.");
      return;
    }
    if (live && (broadeningTerms.length > 3 || broadeningTerms.some((term) => /\s/.test(term)))) {
      setError("Usá hasta tres palabras, hashtags o menciones para ampliar la búsqueda.");
      return;
    }
    const since = editedDateTime(from, scope.since);
    const until = editedDateTime(to, scope.until);
    const sentimentTarget = classifier === "local"
      ? null : String(data.get("sentiment-target") ?? "").trim() || null;
    if (since && until && Date.parse(since) > Date.parse(until)) {
      setError("La fecha inicial debe ser anterior o igual a la final.");
      return;
    }
    void onDecision({
      action: "edit",
      proposal_id: proposal.id,
      scope: {
        theme, keywords, max_tweets: limit, since, until, source: scope.source ?? "dataset",
        max_download_requests: requests,
        classification: classifier, sentiment_target: sentimentTarget,
        live_clauses: liveClauses.length ? liveClauses : null,
        broadening_terms: broadeningTerms.length ? broadeningTerms : null,
      },
    });
  }

  return (
    <section className="monitor-proposal" aria-label="Propuesta de búsqueda">
      <h3>Plan de búsqueda</h3>
      {editing && pending ? (
        <form className="monitor-scope-form" onSubmit={save}>
          <div className="field-block">
            <label htmlFor="pilot-theme">Tema</label>
            <input id="pilot-theme" name="theme" required minLength={2} maxLength={200} defaultValue={scope.theme} />
          </div>
          {(proposal.classification_options?.length ?? 0) > 1 && (
            <div className="field-block">
              <label htmlFor="pilot-classifier">Clasificación de mensajes</label>
              <select id="pilot-classifier" value={classifier} onChange={(event) => setClassifier(event.target.value as Classifier)}>
                {proposal.classification_options?.map((mode) => <option key={mode} value={mode}>{classifierLabels[mode]}</option>)}
              </select>
              {classifier !== "local" && <p className="monitor-thread-note">El modelo revisa hasta {formatNumber(limits.classified)} mensajes en lotes de {limits.batchSize}.</p>}
            </div>
          )}
          {classifier !== "local" && (
            <div className="field-block">
              <label htmlFor="pilot-sentiment">Aspecto para analizar sentimiento (opcional)</label>
              <input id="pilot-sentiment" name="sentiment-target" maxLength={100}
                defaultValue={scope.sentiment_target ?? ""} placeholder="Ej. propuestas económicas" />
            </div>
          )}
          <div className="field-block">
            <label htmlFor="pilot-keywords">Palabras clave</label>
            <textarea id="pilot-keywords" name="keywords" required rows={3} defaultValue={scope.keywords.join(", ")} />
            {live && <p className="monitor-thread-note">Si hay alternativas, estas palabras se usan para analizar los mensajes. Editá las alternativas para cambiar la consulta en X.</p>}
          </div>
          {live && (
            <>
              <div className="field-block">
                <label htmlFor="pilot-live-clauses">Alternativas de búsqueda en X</label>
                <textarea id="pilot-live-clauses" name="live-clauses" rows={4}
                  defaultValue={scope.live_clauses?.map(({ mode, terms }) => mode === "phrase" ? `"${terms.join(" ")}"` : terms.join(" ")).join("\n") ?? ""} />
                <p className="monitor-thread-note">Una alternativa por línea. Usá comillas para una frase exacta. Si lo dejás vacío, se usan las palabras clave como frases.</p>
              </div>
              <div className="field-block">
                <label htmlFor="pilot-broadening-terms">Términos para una posible ampliación</label>
                <input id="pilot-broadening-terms" name="broadening-terms" defaultValue={scope.broadening_terms?.join(", ") ?? ""} />
              </div>
            </>
          )}
          <div className="field-block">
            <label htmlFor="pilot-limit">Máximo de mensajes</label>
            <input id="pilot-limit" name="limit" type="number" required min={12} max={maxTweets} defaultValue={scope.max_tweets} />
          </div>
          {proposal.live_search && (
            <div className="field-block">
              <label htmlFor="pilot-download-limit">Máximo de solicitudes de descarga</label>
              <input id="pilot-download-limit" name="download-limit" type="number" required min={1}
                max={limits.requests} defaultValue={proposal.live_search.max_requests} />
            </div>
          )}
          <div className="monitor-dates">
            <div className="field-block">
              <label htmlFor="pilot-since">Desde (hora local)</label>
              <input id="pilot-since" name="since" type="datetime-local" defaultValue={localDateTime(scope.since)} />
            </div>
            <div className="field-block">
              <label htmlFor="pilot-until">Hasta (hora local)</label>
              <input id="pilot-until" name="until" type="datetime-local" defaultValue={localDateTime(scope.until)} />
            </div>
          </div>
          {error && <p className="form-error" role="alert">{error}</p>}
          <div className="monitor-actions">
            <button className="primary-button" type="submit" disabled={busy}>Guardar cambios</button>
            <button className="secondary-button" type="button" disabled={busy} onClick={() => setEditing(false)}>Cancelar</button>
          </div>
        </form>
      ) : (
        <>
          {!narrated && proposal.reason && <ChatMarkdown className="monitor-reason">{proposal.reason}</ChatMarkdown>}
          <ul className="monitor-keywords" aria-label={live ? "Alternativas de búsqueda en X" : "Palabras clave"}>
            {searchLabels.map((label, index) => <li key={`${label}-${index}`}>{label}</li>)}
          </ul>
          <dl className="monitor-facts">
            <div><dt>Fuente</dt><dd>{proposal.dataset}</dd></div>
            <div><dt>Máximo</dt><dd>{formatNumber(scope.max_tweets)} mensajes</dd></div>
            <div>
              <dt>Período</dt>
              <dd>{scope.since || scope.until ? [
                scope.since ? `Desde ${dateLabel(scope.since)}` : null,
                scope.until ? `hasta ${dateLabel(scope.until)}` : null,
              ].filter(Boolean).join(" ") : "Sin filtro por fecha"}</dd>
            </div>
            <div><dt>Uso de IA</dt><dd>{proposal.max_llm_calls ? `Hasta ${proposal.max_llm_calls} llamadas` : "Sin IA"}</dd></div>
            {proposal.topic_backend && <div><dt>Agrupación</dt><dd>{proposal.topic_backend === "kmeans" ? "KMeans" : "BERTopic"}</dd></div>}
            <div><dt>Clasificación</dt><dd>{classifierLabels[scope.classification ?? "local"]}</dd></div>
            {scope.sentiment_target && <div><dt>Sentimiento sobre</dt><dd>{scope.sentiment_target}</dd></div>}
            {models.length > 0 && <div><dt>Modelos</dt><dd>{models.join(", ")}</dd></div>}
            {proposal.max_cost_usd !== null && <div><dt>Presupuesto de referencia</dt><dd>{formatUsd(proposal.max_cost_usd)}</dd></div>}
            {proposal.live_search && (
              <div><dt>Descarga</dt><dd>Hasta {proposal.live_search.max_requests} solicitudes
                {proposal.live_search.max_duration_seconds && ` · ${proposal.live_search.max_duration_seconds} s de descarga`}
                {" · "}{formatUsd(proposal.live_search.max_cost_usd)} estimados</dd></div>
            )}
          </dl>
          {proposal.live_search && (
            <>
              {proposal.live_search.sampled_windows && <p className="monitor-thread-note">Se buscará en una muestra de ventanas del período elegido.</p>}
              <details>
                <summary>Ver consultas exactas</summary>
                <ul className="monitor-keywords">
                  {proposal.live_search.queries.map((item) => (
                    <li key={item.query}>
                      <code>{item.query}</code>
                      <span> · {dateLabel(item.since)} a {dateLabel(item.until)}</span>
                    </li>
                  ))}
                </ul>
              </details>
            </>
          )}
          {pending && (
            <div className="monitor-actions">
              <button className="primary-button" type="button" disabled={busy} onClick={() => void onDecision({ action: "approve", proposal_id: proposal.id })}>
                Aprobar y ejecutar <Check aria-hidden="true" />
              </button>
              <button className="secondary-button" type="button" disabled={busy} onClick={() => { setError(""); setEditing(true); }}>
                <Pencil aria-hidden="true" />Editar plan
              </button>
              <button className="secondary-button" type="button" disabled={busy} onClick={() => void onDecision({ action: "reject", proposal_id: proposal.id })}>
                Rechazar
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
