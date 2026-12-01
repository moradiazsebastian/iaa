import assert from "node:assert/strict";
import test from "node:test";
import { monitoringRefreshInterval, monitoringStatus } from "../src/lib/monitoring-status.ts";

test("the search shows the active server step from download through review", () => {
  const steps = {
    downloading: "Descargando mensajes de la fuente…",
    classifying: "Clasificando los mensajes recuperados…",
    grouping: "Agrupando los mensajes por tópico…",
    reviewing: "Revisando los resultados y la cobertura…",
  };
  for (const [execution_step, label] of Object.entries(steps)) {
    assert.deepEqual(monitoringStatus({ status: "running", execution_step }, "running", false), { label, busy: true });
  }
});

test("an approval in the chat swaps the reply indicator for the reported action step", () => {
  assert.deepEqual(monitoringStatus({ status: "awaiting_approval" }, "replying", false), {
    label: "Foco Social está respondiendo…", busy: true,
  });
  assert.deepEqual(monitoringStatus({ status: "running", execution_step: "splitting" }, "replying", false), {
    label: "Dividiendo el tópico en subtemas…", busy: true,
  });
  assert.deepEqual(monitoringStatus({ status: "running", execution_step: "reclassifying" }, null, false), {
    label: "Reclasificando los mensajes guardados…", busy: true,
  });
});

test("local start and legacy sessions have a neutral label until the server reports a step", () => {
  assert.deepEqual(monitoringStatus({ status: "awaiting_approval" }, "running", false), {
    label: "Iniciando la ejecución…", busy: true,
  });
  assert.deepEqual(monitoringStatus({ status: "draft" }, "planning", false), {
    label: "Preparando el plan…", busy: true,
  });
  assert.deepEqual(monitoringStatus({ status: "planning", execution_step: "preparing_search" }, null, false), {
    label: "Preparando el plan de búsqueda…", busy: true,
  });
  assert.deepEqual(monitoringStatus({ status: "running", execution_step: null }, null, false), {
    label: "Ejecutando el plan aprobado…", busy: true,
  });
});

test("a finished or failed operation cannot leave a stale step or spinner", () => {
  assert.deepEqual(monitoringStatus({ status: "completed", execution_step: "grouping" }, null, false), {
    label: null, busy: false,
  });
  assert.deepEqual(monitoringStatus({ status: "failed", execution_step: "downloading" }, null, false), {
    label: "Sesión interrumpida", busy: false,
  });
  assert.deepEqual(monitoringStatus(undefined, null, true), {
    label: "Sesión no disponible", busy: false,
  });
});

test("refresh starts before the server acknowledges the operation and stops at completion", () => {
  assert.equal(monitoringRefreshInterval({ status: "draft" }, "planning"), 1500);
  assert.equal(monitoringRefreshInterval({ status: "awaiting_approval" }, "running"), 1500);
  assert.equal(monitoringRefreshInterval({ status: "awaiting_approval" }, "replying"), 1500);
  assert.equal(monitoringRefreshInterval({ status: "running" }, null), 1500);
  assert.equal(monitoringRefreshInterval({ status: "planning" }, null), 1500);
  assert.equal(monitoringRefreshInterval({ status: "awaiting_approval" }, null), 0);
  assert.equal(monitoringRefreshInterval({ status: "completed" }, null), 0);
});
