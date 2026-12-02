# Documentación UBU

Autora: Lydia Blanco Ruiz.

La aplicación usa Flask con Gunicorn y Nginx. PostgreSQL almacena usuarios, conversaciones y metadatos documentales. Qdrant almacena los fragmentos indexados y Ollama genera las respuestas a partir de las fuentes recuperadas.

## Arranque local

Desde esta carpeta, configura las variables del despliegue en `.env` y los valores privados en `secret.env`. La configuración local requiere una clave de sesión `FLASK_SESSION_SIGNER` y una contraseña `POSTGRES_PASSWORD`.

```sh
docker compose up --build -d
```

La web se abre en `http://localhost:8080` con los puertos de la configuración local. El arranque aplica las migraciones de Alembic y comprueba la disponibilidad de PostgreSQL, Qdrant y los modelos de Ollama.

## Indexación de la normativa

Cada solicitud de subida admite hasta 512 MiB de forma predeterminada, incluidos los PDF y el formulario. Para ajustar el límite de Nginx y Flask, configura `MAX_CONTENT_LENGTH` en bytes en `.env` y recrea ambos servicios con `docker compose up -d --build web nginx`.

En **Administrar documentos**, sube los PDF, usa **Convertir pendientes a Markdown** para conservar la estructura y ejecuta **Actualizar base vectorial**. Para repetir la conversión de un archivo ya procesado, usa **Regenerar Markdown** en su fila y vuelve a actualizar la base vectorial.

La búsqueda usa **ALIA MrBERT** para consultas y fragmentos en español. El primer uso descarga el modelo si aún no está en caché. Si se configura otro modelo de embeddings, hay que actualizar el índice. Qdrant usa colecciones separadas por modelo.

Docker Compose prepara el volumen persistente de Hugging Face antes de iniciar la web. Si un despliegue existente ha fallado al descargar el modelo por permisos, actualiza el código del servidor y ejecuta `docker compose up -d --build web` desde esta carpeta. Después puedes volver a ejecutar **Actualizar base vectorial**.

## Pruebas

Desde esta carpeta, con las dependencias instaladas, ejecuta las pruebas unitarias y de integración:

```sh
python -m unittest discover -s app/test -t .
```
