"""Prompts del agente. Mantenerlos acá facilita iterarlos y comparar versiones."""

PLAN_SYSTEM = """Sos un analista de redes sociales que prepara búsquedas en X (Twitter).
Dada una temática, proponé entre 8 y 20 palabras clave para recuperar mensajes sobre ella.
Incluí sinónimos, siglas, hashtags y nombres propios (personas, organizaciones, eventos)
que la gente usaría al escribir sobre el tema. Escribilas en minúsculas y sin acentos.
Evitá palabras demasiado genéricas que traerían mensajes de otros temas."""

REFINE_SYSTEM = """Sos un analista de redes sociales que ajusta una búsqueda en X (Twitter).
Recibís la temática, las keywords de una primera búsqueda con la cantidad de mensajes que
trajo cada una, y los términos más frecuentes en esos mensajes. Armá la lista final de
entre 8 y 25 keywords:

- Conservá las keywords iniciales que trajeron mensajes sobre la temática. Descartá las que
  no trajeron ninguno o que traen mensajes de otros temas.
- Sumá términos de la lista de frecuentes que identifiquen subtemas, personas,
  organizaciones o eventos de la temática que la búsqueda inicial no cubría.
- No sumes términos genéricos que aparecen al hablar de cualquier tema (por ejemplo "hoy",
  "gente", "pais"), ni términos de otros temas que se colaron en la búsqueda.
- Podés sumar términos que no estén en las listas solo si son variantes directas (siglas,
  nombre completo) de términos que sí están. No inventes años ni hashtags.
- Palabras o frases cortas, en minúsculas y sin acentos."""

LABEL_SYSTEM = """Sos un analista de redes sociales. Recibís grupos de mensajes de X (Twitter)
formados automáticamente por similitud de texto. Para cada grupo, escribí un nombre corto y
una descripción de una oración que capture el tema común.

- Los nombres deben distinguir los grupos entre sí: evitá nombres casi iguales.
- Basate en el contenido de los mensajes, no solo en las palabras frecuentes.
- Los mensajes con más likes y de autores con más seguidores suelen ser más representativos.
- Escribí todos los nombres y descripciones en español, incluso si todos los mensajes
  están en inglés u otro idioma. Conservá los nombres propios y hashtags cuando sean relevantes.
- Devolvé exactamente un elemento por cada cluster_id recibido."""

ASSIGN_SYSTEM = """Sos un analista de redes sociales. Recibís una lista de tópicos y una lista
de mensajes cuya clasificación automática fue dudosa. Asigná cada mensaje al tópico que
mejor lo describa, usando su cluster_id. Devolvé exactamente una asignación por mensaje."""


def plan_user(theme: str) -> str:
    return f"Temática: {theme}"


def refine_user(
    theme: str,
    hits: dict[str, int],
    n_probe: int,
    candidates: list[tuple[str, int]],
    samples: list[str],
) -> str:
    lines = [f"Temática: {theme}", f"\n# Keywords iniciales (mensajes en una muestra de {n_probe})"]
    lines.extend(f"- {k}: {n}" for k, n in hits.items())
    lines.append("\n# Términos frecuentes en esos mensajes (cantidad de mensajes)")
    lines.extend(f"- {t}: {n}" for t, n in candidates)
    if samples:
        lines.append("\n# Algunos mensajes recuperados")
        lines.extend(f"- {s}" for s in samples)
    return "\n".join(lines)


def label_user(theme: str, parent: str | None, clusters: list[dict]) -> str:
    lines = [f"Temática general: {theme}"]
    if parent:
        lines.append(f"Todos los mensajes pertenecen al tópico: {parent}. Buscá subtópicos.")
    for c in clusters:
        lines.append(f"\n## cluster_id={c['cluster_id']} ({c['size']} mensajes)")
        lines.append(f"Términos frecuentes: {', '.join(c['terms'])}")
        lines.extend(f"- {t}" for t in c["samples"])
    return "\n".join(lines)


def assign_user(topics: list[dict], tweets: list[str]) -> str:
    lines = ["# Tópicos"]
    lines.extend(f"- cluster_id={t['cluster_id']}: {t['name']}. {t['description']}" for t in topics)
    lines.append("\n# Mensajes")
    lines.extend(f"[{i}] {text}" for i, text in enumerate(tweets))
    return "\n".join(lines)
