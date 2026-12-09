"""Sanitizado de HTML escrito por usuarios (noticias) con una lista blanca estricta.

Se aplica dos veces: al guardar (lo que entra a la base ya está limpio) y al mostrar
(filtro Jinja `sanear`), para cubrir también lo que se guardó antes de existir esta defensa.
"""
import nh3
from markupsafe import Markup

ETIQUETAS = {
    "p", "br", "hr", "strong", "b", "em", "i", "u", "s", "small", "sub", "sup",
    "h2", "h3", "h4", "blockquote", "ul", "ol", "li", "a", "img", "figure", "figcaption",
    "span", "div", "table", "thead", "tbody", "tr", "th", "td",
}
ATRIBUTOS = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title", "width", "height"},
    "th": {"colspan", "rowspan"},
    "td": {"colspan", "rowspan"},
}
ESQUEMAS = {"http", "https", "mailto"}


def sanear_html(texto):
    """HTML limpio (str). Quita scripts, estilos, manejadores on*, iframes, formularios y
    URLs `javascript:`/`data:`; los enlaces salen con rel="noopener noreferrer nofollow"."""
    if not texto:
        return ""
    return nh3.clean(
        str(texto),
        tags=ETIQUETAS,
        attributes=ATRIBUTOS,
        url_schemes=ESQUEMAS,
        link_rel="noopener noreferrer nofollow",
        strip_comments=True,
    )


def sanear(texto):
    """Filtro Jinja: devuelve Markup ya sanitizado (reemplaza a `| safe`)."""
    return Markup(sanear_html(texto))
