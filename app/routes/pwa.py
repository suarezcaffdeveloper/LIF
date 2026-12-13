"""PWA: manifest, service worker pasivo e íconos de la liga.

Todo sale de `LIGA`, así cada instancia se instala con su nombre y su logo. El service
worker no cachea páginas ni datos: solo habilita la instalación y muestra una pantalla
simple si no hay conexión. Estas rutas son públicas y no tocan la base de datos.
"""
import io
import os
import re
from functools import lru_cache

from flask import Blueprint, Response, current_app, jsonify, make_response, render_template_string, send_file

from app.ligas import LIGA

pwa = Blueprint("pwa", __name__)

_TAMANOS = {192, 512}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _color(valor, defecto):
    return valor if valor and _HEX.match(valor) else defecto


def color_tema():
    """Color de la barra del navegador."""
    return _color(LIGA.fondo, "#0a0e14")


def color_icono():
    """Fondo del ícono y de la pantalla de carga de la app instalada."""
    return _color(LIGA.icono_fondo, color_tema())


def _ruta_icono():
    return os.path.join(current_app.root_path, "static", LIGA.icono or LIGA.logo)


def _version():
    """Cambia cuando cambia el archivo del ícono: evita que el celular conserve el viejo."""
    try:
        return str(int(os.path.getmtime(_ruta_icono())))
    except OSError:
        return "0"


def _sin_cache(resp):
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@pwa.route("/manifest.webmanifest")
def manifest():
    fondo = color_tema()
    v = _version()
    datos = {
        "name": LIGA.nombre,
        "short_name": LIGA.nombre_corto,
        "description": LIGA.descripcion,
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": color_icono(),
        "theme_color": fondo,
        "lang": "es-AR",
        "icons": [
            {"src": "/pwa/icono/192.png?v=" + v, "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/pwa/icono/512.png?v=" + v, "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/pwa/icono/maskable-512.png?v=" + v, "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = make_response(jsonify(datos))
    resp.headers["Content-Type"] = "application/manifest+json"
    return _sin_cache(resp)


@pwa.route("/sw.js")
def sw():
    ruta = os.path.join(current_app.root_path, "static", "pwa", "sw.js")
    with open(ruta, encoding="utf-8") as f:
        resp = Response(f.read(), mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    return _sin_cache(resp)


@lru_cache(maxsize=8)
def _generar_icono(lado, maskable, version, cuadrado=False):
    """PNG con el logo centrado. Los íconos "any" (escritorio) llevan esquinas redondeadas
    y transparentes; el maskable y el de Apple quedan cuadrados porque el sistema los recorta."""
    from PIL import Image

    logo = Image.open(_ruta_icono()).convert("RGBA")
    # Se mide la parte sólida del logo (sin la sombra suave) para que ocupe todo el espacio.
    sol = logo.getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
    if sol:
        # El maskable lo recorta Android (círculo/squircle): el logo debe caber en el 80 % central.
        ocupa = 0.80 if maskable else 0.94
        escala = lado * ocupa / max(sol[2] - sol[0], sol[3] - sol[1])
        logo = logo.resize((round(logo.width * escala), round(logo.height * escala)), Image.LANCZOS)
        cx, cy = (sol[0] + sol[2]) / 2 * escala, (sol[1] + sol[3]) / 2 * escala
    else:
        cx, cy = logo.width / 2, logo.height / 2
    capa = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    capa.paste(logo, (round(lado / 2 - cx), round(lado / 2 - cy)), logo)
    lienzo = Image.alpha_composite(Image.new("RGBA", (lado, lado), color_icono()), capa)
    salida = io.BytesIO()
    if maskable or cuadrado:
        lienzo.convert("RGB").save(salida, "PNG", optimize=True)
    else:
        from PIL import ImageDraw

        # Máscara con supersampling para que el borde redondeado quede suave.
        k = 4
        mascara = Image.new("L", (lado * k, lado * k), 0)
        ImageDraw.Draw(mascara).rounded_rectangle((0, 0, lado * k - 1, lado * k - 1), radius=int(lado * k * 0.22), fill=255)
        lienzo.putalpha(mascara.resize((lado, lado), Image.LANCZOS))
        lienzo.save(salida, "PNG", optimize=True)
    return salida.getvalue()


@pwa.route("/pwa/icono/<nombre>.png")
def icono(nombre):
    maskable = nombre.startswith("maskable-")
    cuadrado = nombre.startswith("apple-")
    base = nombre.replace("maskable-", "", 1).replace("apple-", "", 1)
    if not base.isdigit() or int(base) not in _TAMANOS:
        return Response(status=404)
    datos = _generar_icono(int(base), maskable, _version(), cuadrado)
    resp = send_file(io.BytesIO(datos), mimetype="image/png", max_age=3600)
    return resp


_OFFLINE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sin conexión · {{ liga.nombre_corto }}</title>
<style>
html,body{height:100%;margin:0}
body{display:flex;align-items:center;justify-content:center;text-align:center;
background:{{ liga.fondo }};color:{{ liga.texto }};font-family:system-ui,sans-serif;padding:24px}
img{width:96px;height:auto;margin-bottom:16px}
h1{font-size:1.3rem;margin:0 0 8px}
p{color:{{ liga.texto_dim }};margin:0 0 20px}
button{background:{{ liga.acento }};color:#000;border:0;border-radius:8px;padding:12px 22px;font-size:1rem;font-weight:600}
</style></head><body><main>
<img src="/static/{{ liga.logo }}" alt="">
<h1>Sin conexión</h1>
<p>No pudimos cargar {{ liga.nombre_corto }}. Revisá tu internet e intentá de nuevo.</p>
<button onclick="location.reload()">Reintentar</button>
</main></body></html>"""


@pwa.route("/offline")
def offline():
    resp = make_response(render_template_string(_OFFLINE, liga=LIGA))
    return _sin_cache(resp)
