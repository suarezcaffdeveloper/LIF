"""Videos propios: almacenamiento en Cloudflare R2 con subida directa desde el navegador.

El archivo NO pasa por Flask (un video pesa decenas o cientos de MB y la app corre con
1 worker y timeout de 60 s): Flask solo firma una URL de subida (PUT) de corta vida, el
navegador sube directo al bucket y después Flask verifica con `head_object` que el
objeto exista, pese lo permitido y esté dentro del prefijo de la liga.

Variables de entorno (sin ellas la subida queda deshabilitada y solo queda YouTube):
  R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET,
  R2_PUBLIC_URL (dominio público del bucket, p. ej. https://videos.midominio.com),
  VIDEO_MAX_MB (por defecto 200), VIDEO_MAX_SEG (por defecto 180).
"""
import os
import re
import uuid

from flask import url_for
from markupsafe import Markup

from app.ligas import LIGA
from app.utils.videos import video_embed

# Tipo MIME -> extensión permitida para el video.
TIPOS_VIDEO = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}
POSTER_MAX_BYTES = 500 * 1024
URL_EXPIRA_SEG = 600
_CLAVE = re.compile(r"^videos/[a-z0-9_-]+/[0-9a-f]{32}\.(mp4|webm|mov|jpg)$")
GIF_VACIO = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"


def _env(nombre):
    return (os.getenv(nombre) or "").strip()


def habilitado():
    return all(_env(n) for n in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
                                 "R2_BUCKET", "R2_PUBLIC_URL"))


def max_bytes():
    return _entero(_env("VIDEO_MAX_MB"), 200) * 1024 * 1024


def max_segundos():
    return _entero(_env("VIDEO_MAX_SEG"), 180)


def _entero(valor, defecto):
    try:
        n = int(valor)
        return n if n > 0 else defecto
    except (TypeError, ValueError):
        return defecto


def base_publica():
    return _env("R2_PUBLIC_URL").rstrip("/")


def prefijo():
    """Carpeta propia de la liga dentro del bucket (las instancias no se mezclan)."""
    return f"videos/{LIGA.slug}/"


def _cliente():
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3",
        endpoint_url=f"https://{_env('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com",
        aws_access_key_id=_env("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=_env("R2_SECRET_ACCESS_KEY"),
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def clave_valida(clave):
    """La clave tiene la forma exacta que genera `firmar_subida` y es de esta liga."""
    return (isinstance(clave, str) and len(clave) <= 300 and clave.startswith(prefijo())
            and bool(_CLAVE.match(clave)))


def url_publica(clave):
    return f"{base_publica()}/{clave}"


def clave_de_url(url):
    """Clave del objeto si la URL pertenece al bucket público configurado, o None."""
    base = base_publica()
    if not base or not isinstance(url, str) or not url.startswith(base + "/"):
        return None
    clave = url[len(base) + 1:]
    return clave if clave_valida(clave) else None


def firmar_subida(tipo_mime, tamano, poster=False):
    """URL prefirmada de PUT. Devuelve (url, clave, cabeceras) o lanza ValueError."""
    if not habilitado():
        raise ValueError("La subida de videos no está habilitada.")
    if poster:
        if tipo_mime != "image/jpeg":
            raise ValueError("La miniatura debe ser JPEG.")
        extension, tope = "jpg", POSTER_MAX_BYTES
    else:
        extension, tope = TIPOS_VIDEO.get(tipo_mime), max_bytes()
        if not extension:
            raise ValueError("Formato no admitido. Subí un video MP4, WEBM o MOV.")
    if not isinstance(tamano, int) or isinstance(tamano, bool) or tamano <= 0:
        raise ValueError("Tamaño de archivo inválido.")
    if tamano > tope:
        raise ValueError(f"El archivo supera el máximo de {tope // (1024 * 1024) or 1} MB.")
    clave = f"{prefijo()}{uuid.uuid4().hex}.{extension}"
    url = _cliente().generate_presigned_url(
        "put_object",
        Params={"Bucket": _env("R2_BUCKET"), "Key": clave, "ContentType": tipo_mime,
                "ContentLength": tamano},
        ExpiresIn=URL_EXPIRA_SEG,
    )
    return url, clave, {"Content-Type": tipo_mime}


def tamano_objeto(clave):
    """Bytes del objeto en el bucket, o None si no existe."""
    try:
        return int(_cliente().head_object(Bucket=_env("R2_BUCKET"), Key=clave)["ContentLength"])
    except Exception:
        return None


def borrar(clave):
    """Borra un objeto; nunca lanza (un huérfano en el bucket no debe romper la baja)."""
    if not clave or not clave_valida(clave) or not habilitado():
        return False
    try:
        _cliente().delete_object(Bucket=_env("R2_BUCKET"), Key=clave)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- filtros Jinja
def _src_archivo(video):
    """URL del archivo solo si pertenece al bucket configurado (aun con filas viejas)."""
    if getattr(video, "tipo", "youtube") != "archivo":
        return None
    return url_publica(clave_de_url(video.url)) if clave_de_url(video.url) else None


def video_player(video):
    """Reproductor listo para pegar: <video> propio o iframe de YouTube."""
    if getattr(video, "tipo", "youtube") == "archivo":
        src = _src_archivo(video)
        if not src:
            return Markup("")
        poster = clave_de_url(video.poster_url or "")
        atrib_poster = Markup(' poster="{}"').format(url_publica(poster)) if poster else Markup("")
        return Markup('<video src="{}" title="{}" controls preload="metadata" playsinline{}></video>').format(
            src, video.titulo_video or "", atrib_poster)
    return Markup('<iframe src="{}" title="{}" loading="lazy" allowfullscreen></iframe>').format(
        video_embed(video.url), video.titulo_video or "")


def video_href(video):
    """Enlace de la tarjeta del inicio: YouTube directo o la página de videos."""
    from app.utils.videos import video_enlace
    if getattr(video, "tipo", "youtube") == "archivo":
        return url_for("views.todos_videos")
    return video_enlace(video.url)


def video_miniatura(video):
    """Imagen de la tarjeta del inicio (miniatura de YouTube o poster propio)."""
    from app.utils.videos import youtube_id_valido
    if getattr(video, "tipo", "youtube") == "archivo":
        clave = clave_de_url(video.poster_url or "")
        return url_publica(clave) if clave else GIF_VACIO
    vid = youtube_id_valido(video.url)
    return f"https://img.youtube.com/vi/{vid}/hqdefault.jpg" if vid else GIF_VACIO
