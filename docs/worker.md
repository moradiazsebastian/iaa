# Corridas en segundo plano

El worker procesa corridas de **Análisis rápido (legacy)** y búsquedas aprobadas del
**chat de monitoreo** con BERTopic. Para Análisis rápido, la API registra una corrida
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
En el chat, la propuesta indica BERTopic cuando lo ofrece un worker compatible.
Al aprobarla, el chat muestra la espera, la descarga, el análisis y la revisión.
El worker también procesa la reclasificación aprobada de esas rondas.
Si el entorno de Python es de solo lectura, configurá `NUMBA_CACHE_DIR` con una ruta
escribible para la caché de UMAP.

## Despliegue

1. Aplicá la revisión `0007` de Supabase. El workflow manual de migración ofrece
   `upgrade-0007` y `inspect` consulta la revisión y RLS.
2. Construí y publicá la imagen definida en `Dockerfile.worker`. Incluye PyTorch para CPU
   y el modelo de embeddings multilingüe predeterminado.
3. Ejecutá la imagen en un Cloud Run worker pool con una instancia y, para empezar,
   2 vCPU y 4 GB de memoria. Configurá la conexión a Supabase y las credenciales del LLM
   como secretos. Usá el mismo dataset y las mismas rutas de modelos que usa la API.
   Para ejecutar búsquedas del chat en vivo, el worker también necesita
   `TWITTERAPI_IO_API_KEY`. Con esa configuración anuncia la capacidad de monitoreo
   para X. El plan compara los modelos y el presupuesto con el worker antes de ejecutar.
4. Cuando el worker esté activo, habilitá `ANALYSIS_WORKER_ENABLED=true` en la API.
   Comprobá `background_methods` en `/api/options` y ejecutá una corrida de prueba
   sobre el dataset sintético. `ANALYSIS_WORKER_MAX_SECONDS` vale 3600 por defecto.

El worker pool consulta la base y puede operar sin un endpoint HTTP expuesto. Una
instancia procesa una corrida a la vez. [Cloud Run worker pools](https://docs.cloud.google.com/run/docs/deploy-worker-pools)
