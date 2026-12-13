"""Dibuja el logo de la LIF con código (sin depender de un PNG chico) y lo guarda como ícono.

Uso:  python tools/generar_icono_lif.py [--plano] [--salida RUTA]

Las proporciones salen de medir el logo original (disco, anillo blanco y los rectángulos de
la "4F"). Capas, de abajo hacia arriba: sombra de apoyo, borde del disco, anillo blanco,
disco con degradado + brillo + sombra interior, sombra de las letras y letras con degradado.
Con --plano se dibuja sin sombras ni brillos.

Genera un PNG de 1024x1024 con fondo transparente. El disco ocupa ~88 % del lienzo y el resto
queda para la sombra; app/routes/pwa.py lo escala al tamaño de cada ícono.
"""
import argparse
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

N = 1024            # tamaño final
W = N * 3           # se dibuja a 3x y se reduce (bordes suaves)
OCUPA = 0.88        # diámetro del disco respecto del lienzo
R_BORDE, R_ANILLO_EXT, R_ANILLO_INT = 110.5, 104.5, 101.5   # en unidades del logo original
CENTRO = (127, 126)
K = (OCUPA * W / 2) / R_BORDE
CX = W / 2
CY = W / 2 - 0.012 * W      # el disco sube un poco: abajo queda lugar para la sombra

# Rectángulos de la "4F" [x0, y0, x1, y1), medidos sobre el original de 250 px.
LETRAS = [
    (55, 73, 70, 147),     # "4": palo izquierdo
    (104, 88, 119, 162),   # "4": palo derecho
    (55, 134, 183, 147),   # "4" + barra del medio de la "F"
    (137, 102, 152, 176),  # "F": palo
    (137, 102, 197, 115),  # "F": barra superior
]


def P(x, y):
    return CX + (x - CENTRO[0]) * K, CY + (y - CENTRO[1]) * K


def U(v):
    return v * K


def disco(r, cx=CENTRO[0], cy=CENTRO[1]):
    m = Image.new("L", (W, W), 0)
    x, y = P(cx, cy)
    ImageDraw.Draw(m).ellipse((x - U(r), y - U(r), x + U(r), y + U(r)), fill=255)
    return m


def vertical(arriba, abajo):
    g = Image.linear_gradient("L").resize((W, W), Image.BILINEAR)
    return Image.composite(Image.new("RGB", (W, W), abajo), Image.new("RGB", (W, W), arriba), g)


def capa(relleno, mascara, opacidad=1.0):
    if isinstance(relleno, tuple):
        relleno = Image.new("RGB", (W, W), relleno)
    a = mascara.point(lambda v: int(v * opacidad))
    c = relleno.convert("RGBA")
    c.putalpha(a)
    return c


def radial(cx, cy, r):
    """Máscara 'L': 0 en el centro, 255 a distancia r (cx, cy, r en unidades del original)."""
    d = max(2, int(U(r) * 2))
    g = Image.radial_gradient("L").resize((d, d), Image.BILINEAR)
    # fuera del círculo el degradado no llega a 255 (esquinas): se fuerza para que no quede un cuadrado
    fuera = Image.new("L", (d, d), 255)
    ImageDraw.Draw(fuera).ellipse((0, 0, d - 1, d - 1), fill=0)
    g = ImageChops.lighter(g, fuera)
    lienzo = Image.new("L", (W, W), 255)
    x, y = P(cx, cy)
    lienzo.paste(g, (int(x - d / 2), int(y - d / 2)))
    return lienzo


def letras_mascara():
    m = Image.new("L", (W, W), 0)
    d = ImageDraw.Draw(m)
    for x0, y0, x1, y1 in LETRAS:
        a, b = P(x0, y0), P(x1, y1)
        d.rounded_rectangle((a[0], a[1], b[0] - 1, b[1] - 1), radius=U(0.7), fill=255)
    return m


def dibujar(plano=False):
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    borde, anillo, interior = disco(R_BORDE), disco(R_ANILLO_EXT), disco(R_ANILLO_INT)

    if not plano:
        # sombra de apoyo: una difusa y larga, otra corta y más oscura pegada al disco
        for desplazo, desenfoque, op in ((0.020, 0.022, 0.40), (0.007, 0.007, 0.35)):
            m = ImageChops.offset(borde, 0, int(desplazo * W)).filter(ImageFilter.GaussianBlur(desenfoque * W))
            img = Image.alpha_composite(img, capa((8, 46, 78), m, op))

    # borde del disco
    img = Image.alpha_composite(img, capa(vertical((60, 163, 210), (22, 112, 165)) if not plano else (36, 142, 193), borde))
    if not plano:
        # reflejo fino en el canto superior
        filo = ImageChops.subtract(borde, disco(R_BORDE - 1.3))
        fade = Image.linear_gradient("L").resize((W, W), Image.BILINEAR).point(lambda v: 255 - v)
        img = Image.alpha_composite(img, capa((255, 255, 255), ImageChops.multiply(filo, fade), 0.75))

    # anillo blanco
    anillo_m = ImageChops.subtract(anillo, interior)
    img = Image.alpha_composite(
        img, capa(vertical((255, 255, 255), (214, 232, 243)) if not plano else (248, 251, 248), anillo_m))

    # disco interior
    img = Image.alpha_composite(
        img, capa(vertical((44, 154, 204), (21, 126, 183)) if not plano else (25, 136, 190), interior))
    if not plano:
        # brillo arriba a la derecha, como el original
        brillo = radial(190, 58, 78).point(lambda v: int(255 * 0.62 * ((255 - v) / 255) ** 1.9))
        img = Image.alpha_composite(img, capa((255, 255, 255), ImageChops.multiply(brillo, interior)))
        # sombra interior: da forma de cúpula
        borde_oscuro = radial(CENTRO[0], CENTRO[1], R_ANILLO_INT).point(lambda v: max(0, int((v - 150) * 1.4)))
        img = Image.alpha_composite(img, capa((5, 58, 105), ImageChops.multiply(borde_oscuro, interior), 0.38))

    # letras
    forma = letras_mascara()
    if not plano:
        sombra = ImageChops.offset(forma, int(U(1.2)), int(U(3.2))).filter(ImageFilter.GaussianBlur(U(2.4)))
        img = Image.alpha_composite(img, capa((4, 50, 92), ImageChops.multiply(sombra, interior), 0.55))
    img = Image.alpha_composite(
        img, capa(vertical((255, 255, 255), (208, 229, 243)) if not plano else (248, 251, 248), forma))

    return img.resize((N, N), Image.LANCZOS)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--plano", action="store_true", help="sin sombras ni brillos")
    ap.add_argument("--salida", default=os.path.join(os.path.dirname(__file__), "..", "app", "static", "escudos", "lif_icono.png"))
    a = ap.parse_args()
    dibujar(a.plano).save(a.salida, optimize=True)
    print("guardado:", os.path.abspath(a.salida))
