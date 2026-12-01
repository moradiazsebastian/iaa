# Corridas en segundo plano

El worker procesa corridas de **Análisis rápido (legacy)** y agrupa los mensajes de
búsquedas aprobadas del **chat de monitoreo** con BERTopic. Para Análisis rápido, la API registra una corrida
en Supabase con estado `queued` y devuelve su ID. Un worker reclama la corrida de forma
atómica y ejecuta el mismo análisis de la API en un proceso separado. El historial
muestra los pasos a medida que quedan guardados. Quien inició la corrida puede
cancelarla desde su detalle.

El worker verifica la cancelación mientras corre y detiene el proceso. Los pasos ya
guardados quedan disponibles y un resultado tardío no cambia el estado cancelado.
Si desaparece el worker o vence el tiempo máximo, la corrida se marca como fallida.
El usuario puede volver a enviarla desde el formulario.

## Prueba local

Usá la misma base de desarrollo y configuración de análisis en la API y el worker.
`foco db upgrade` aplica la revisión `0007`. Arrancá la API con
`ANALYSIS_WORKER_ENABLED=true` y en otra terminal ejecutá:

```bash
python -m foco_social.worker
```

Una vez activo, **Ejecutar en segundo plano** aparece para los métodos disponibles.
BERTopic se encola automáticamente si lo ofrece el worker. En local, el worker
anuncia BERTopic si el entorno tiene instaladas sus dependencias opcionales.
En el chat, la API descarga y clasifica los mensajes antes de encolar el corpus.
El worker anuncia `monitoring_bertopic_fit`, ajusta BERTopic y guarda las asignaciones.
Cuando la sesión vuelve a abrirse o sigue visible, el chat llama a la API para nombrar
y revisar los tópicos. La reclasificación aprobada reutiliza el corpus guardado.
Si el entorno de Python es de solo lectura, configurá `NUMBA_CACHE_DIR` con una ruta
escribible para la caché de UMAP.

## Despliegue

1. Aplicá la revisión `0007` de Supabase. El workflow manual de migración ofrece
   `upgrade-0007` y `inspect` consulta la revisión y RLS.
2. Inicializá `.agents/skills/bertopic-explorer` con `git submodule update --init` y
   construí la imagen definida en `Dockerfile.worker`. La imagen incluye ambos modelos
   de embeddings y anuncia `monitoring_bertopic_explorer` cuando encuentra la skill.
3. Ejecutá la imagen en un Cloud Run worker pool con una instancia y, para empezar,
   2 vCPU y 4 GB de memoria. Configurá la conexión a Supabase y las credenciales del LLM
   como secretos para Análisis rápido. Usá el mismo dataset y las mismas rutas de modelos que usa la API para ese flujo.
   Para agrupar mensajes del chat, el worker necesita la base y el modelo de embeddings.
   `TWITTERAPI_IO_API_KEY` se configura en la API para las descargas en vivo.
4. Cuando el worker esté activo, habilitá `ANALYSIS_WORKER_ENABLED=true` en la API.
   Comprobá `background_methods` en `/api/options` y ejecutá una corrida de prueba
   sobre el dataset sintético. `ANALYSIS_WORKER_MAX_SECONDS` vale 3600 por defecto.

La descarga y la clasificación del chat están sujetas al tiempo máximo de la API.

El worker pool consulta la base y puede operar sin un endpoint HTTP expuesto. Una
instancia procesa una corrida a la vez. [Cloud Run worker pools](https://docs.cloud.google.com/run/docs/deploy-worker-pools)
