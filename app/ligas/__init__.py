"""
Configuración de liga de ElTablón.

Cada liga vive en su propia carpeta (`app/ligas/<slug>/`) con dos archivos:
  - `__init__.py`: define `LIGA` (marca, colores, categorías, cuentas iniciales).
  - `formato.py`: reglas del torneo que son propias de esa liga (torneos, fases,
    cruces de playoff). Todo lo específico de una liga va acá, nunca en views.py.

La liga activa se elige con la variable de entorno `LIGA` (por defecto `lif`).
Como se despliega una instancia por liga, se carga una sola vez al importar.
"""
import importlib
import os
from dataclasses import dataclass, field, replace
from urllib.parse import quote

PRODUCTO = "ElTablón"


@dataclass(frozen=True)
class Categoria:
    slug: str            # clave interna en minúsculas, sin tildes (ej. 'septima')
    etiqueta: str        # nombre corto para menús (ej. 'Séptima')
    etiqueta_larga: str  # nombre completo (ej. 'Séptima División')
    bloque: str          # grupo al que pertenece (ej. 'mayores' o 'inferiores')

    @property
    def parametro_url(self):
        """Valor que usan las rutas de fixture/tabla (ej. 'Septima')."""
        return self.slug.capitalize()


@dataclass(frozen=True)
class Seccion:
    slug: str         # clave que cada liga lista en `Liga.secciones`
    etiqueta: str     # texto del menú
    endpoint: str     # vista de views.py
    icono: str        # trazos SVG (viewBox 24x24) para el menú del celular


# Secciones opcionales del menú "Más". Cada liga elige cuáles muestra (`Liga.secciones`).
SECCIONES = {
    s.slug: s for s in (
        Seccion("boletines", "Boletines oficiales", "views.boletines",
                '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 12h7M9 16h7"/>'),
        Seccion("campeones", "Campeones y palmarés", "views.campeones",
                '<path d="M8 4h8v5a4 4 0 01-8 0zM8 6H5a3 3 0 003 4M16 6h3a3 3 0 01-3 4M12 13v4M8 21h8M10 17h4"/>'),
        Seccion("designaciones", "Designaciones arbitrales", "views.designaciones",
                '<path d="M5 3v18M5 4h11l-2 4 2 4H5"/>'),
        Seccion("sanciones", "Sanciones", "views.sanciones",
                '<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/>'),
        # Siempre va última del menú: cada liga la pone al final de `Liga.secciones`.
        Seccion("contacto", "Contacto", "views.contacto",
                '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M3.5 7.5l8.5 6 8.5-6"/>'),
    )
}


@dataclass(frozen=True)
class Contacto:
    """Datos de contacto de la liga. Todo es opcional: lo vacío no se muestra.

    La sección "contacto" solo aparece si la liga la lista en `secciones` y define esto."""
    email: str = ""                  # recibe los mensajes del formulario
    whatsapp: str = ""               # solo dígitos con código de país, ej. '5493410000000'
    telefono: str = ""               # texto para mostrar, ej. '0341 000-0000'
    canal_whatsapp_url: str = ""     # link del canal informativo de WhatsApp
    direccion: str = ""
    maps_url: str = ""               # link de Google Maps ("Cómo llegar")
    horario: str = ""                # ej. 'Lunes a viernes de 18 a 21 hs'
    redes: tuple = ()                # ((nombre, url), ...) ej. (('Instagram', 'https://...'),)
    areas: tuple = ()                # ((área, responsable, dato de contacto), ...)

    @property
    def mapa_embed_url(self):
        """URL del mapa de Google para incrustar (sin clave de API), o '' si no hay dirección."""
        if not self.direccion:
            return ""
        return "https://www.google.com/maps?output=embed&q=" + quote(self.direccion)

    @property
    def maps_enlace(self):
        """Enlace "Cómo llegar": el cargado a mano o, si no hay, una búsqueda con la dirección."""
        if self.maps_url:
            return self.maps_url
        if self.direccion:
            return "https://www.google.com/maps/search/?api=1&query=" + quote(self.direccion)
        return ""

    @property
    def telefono_tel(self):
        """Teléfono para el link `tel:` (solo dígitos y +)."""
        return "".join(c for c in self.telefono if c.isdigit() or c == "+")

    @property
    def whatsapp_digitos(self):
        return "".join(c for c in self.whatsapp if c.isdigit())


@dataclass(frozen=True)
class Liga:
    slug: str
    nombre: str                      # 'Liga Interprovincial de Fútbol'
    nombre_corto: str                # 'LIF'
    hero_lineas: tuple               # título del inicio en varias líneas
    descripcion: str
    logo: str                        # ruta dentro de static/
    url_publica: str
    email_remitente: str
    # Ícono de la app instalada (PWA): opcional, ruta dentro de static/. Sin valor se usa `logo`.
    icono: str = ""
    icono_fondo: str = ""            # fondo del ícono; sin valor se usa `fondo`
    categorias: tuple = field(default_factory=tuple)
    tema: str = "clasico"
    resaltar_letra: int = -1         # índice de la letra de la sigla que va en color de acento (-1: ninguna)
    # Liga de demostración: no envía mails ni sube archivos a servicios externos.
    demo: bool = False
    # Colores de marca opcionales para temas claros (el tema deriva el resto de la
    # paleta). Sin valor, cada tema usa su paleta propia.
    color_marca: str = ""            # ej. '#0B4A34'
    color_marca_2: str = ""          # color de contraste, ej. '#FF5A36'
    # Secciones del menú "Más" que tiene esta liga (claves de SECCIONES), en orden.
    secciones: tuple = field(default_factory=tuple)
    # Datos de la sección "Contacto" (None = la liga no la tiene).
    contacto: "Contacto | None" = None
    # cuentas iniciales / demo
    email_admin_inicial: str = "admin@liga.com"
    email_demo: str = "demo@liga.com"
    email_periodista_demo: str = "periodista.demo@liga.com"
    # paleta (hex); base.html y las capturas para redes la leen de acá
    acento: str = "#00e5ff"
    acento_dim: str = "#00b8d4"
    fondo: str = "#0a0e14"
    panel: str = "#111720"
    panel_2: str = "#161d28"
    texto: str = "#e8edf5"
    texto_dim: str = "#7a8a9e"

    @property
    def slugs_categorias(self):
        return [c.slug for c in self.categorias]

    @property
    def bloques(self):
        """{'mayores': ['primera', 'reserva'], 'inferiores': [...]} en orden."""
        resultado = {}
        for c in self.categorias:
            resultado.setdefault(c.bloque, []).append(c.slug)
        return resultado

    @property
    def bloques_categorias(self):
        """Igual que `bloques`, pero con objetos Categoria (para armar menús)."""
        resultado = {}
        for c in self.categorias:
            resultado.setdefault(c.bloque, []).append(c)
        return resultado

    def categorias_de(self, bloque):
        return [c for c in self.categorias if c.bloque == bloque]

    def categoria(self, slug):
        return next((c for c in self.categorias if c.slug == slug), None)

    def rgb(self, nombre_color):
        """Color de la paleta como tupla (r, g, b), para Pillow."""
        hex_ = getattr(self, nombre_color).lstrip("#")
        return tuple(int(hex_[i:i + 2], 16) for i in (0, 2, 4))


def _cargar():
    slug = os.environ.get("LIGA", "lif").strip().lower()
    try:
        paquete = importlib.import_module(f"app.ligas.{slug}")
        formato = importlib.import_module(f"app.ligas.{slug}.formato")
    except ModuleNotFoundError as e:
        raise RuntimeError(
            f"La liga {slug!r} no existe: falta la carpeta app/ligas/{slug}/ "
            f"con __init__.py (LIGA) y formato.py"
        ) from e

    liga = paquete.LIGA
    # Estos valores cambian según el despliegue, no según la liga.
    url = os.environ.get("LIGA_URL_PUBLICA")
    if url:
        liga = replace(liga, url_publica=url.strip().rstrip("/"))
    return liga, formato


def _cargar_historial():
    """Historial de campeones de la liga activa, o None si no tiene (es opcional)."""
    slug = os.environ.get("LIGA", "lif").strip().lower()
    nombre = f"app.ligas.{slug}.historial"
    try:
        return importlib.import_module(nombre)
    except ModuleNotFoundError as e:
        if e.name == nombre:
            return None
        raise


LIGA, FORMATO = _cargar()
HISTORIAL = _cargar_historial()
# Secciones que se muestran: las de la liga, y "campeones" solo si cargó su historial.
SECCIONES_MENU = tuple(
    SECCIONES[slug] for slug in LIGA.secciones
    if slug in SECCIONES
    and (slug != "campeones" or HISTORIAL is not None)
    and (slug != "contacto" or LIGA.contacto is not None)
)
