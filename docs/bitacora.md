# Bitácora de pruebas

Registro de las pruebas del agente: qué se probó, con qué configuración, qué salió y qué se
decidió. Las más nuevas, al final. Cada corrida queda en `runs/<id>/` de quien la ejecutó
(esa carpeta no se sube al repositorio). Ahí están `config.json`, `report.md`, `eval.json`
y `trace.jsonl`; con `foco trace <id>` se ve paso a paso.

## Cómo leer los números

Todas las pruebas usan el **dataset de ejemplo** (`data/sample/tweets.csv`), que es
sintético. Tiene 360 mensajes: cuatro tópicos de elecciones con dos subtópicos cada uno, de
40 mensajes por subtópico, y 40 mensajes de fútbol que no deberían aparecer.

| Tópico | Subtópicos | Mensajes |
|---|---|---|
| Debate presidencial | desempeño de los candidatos · propuestas económicas | 80 |
| Economía en campaña | empleo y salarios · inflación | 80 |
| Encuestas | críticas a encuestadoras · resultados | 80 |
| Fraude y transparencia electoral | denuncias de fraude · voto electrónico | 80 |
| Fútbol *(ruido)* | liga local | 40 |

| Métrica | Qué mide |
|---|---|
| **Cobertura** | de los 320 mensajes de elecciones, cuántos recuperó la búsqueda. Mide si las keywords encuentran el tema |
| **Fútbol** | mensajes de fútbol que se colaron (ideal: 0) |
| **ARI / NMI** | cuánto coincide la agrupación del agente con la etiquetada (1 = idéntica, 0 = al azar). `ARI sub` es lo mismo para los subtópicos |
| **acc** | porcentaje de mensajes en el tópico correcto, emparejando cada tópico del agente con uno etiquetado |

**Ojo:** ARI y NMI se calculan **solo sobre los mensajes recuperados**. Una corrida que
recupera pocos mensajes, todos de un mismo tema, puede tener mejor ARI que otra que
recupera casi todo. Por eso, hasta que exista la métrica de cobertura en `foco eval`
(paso 2.3), la cobertura se calcula aparte.

---

## 1. Métodos de tópicos con las mismas keywords · 29/10/2026

**Pregunta:** ¿qué método agrupa mejor, y cuánto aporta el LLM?

**Configuración:** `foco compare`, keywords fijas (`debate, encuesta, fraude, voto,
inflacion, candidato, campaña`), 4 tópicos, profundidad 2, LLM `qwen2.5:7b` local (Ollama).
Corrida `20261029-003148-compare-elecciones`.

| Método | LLM | Mensajes | ARI | NMI | acc | ARI sub | Segundos |
|---|---|---|---|---|---|---|---|
| KMeans | — | 313 | 0,22 | 0,33 | 59 % | 0,26 | 0,3 |
| KMeans | qwen2.5:7b | 313 | **0,31** | **0,43** | **66 %** | **0,36** | 26,7 |
| LDA | — | 313 | 0,16 | 0,19 | 51 % | 0,21 | 1,6 |
| LDA | qwen2.5:7b | 313 | 0,22 | 0,26 | 51 % | 0,25 | 25,0 |
| BERTopic | — | 313 | 0,27 | 0,42 | 53 % | 0,36 | 17,9 |
| BERTopic | qwen2.5:7b | 313 | 0,29 | 0,40 | 54 % | 0,35 | 22,0 |

**Conclusiones:**
- KMeans con LLM fue el mejor en este dataset. LDA, el peor: con mensajes cortos tiene poco
  texto para trabajar.
- El LLM mejora sobre todo a KMeans y LDA, gracias a la reasignación de mensajes dudosos.
  BERTopic casi no cambia.
- El dataset es chico y sintético. BERTopic debería rendir mejor con datos reales y más
  variados.

## 2. Keywords propuestas por el LLM: modelo de 7B contra 14B · 29/10 y 28/11/2026

**Pregunta:** si el LLM arma las keywords solo con la temática, ¿encuentra todo el tema?
¿Un modelo más grande lo hace mejor?

**Configuración:** `foco eval`, temática "elecciones presidenciales", KMeans, profundidad 2,
sin keywords dadas por el usuario.

| Corrida | Modelo | Keywords | Cobertura | Debate | ARI | NMI | ARI sub | Segundos |
|---|---|---|---|---|---|---|---|---|
| `20261029-001450` | qwen2.5:7b | 39 | 129/320 (40 %) | **0/80** | 0,45 | 0,58 | 0,72 | 20,7 |
| `20261128-194841` | qwen2.5:14b | 21 | 118/320 (37 %) | **0/80** | 0,37 | 0,47 | 0,59 | 134,3 |

**Conclusiones:**
- **Los dos modelos perdieron entero el tópico "Debate presidencial".** Ninguna keyword
  propuesta aparecía en esos mensajes.
- Los modelos chicos inventan keywords que nadie escribe: `instituto_nacional_de_estadistica`,
  `votar_2023`, `poder_judicial`, con guiones bajos y años.
- El 14B no fue mejor y tardó 6 veces más, porque no entra entero en los 10 GB de la GPU.
- **Esto motivó el paso 2.1 del [roadmap](roadmap.md):** basar las keywords en los datos.

## 3. Referencia con keywords elegidas a mano · 28/11/2026

**Pregunta:** ¿cuánto se recupera con keywords buenas, elegidas por una persona?

**Configuración:** las mismas keywords fijas de la prueba 1 (6, sin `campaña`), KMeans,
profundidad 2.

| Corrida | LLM | Cobertura | Debate | Fútbol | ARI | NMI |
|---|---|---|---|---|---|---|
| `20261128-203043` | sin LLM | 289/320 (90 %) | 80/80 | 0 | 0,17 | 0,28 |
| `20261128-205133` | qwen2.5:7b | 289/320 (90 %) | 80/80 | 0 | — | — |

**Conclusión:** con keywords razonables se recupera el 90 % sin colar fútbol. Es la
referencia contra la que comparar las keywords automáticas. El ARI sin LLM es bajo: TF-IDF
agrupa por nombre de candidato en lugar de por tema (ver [clustering.md](clustering.md)).

## 4. Paso 2.1: keywords basadas en los datos · 29/11/2026

**Pregunta:** si el LLM ajusta sus keywords viendo qué trajo una búsqueda de sondeo, ¿se
recupera más del tema?

**Configuración:** `foco eval`, temática "elecciones presidenciales", KMeans, **profundidad
1**, `KEYWORD_GROUNDING=false` (sin ajuste) contra `true` (con ajuste). Modelos:
`qwen2.5:7b` local, y `gpt-oss-120b` en Groq (plan gratuito, proveedor `openai` con
`LLM_BASE_URL=https://api.groq.com/openai/v1`). El ajuste se fue corrigiendo durante la
prueba, en tres versiones:

- **v1:** sondeo con las keywords iniciales y lista final del LLM, sin limpieza.
- **v2:** se quitan las keywords sin resultados en el sondeo y los guiones bajos.
- **v3:** el sondeo busca también las palabras sueltas de cada frase.

| Corrida | Modelo | Ajuste | Cobertura | Debate | Economía | Encuestas | Fraude | Fútbol | ARI | Costo |
|---|---|---|---|---|---|---|---|---|---|---|
| `20261129-174413` | qwen2.5:7b | no | 129/320 (40 %) | 0 | 41 | 26 | 62 | 0 | 0,32 | gratis |
| `20261129-175816` | qwen2.5:7b | v1 | 190/320 (59 %) | 0 | 56 | 73 | 61 | 0 | 0,38 | gratis |
| `20261129-175929` | qwen2.5:7b | v2 | 223/320 (70 %) | 14 | 56 | 73 | 80 | 0 | 0,30 | gratis |
| `20261129-180611` | qwen2.5:7b | v3 | 209/320 (65 %) | 0 | 56 | 73 | 80 | 0 | 0,33 | gratis |
| `20261129-180424` | gpt-oss-120b | no | 26/320 (8 %) | 18 | 0 | 0 | 8 | 0 | 0,25 | USD 0,0016 |
| `20261129-180920` | gpt-oss-120b | no | 34/320 (11 %) | 4 | 22 | 0 | 8 | 0 | 0,39 | USD 0,0017 |
| `20261129-180950` | gpt-oss-120b | no | **falló: 0 mensajes** | | | | | | | |
| `20261129-180433` | gpt-oss-120b | v2 | 182/320 (57 %) | 80 | 21 | 41 | 40 | 0 | 0,26 | USD 0,0032 |
| `20261129-180556` | gpt-oss-120b | v3 | 231/320 (72 %) | 80 | 66 | 61 | 24 | 0 | 0,21 | USD 0,0035 |
| `20261129-180700` | gpt-oss-120b | v3 | 267/320 (83 %) | 75 | 74 | 41 | 77 | 0 | 0,48 | USD 0,0040 |
| `20261129-180755` | gpt-oss-120b | v3 | **273/320 (85 %)** | 80 | 72 | 41 | 80 | 0 | 0,34 | USD 0,0042 |

Las columnas por tópico son mensajes recuperados de 80. Las corridas de `qwen2.5:7b`
reutilizan de la caché la primera lista de keywords, así que comparan solo el efecto del
ajuste. Las de `gpt-oss-120b` `180700`, `180755`, `180920` y `180950` corrieron sin caché,
para medir la variación entre corridas.

**Incidentes:**
- **`qwen2.5:7b` se trabó 12 minutos** en la primera prueba del ajuste (corrida
  `20261129-174432`, cortada a mano): generaba un JSON sin cerrarlo. Se agregó un tope de
  2048 tokens de salida con Ollama, y si la respuesta del ajuste es inválida, la corrida
  sigue con la primera lista.
- **`gpt-oss-120b` sin ajuste falló una vez** (`20261129-180950`): propuso keywords de la
  política de España (`pp`, `psoe`, `vox`, `feijoo`) y la búsqueda no trajo ningún mensaje.
  Con el ajuste no puede pasar: esas keywords quedan con 0 resultados en el sondeo y se
  descartan.

**Conclusiones:**
- **El ajuste es lo que más mejora la búsqueda**: con `gpt-oss-120b` la cobertura pasa de
  8–11 % a 72–85 %, y con `qwen2.5:7b` de 40 % a 65–70 %. En ningún caso se coló fútbol.
- **Sin el ajuste, el modelo grande fue peor que el chico** (8–11 % contra 40 %): propone
  frases precisas ("encuestas electorales", "campana electoral") que no aparecen tal cual en
  los mensajes. Con el ajuste, es el mejor.
- **`gpt-oss-120b` encuentra el debate** (75–80 de 80): elige los nombres de los candidatos
  entre los términos frecuentes. `qwen2.5:7b` no los elige (0–14 de 80).
- **`gpt-oss-120b` varía entre corridas**, porque Groq no lo corre con temperatura 0: en una
  corrida dejó afuera "fraude" (24 de 80). Encuestas quedó en 41 de 80 en las dos corridas
  con ajuste sin caché.
- **Costo:** unos USD 0,004 por corrida con `gpt-oss-120b`, y dentro del plan gratuito de
  Groq. No hubo errores por límite de pedidos.
- Todavía no alcanza a la referencia con keywords a mano (90 %, prueba 3), aunque la mejor
  corrida queda cerca (85 %).

**Pendiente:**
- Repetir con profundidad 2 y con Claude, en la comparación por modelo (paso 2.7).
- Medir la cobertura dentro de `foco eval` (paso 2.3), para no calcularla aparte.
- Probar con datos reales (Boca): el dataset de ejemplo es chico y muy regular.

## 5. Proveedor `groq` para la app web · 29/11/2026

**Pregunta:** ¿qué modelo de Groq conviene ofrecer en la web, y entra en los límites de Vercel
(300 s por corrida) con el plan gratuito?

**Configuración:** `LLM_PROVIDER=groq`, que usa el cliente de OpenAI con **modo estricto**.
`foco eval`, temática "elecciones presidenciales", KMeans, con ajuste de keywords (v3), sin
caché.

| Corrida | Modelo | Profundidad | Estado | Cobertura | ARI | Llamadas | Segundos | Costo de lista |
|---|---|---|---|---|---|---|---|---|
| `20261129-181800` | gpt-oss-20b | 1 | **falló** sin modo estricto: Groq rechazó un JSON (error 400) | | | | | |
| `20261129-181837` | gpt-oss-20b | 2 | ok | 75/320 (23 %) | 0,25 | 6 | 51 | USD 0,002 |
| `20261129-181933` | gpt-oss-120b | 2 | ok | **320/320 (100 %)** | 0,43 | 19 | 240 | USD 0,013 |
| `20261129-182708` | gpt-oss-120b | 2 | **falló**: límite de tokens por minuto (429) tras 2 reintentos | | | | | |
| `20261129-182952` | gpt-oss-120b | 1 | ok | 256/320 (80 %) | **0,54** | 4 | 28 | USD 0,003 |
| `20261129-183026` | gpt-oss-120b | 2 | ok, con 17 esperas por el límite | 261/320 (82 %) | 0,43 | 18 | 245 | USD 0,011 |

**Conclusiones:**
- **El modo estricto es necesario con Groq.** Sin él, `gpt-oss-20b` devolvió un JSON que no
  cumplía el esquema y Groq cortó la corrida con un error 400.
- **`gpt-oss-120b` es el modelo a usar:** 80–100 % de cobertura. `gpt-oss-20b` recupera
  poco (23 %).
- **El plan gratuito limita `gpt-oss-120b` a 8.000 tokens por minuto.** Una corrida de
  profundidad 2 usa unos 35.000, así que espera entre llamadas: tarda unos 4 minutos, cerca
  del límite de 300 s de Vercel. Con 2 reintentos (el valor por defecto) llegó a fallar; se
  subieron a 6.
- **Profundidad 1 tarda menos de 30 s** y fue la de mejor ARI.
- Para usar profundidad 2 en la web sin riesgo de corte, hay que pasar al plan pago de Groq
  (*Developer*, con límites más altos; ~USD 0,01 por corrida) o mover las corridas largas al
  worker (fase 4).

## 6. Fallas intermitentes de `gpt-oss-20b` en la web · 29/11/2026

**Qué pasó:** una corrida desde la web con `gpt-oss-20b` (temática "candidatos") falló en la
reasignación con `400 - Failed to validate JSON`, aun con el modo estricto.

**Diagnóstico** (temática "candidatos", profundidad 1, sin caché):
- **1 de cada 4 corridas** fallaba con `json_validate_failed`; el `failed_generation` llegaba
  vacío: el modelo no generó JSON.
- Al reintentar apareció otra falla, **2 de 8 corridas**: `LengthFinishReasonError`. En la
  reasignación, el modelo usó **1.793 de sus 2.048 tokens de salida en razonar** y el JSON
  quedó cortado.

**Cambios:**
- `reasoning_effort=low` (de `LLM_EFFORT`) y tope de salida de 4.096 tokens para Groq.
- Reintento (hasta 3) cuando el proveedor rechaza la respuesta o se agotan los tokens.
- Si aun así falla, la corrida sigue sin el LLM en ese paso y termina como `degraded`, en vez
  de fallar entera.

**Resultado después de los cambios:**

| Modelo | Corridas | Bien | Tiempo | Notas |
|---|---|---|---|---|
| gpt-oss-20b | 6 | **6** | 25–87 s | ninguna necesitó degradar |
| gpt-oss-120b | 6 | 5 | 6–58 s | la sexta falló por el límite por minuto (429): seis corridas seguidas agotaron los 8.000 tokens/min y los reintentos. Uso normal (una corrida a la vez) no lo alcanza |

---

## Verificaciones de la plataforma

No miden la calidad del agente: confirman que la infraestructura funciona.

| Fecha | Qué | Resultado |
|---|---|---|
| 11/2026 | Corrida desde la web en Vercel, guardada en Supabase | Se guardó con su autor y 14 spans; guardar sumó ~0,4 s |
| 11/2026 | Respaldo semanal cifrado (GitHub Actions) | Se descifra con la contraseña y trae las 5 tablas; rechaza una contraseña incorrecta |
| continuo | Tests en la CI (`ci.yml`) | Python 3.10 y 3.12, con SQLite y con un Postgres 16 real |
