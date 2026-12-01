"""Configuración de gunicorn (se lee sola si se arranca con `gunicorn run:app` desde la raíz).

Pensada para Render free (poca RAM/CPU): 1 worker con varios hilos. Las páginas esperan
sobre todo a la base de datos, así que los hilos rinden más que procesos extra, y la
caché de páginas queda compartida dentro del proceso. En un plan con más memoria:
WEB_CONCURRENCY=2 (o más) y GUNICORN_THREADS a gusto, sin tocar código.
"""
import os

workers = int(os.environ.get("WEB_CONCURRENCY", 1))
threads = int(os.environ.get("GUNICORN_THREADS", 8))
worker_class = "gthread"

# Una request colgada no debe ocupar un hilo para siempre.
timeout = 60
graceful_timeout = 30
keepalive = 5

# Reinicia cada worker cada tanto: libera memoria acumulada (pandas, Pillow, etc.).
max_requests = 1000
max_requests_jitter = 100
