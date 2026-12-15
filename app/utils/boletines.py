"""Boletines oficiales: validación del PDF, URLs de Cloudinary y lectura de la tabla de sanciones."""
import datetime
import os
import re

BLOQUES = {"mayores": "Mayores", "inferiores": "Inferiores", "ambos": "Mayores e inferiores"}
TITULO_MAX = 300
PDF_MAX_BYTES = 10 * 1024 * 1024  # tope de Cloudinary en el plan gratuito
FILAS_MAX = 300

# (campo del formulario, atributo del modelo, largo máximo, obligatorio)
COLUMNAS = (
    ("jugador", "jugador", 150, True),
    ("club", "club", 150, False),
    ("categoria", "categoria", 100, False),
    ("partido", "partido", 200, False),
    ("sancion", "sancion", 150, True),
    ("articulo", "articulo", 100, False),
)

MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def validar_pdf(archivo, obligatorio=True, falta="Elegí el PDF del boletín."):
    """Mensaje de error si el archivo no es un PDF válido, o None.

    Comprueba extensión, firma real (%PDF-) y tamaño máximo. `falta` es el mensaje
    cuando no se eligió archivo (cada sección pone el suyo).
    """
    if not archivo or not archivo.filename:
        return falta if obligatorio else None
    if not archivo.filename.lower().endswith(".pdf"):
        return "El archivo debe ser un PDF."
    cabecera = archivo.stream.read(5)
    archivo.stream.seek(0, os.SEEK_END)
    tamano = archivo.stream.tell()
    archivo.stream.seek(0)
    if cabecera != b"%PDF-":
        return "El archivo no es un PDF válido."
    if tamano > PDF_MAX_BYTES:
        return f"El PDF supera el máximo de {PDF_MAX_BYTES // (1024 * 1024)} MB."
    return None


def leer_fecha(texto):
    """Fecha ISO (yyyy-mm-dd) del formulario, o None si no es válida."""
    try:
        fecha = datetime.date.fromisoformat((texto or "").strip())
    except ValueError:
        return None
    return fecha if fecha.year >= 2000 else None


def leer_sanciones(form):
    """Filas de la tabla de sanciones del formulario: (filas, error).

    Las filas completamente vacías se ignoran. Jugador y sanción son obligatorios.
    """
    columnas = {campo: form.getlist(f"s_{campo}") for campo, _, _, _ in COLUMNAS}
    cantidad = max((len(v) for v in columnas.values()), default=0)
    filas = []
    for i in range(cantidad):
        fila = {}
        for campo, atributo, largo, _ in COLUMNAS:
            valores = columnas[campo]
            texto = " ".join((valores[i] if i < len(valores) else "").split())
            if len(texto) > largo:
                return None, f"Fila {i + 1}: «{campo}» admite hasta {largo} caracteres."
            fila[atributo] = texto or None
        if not any(fila.values()):
            continue
        for campo, atributo, _, obligatorio in COLUMNAS:
            if obligatorio and not fila[atributo]:
                return None, f"Fila {i + 1}: falta completar «{campo}»."
        filas.append(fila)
    if len(filas) > FILAS_MAX:
        return None, f"La tabla admite hasta {FILAS_MAX} filas."
    return filas, None


def url_descarga(url):
    """URL de Cloudinary que fuerza la descarga (fl_attachment). Otras URLs, sin cambios."""
    if not url or "res.cloudinary.com" not in url or "/image/upload/" not in url:
        return url
    antes, despues = url.split("/image/upload/", 1)
    if despues.startswith("fl_attachment"):
        return url
    return f"{antes}/image/upload/fl_attachment/{despues}"


_PUBLIC_ID = re.compile(r"/image/upload/(?:[^/]+/)*?(?:v\d+/)?(?P<id>[^?#]+?)(?:\.pdf)?(?:[?#].*)?$")


def public_id_de_url(url):
    """public_id de Cloudinary de un PDF subido por esta app, o None."""
    if not url or "res.cloudinary.com" not in url:
        return None
    m = _PUBLIC_ID.search(url)
    return m.group("id") if m else None


def agrupar_por_mes(boletines):
    """[(«Diciembre 2026», [boletines…])…] respetando el orden recibido (fecha descendente)."""
    grupos = []
    for b in boletines:
        etiqueta = f"{MESES[b.fecha.month - 1].capitalize()} {b.fecha.year}"
        if not grupos or grupos[-1][0] != etiqueta:
            grupos.append((etiqueta, []))
        grupos[-1][1].append(b)
    return grupos


# ───────────── Importación de sancionados desde una planilla ─────────────
# Encabezados reconocidos por campo (ya normalizados: minúsculas, sin tildes ni signos).
# El DNI y cualquier otra columna que no figure acá se descartan: nunca se leen ni se guardan.
ALIAS_COLUMNAS = {
    "jugador": ("jugador", "jugadores", "apellido y nombre", "apellido y nombres", "apellido nombre",
                "nombre y apellido", "sancionado"),
    "club": ("club", "equipo", "institucion"),
    "categoria": ("categoria", "division", "cat", "div"),
    "partido": ("partido", "encuentro", "cruce"),
    "sancion": ("sancion", "pena", "suspension", "castigo"),
    "articulo": ("articulo", "articulos", "norma", "normas", "art", "arts", "reglamento"),
}
IMPORT_FILAS_MAX = FILAS_MAX


def _normalizar_encabezado(texto):
    import unicodedata
    texto = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", texto.lower()).split())


def _celda(valor):
    """Texto de una celda: '' si está vacía, sin '.0' en los números enteros, espacios normalizados."""
    if valor is None:
        return ""
    try:
        if valor != valor:  # NaN
            return ""
    except Exception:
        pass
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return " ".join(str(valor).split())


def _mapear_columnas(columnas):
    """{campo: nombre_de_columna_original} según los encabezados reconocidos."""
    normalizadas = {col: _normalizar_encabezado(col) for col in columnas}
    mapa = {}
    for campo, alias in ALIAS_COLUMNAS.items():
        for col, norm in normalizadas.items():
            if norm in alias and col not in mapa.values():
                mapa[campo] = col
                break
    if "jugador" not in mapa:  # "APELLIDO" + "NOMBRE" en columnas separadas, o solo "NOMBRE"
        por_norm = {norm: col for col, norm in normalizadas.items()}
        if "apellido" in por_norm and "nombre" in por_norm:
            mapa["_apellido"], mapa["_nombre"] = por_norm["apellido"], por_norm["nombre"]
        elif "nombre" in por_norm:
            mapa["jugador"] = por_norm["nombre"]
    return mapa


def filas_desde_planilla(df):
    """Convierte un DataFrame en filas de sanciones: (filas, avisos).

    Lanza ValueError con un mensaje apto para el administrador si no hay columna de jugador
    ni de sanción. Las filas sin jugador ni sanción (títulos de sección como «DIVISIONAL A»,
    renglones en blanco) se saltean sin avisar; las incompletas se incluyen con un aviso para
    que se corrijan en la tabla antes de publicar.
    """
    mapa = _mapear_columnas(list(df.columns))
    if ("jugador" not in mapa and "_apellido" not in mapa) or "sancion" not in mapa:
        raise ValueError(
            "No encontré las columnas de jugador y sanción. La primera fila de la planilla debe ser "
            "el encabezado, con nombres como JUGADOR, CLUB, CATEGORÍA (o DIVISIÓN), PARTIDO, SANCIÓN "
            "y ARTÍCULO (o NORMA). El DNI se ignora."
        )
    if len(df) > IMPORT_FILAS_MAX:
        raise ValueError(f"La planilla supera el máximo de {IMPORT_FILAS_MAX} filas.")

    largos = {atributo: largo for _, atributo, largo, _ in COLUMNAS}
    filas, avisos = [], []
    for i, (_, registro) in enumerate(df.iterrows()):
        n = i + 2  # número de fila en la planilla (la 1 es el encabezado)
        fila = {atributo: "" for atributo in largos}
        for campo in largos:
            if campo == "jugador" and "_apellido" in mapa:
                fila["jugador"] = " ".join(
                    p for p in (_celda(registro.get(mapa["_apellido"])), _celda(registro.get(mapa["_nombre"]))) if p)
            elif campo in mapa:
                fila[campo] = _celda(registro.get(mapa[campo]))
        if not fila["jugador"] and not fila["sancion"]:
            continue
        faltan = [c for c in ("jugador", "sancion") if not fila[c]]
        if faltan:
            avisos.append(f"Fila {n}: falta {' y '.join(faltan)}; completala o quitala antes de publicar.")
        for atributo, largo in largos.items():
            if len(fila[atributo]) > largo:
                fila[atributo] = fila[atributo][:largo]
                avisos.append(f"Fila {n}: «{atributo}» se recortó a {largo} caracteres.")
        filas.append(fila)
    if not filas:
        raise ValueError("La planilla no tiene sancionados para importar.")
    return filas, avisos
