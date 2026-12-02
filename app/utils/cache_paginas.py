"""Caché de páginas públicas (HTML ya renderizado) con invalidación automática.

Cómo funciona
- `@cache_publico` guarda el HTML de una ruta GET durante unos segundos (TTL).
- Solo se usa para visitas anónimas, fuera de modo demo, sin mensajes flash y sin
  cambios de sesión: así dos visitantes distintos nunca ven la página del otro.
- La clave incluye ruta, tema, color y embed (el modo escaparate cambia el HTML).
- Invalidación: cualquier commit que escriba en la base (alta de resultado,
  edición de un club, nueva noticia, activar torneo...) actualiza la fecha de un
  archivo en `instance/`. Cada request compara esa fecha con la de la copia
  guardada, así que también funciona con varios workers de gunicorn en la misma
  máquina. Si el servicio corriera en varias máquinas, el TTL acota lo viejo.
- Se desactiva con la variable de entorno CACHE_PAGINAS_SEGUNDOS=0.
"""
import os
import time
from collections import OrderedDict
from functools import wraps
from threading import Lock

from flask import current_app, make_response, request, session
from flask_login import current_user
from sqlalchemy import event
from sqlalchemy.orm import Session

from ..database.db import is_demo_mode

TTL_POR_DEFECTO = 60
MAX_ENTRADAS = 300
MAX_AGE_NAVEGADOR = 20  # segundos que el navegador reutiliza la página sin consultar

_cache = OrderedDict()
_lock = Lock()
_archivo_version = None


def _ttl():
    try:
        return int(os.environ.get("CACHE_PAGINAS_SEGUNDOS", TTL_POR_DEFECTO))
    except ValueError:
        return TTL_POR_DEFECTO


def _version():
    try:
        return os.stat(_archivo_version).st_mtime_ns
    except (OSError, TypeError):
        return 0


def invalidar():
    """Descarta todas las páginas guardadas (en este y en los demás workers)."""
    if _archivo_version is None:
        return
    try:
        with open(_archivo_version, "w") as f:
            f.write(str(time.time_ns()))  # cambia el mtime aunque el reloj no avance
    except OSError:
        pass
    with _lock:
        _cache.clear()
        _candados.clear()


def _clave():
    from flask import g
    return (
        request.path,
        getattr(g, "tema_slug", None),
        getattr(g, "tema_explicito", None),
        getattr(g, "marca", None),
        getattr(g, "embed", False),
    )


def _es_cacheable():
    return (
        request.method == "GET"
        and not is_demo_mode()
        and not current_user.is_authenticated
        and not session.get("_flashes")
        and not session.modified
    )


_candados = {}


def _cabeceras_http(resp):
    """Deja que el navegador (y un CDN, si lo hubiera) reutilice la página unos segundos
    y la revalide con ETag (respuesta 304 sin cuerpo si no cambió).

    - `public` solo si la página es igual para todos; en modo escaparate el tema sale de la
      sesión, así que queda `private` (solo el navegador de esa visita).
    - `Vary: Cookie` evita que una copia anónima se sirva a quien ya inició sesión.
    """
    visibilidad = "private" if current_app.config.get("ESCAPARATE") else "public"
    resp.headers["Cache-Control"] = (
        f"{visibilidad}, max-age={MAX_AGE_NAVEGADOR}, stale-while-revalidate={MAX_AGE_NAVEGADOR * 3}"
    )
    resp.vary.add("Cookie")
    resp.add_etag()
    return resp.make_conditional(request)


def _servir_guardada(clave):
    """Respuesta guardada y vigente para la clave, o None."""
    version = _version()
    with _lock:
        entrada = _cache.get(clave)
        if not entrada or entrada[0] != version or entrada[1] <= time.monotonic():
            return None
        _cache.move_to_end(clave)
    resp = current_app.response_class(entrada[2], status=200, mimetype=entrada[3])
    resp.headers["X-Cache"] = "HIT"
    return _cabeceras_http(resp)


def cache_publico(vista):
    @wraps(vista)
    def envoltura(*args, **kwargs):
        ttl = _ttl()
        if ttl <= 0 or not _es_cacheable():
            return vista(*args, **kwargs)

        clave = _clave()
        resp = _servir_guardada(clave)
        if resp:
            return resp

        # Una sola request calcula la página; las demás con la misma clave esperan
        # y la reciben guardada (evita que 50 visitas simultáneas la calculen 50 veces).
        with _lock:
            if len(_candados) > 2 * MAX_ENTRADAS:
                _candados.clear()
            candado = _candados.setdefault(clave, Lock())
        with candado:
            resp = _servir_guardada(clave)
            if resp:
                return resp

            version = _version()
            ahora = time.monotonic()
            resp = make_response(vista(*args, **kwargs))
            resp.headers["X-Cache"] = "MISS"
            if resp.status_code == 200 and not resp.direct_passthrough and not session.modified:
                with _lock:
                    _cache[clave] = (version, ahora + ttl, resp.get_data(), resp.mimetype)
                    _cache.move_to_end(clave)
                    while len(_cache) > MAX_ENTRADAS:
                        _cache.popitem(last=False)
                return _cabeceras_http(resp)
            return resp

    return envoltura


def registrar(app):
    """Engancha la invalidación automática a los commits de SQLAlchemy."""
    global _archivo_version
    os.makedirs(app.instance_path, exist_ok=True)
    _archivo_version = os.path.join(app.instance_path, ".cache_version")

    def _marcar(session_):
        if not is_demo_mode():
            session_.info["_cache_sucia"] = True

    @event.listens_for(Session, "after_flush")
    def _tras_flush(session_, _ctx):
        if session_.new or session_.dirty or session_.deleted:
            _marcar(session_)

    @event.listens_for(Session, "do_orm_execute")
    def _tras_dml(estado):
        # Query.update()/delete() y bulk inserts no pasan por after_flush.
        if estado.is_insert or estado.is_update or estado.is_delete:
            _marcar(estado.session)

    @event.listens_for(Session, "after_commit")
    def _tras_commit(session_):
        if session_.info.pop("_cache_sucia", False):
            invalidar()

    @event.listens_for(Session, "after_soft_rollback")
    def _tras_rollback(session_, _previo):
        session_.info.pop("_cache_sucia", None)
