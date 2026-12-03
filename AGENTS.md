# Instrucciones para agentes del repositorio

## Directiva inicial · mantener la documentación al día

Antes de cerrar cualquier cambio, revisá y mantené actualizados `README.md`, este `AGENTS.md` y `docs/roadmap.md`. Reflejá el comportamiento entregado, las convenciones que cambiaron y los pendientes resueltos o nuevos. Actualizá también las guías específicas afectadas, como `docs/web.md` para la API y el chat. Si un cambio no altera lo que un archivo documenta, alcanza con verificar que sigue vigente.

## Mapa del proyecto

- `src/foco_social/` contiene la CLI, FastAPI, el análisis en LangGraph y las integraciones. `monitoring.py` orquesta las sesiones del chat. Las herramientas de análisis y las fuentes se reutilizan desde la CLI cuando corresponde.
- `web/` es Next.js con TypeScript, pnpm y assistant-ui. Leé también [web/AGENTS.md](web/AGENTS.md) y conservá las instrucciones que genera Next.js.
- `tests/` cubre Python. `web/tests/` cubre lógica de frontend y `web/e2e/` contiene recorridos de navegador. Usá datos sintéticos y servicios simulados para las pruebas habituales.
- `docs/` contiene el [índice técnico](docs/README.md), la [guía web](docs/web.md), la [operación de la base](docs/database.md) y el [roadmap](docs/roadmap.md).
- `.agents/skills/bertopic-explorer` fija la contribución de Facundo Calabró. El adaptador del worker invoca el script original sobre una muestra aprobada en el chat. Para exploración local independiente, ver [BERTopic Explorer](README.md#bertopic-explorer).

## Convenciones de trabajo

- Python 3.10+ con Ruff y pytest. Frontend con Node.js 22 y la versión de pnpm declarada en `web/package.json`.
- Los cambios de comportamiento requieren pruebas. Si falla una prueba existente, investigá primero el código. Pedí confirmación si detectás que hace falta cambiar o retirar la prueba.
- Verificá Python con `ruff check src tests api`, `ruff format --check src tests api` y `pytest -q`. Desde `web/`, usá `pnpm lint`, `pnpm test` y `pnpm build` para cambios del frontend.
- Ejecutá comandos POSIX en Git Bash y sintaxis PowerShell en PowerShell. Si invocás PowerShell desde Bash, hacelo explícitamente con `powershell.exe`.
- Trabajá en una rama y abrí un PR a `main` según [CONTRIBUTING.md](CONTRIBUTING.md). Confirmá antes de instalar o desinstalar paquetes, borrar archivos, hacer push o ejecutar un reset o checkout destructivo. Identificá si algo está solo en la rama local, integrado en `main` o desplegado.
- No leas ni versiones archivos `.env` sin pedido explícito. No incluyas claves ni datos reales en código, pruebas, documentación o logs. Usá `.env.example` para ejemplos. La raíz de `.gitignore` usa una lista blanca.
- Las migraciones se aplican por separado del despliegue. Revisá la guía de base de datos y verificá esquema, CI y Vercel al integrar un cambio que afecte producción.

## Estado funcional

- Los topes editables del chat son 2000 mensajes en X, 5000 en dataset y 100 solicitudes; las propuestas iniciales de respaldo se conservan. La clasificación revisa hasta 2000 candidatos en lotes de 20 y el grafo admite 2000 pasos. El editor usa los límites publicados por la API.
- Los textos del asistente usan Markdown y GFM, sin ejecutar HTML embebido. Las subdivisiones prefieren BERTopic local cuando el método raíz es KMeans y no se configura `SUBTOPIC_MODEL`; el respaldo a KMeans queda trazado. Se conservan las acciones, versiones y ejecución en worker existentes.

- El chat es la entrada principal. El mismo orquestador propone búsquedas, analiza y revisa resultados. Cada descarga, división o reclasificación adicional requiere aprobación de la propuesta vigente.
- El chat usa TwitterAPI.io cuando hay una clave configurada y recurre al dataset local si falta. La división y la reclasificación pueden reutilizar el corpus guardado. El resultado expone versiones, ejecución, cobertura y costos acumulados por sesión.
- Los ajustes de monitoreo de este checkout sincronizan etiquetas del plan, muestran la etapa en curso como último mensaje arriba de la caja de texto, mantienen cada sugerencia en su ronda y distinguen una falla del proveedor de una búsqueda vacía. Consultá Git y Vercel para determinar si esos ajustes están publicados.
- El resumen se abre desde el encabezado del chat. La reclasificación se ofrece en el resultado vigente. Una búsqueda sugerida se puede preparar con texto y conserva su propia aprobación antes de descargar.
- La primera propuesta puede usar una exploración de una página en X para obtener contexto de un evento reciente identificable. Se registra por separado y cuenta contra el presupuesto de la sesión.
- La explicación del primer plan se construye a partir de la propuesta validada y se guarda antes del widget. Los nombres de tópicos nuevos se generan en español, también para corpus en otros idiomas.
- El chat guarda los turnos previos al plan por UUID y el objetivo acordado en `monitoring_brief`. Los clientes sin UUID conservan el inicio directo del plan.
- `monitoring_evidence.py` consulta cifras y ejemplos dentro de la sesión autorizada. Las rondas se numeran por orden de ejecución y los ejemplos se limitan a cinco por consulta.
- El chat prefiere BERTopic para búsquedas nuevas. Guarda el método en la propuesta aprobada y usa KMeans si BERTopic no está disponible al armarla. La API descarga y clasifica antes de guardar el corpus, el worker agrupa y la API retoma el nombrado y la revisión desde el chat.
- Análisis rápido (legacy) y la CLI siguen disponibles. Vercel sirve la web y la API, y Supabase guarda sesiones, corridas y trazas. La revisión del esquema verificada en producción es `0007`, con RLS en `analysis_workers`.
- El worker usa la revisión `0007` para publicar sus métodos. La cola de Análisis rápido se activa con `ANALYSIS_WORKER_ENABLED`. Ver [operación del worker](docs/worker.md).

## Pendientes

- Mejorar la validación del análisis con datos etiquetados y comparar precisión, latencia y costo por proveedor y etapa.
- Revisar la caída durante la ejecución de Decisions a modelo estructurado antes de usar reglas locales, cuando alcance el presupuesto.
- Habilitar la cola en Vercel y validar BERTopic desde la web. El worker de Cloud Run ya publica sus métodos en Supabase.
- Medir cuánto aporta la exploración inicial y verificar el streaming del chat a través de Vercel. Ver pasos 5.6 y 5.7 del roadmap.
- Ampliar las acciones de tópicos con renombrado, unión y valoración, manteniendo versiones y aprobaciones.
- Definir cuotas por usuario y retención de datos y trazas. Ver el [roadmap](docs/roadmap.md) para el detalle.
