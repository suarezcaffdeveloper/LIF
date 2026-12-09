"""URLs de video: solo YouTube, siempre reducidas al ID de 11 caracteres.

Sirve para validar lo que carga el administrador/periodista y, además, para que las
plantillas nunca pongan una URL arbitraria en un `iframe src` o en un `href`
(p. ej. `javascript:`), aun si en la base quedó una fila vieja sin validar.
"""
import re
from urllib.parse import parse_qs, urlparse

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
          "youtube-nocookie.com", "www.youtube-nocookie.com", "youtu.be"}


def youtube_id_valido(url):
    """ID de YouTube de la URL, o None si no es una URL de YouTube reconocible."""
    if not isinstance(url, str) or len(url) > 500:
        return None
    try:
        partes = urlparse(url.strip())
        host = (partes.hostname or "").lower()
    except ValueError:
        return None
    if partes.scheme not in ("http", "https") or host not in _HOSTS:
        return None
    segmentos = [s for s in partes.path.split("/") if s]
    candidato = None
    if host == "youtu.be":
        candidato = segmentos[0] if segmentos else None
    elif segmentos[:1] == ["watch"]:
        candidato = (parse_qs(partes.query).get("v") or [None])[0]
    elif segmentos[:1] in (["embed"], ["shorts"], ["live"], ["v"]) and len(segmentos) > 1:
        candidato = segmentos[1]
    return candidato if candidato and _ID.match(candidato) else None


def url_canonica(url):
    """`https://www.youtube.com/watch?v=ID` o None."""
    vid = youtube_id_valido(url)
    return f"https://www.youtube.com/watch?v={vid}" if vid else None


def video_embed(url):
    """Filtro Jinja para `iframe src`: URL de embed de YouTube o `about:blank`."""
    vid = youtube_id_valido(url)
    return f"https://www.youtube.com/embed/{vid}" if vid else "about:blank"


def video_enlace(url):
    """Filtro Jinja para `href`: URL canónica o `#`."""
    return url_canonica(url) or "#"
