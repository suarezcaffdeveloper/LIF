"""XSS en el panel de administración: JS que arma HTML y vistas con nombres maliciosos."""
import glob
import os
import re

import pytest

from app.database.db import db
from app.models.models import Club, Equipo, Jugador, JugadorEquipo
from conftest import token_de

PLANTILLAS = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "app", "templates",
                                           "plantillasAdmin", "*.html")))
ASIGNACION = re.compile(r"\.innerHTML\s*\+?=\s*(`(?:[^`\\]|\\.)*`|'[^']*'|\"[^\"]*\")", re.S)
INTERPOLACION = re.compile(r"\$\{([^}]*)\}")
SEGURAS = ("escHtml(", "escapeHtml(", "buildPlayerOptions(", "buildOptions(")
PAYLOAD = '<img src=x onerror=alert(1)>'


@pytest.mark.parametrize("ruta", PLANTILLAS, ids=os.path.basename)
def test_todo_innerhtml_con_datos_va_escapado(ruta):
    """Cada `${...}` dentro de un innerHTML debe pasar por escHtml/escapeHtml."""
    codigo = open(ruta, encoding="utf-8").read()
    for m in ASIGNACION.finditer(codigo):
        for expr in INTERPOLACION.findall(m.group(1)):
            assert expr.strip().startswith(SEGURAS), f"{os.path.basename(ruta)}: ${{{expr}}} sin escapar"


def test_los_helpers_de_opciones_escapan():
    for nombre in ("cargar_estadisticas_mayores.html", "cargar_estadisticas_inferiores.html"):
        codigo = open(os.path.join(os.path.dirname(PLANTILLAS[0]), nombre), encoding="utf-8").read()
        helper = re.search(r"function build(?:Player)?Options\(.*?\n}\n", codigo, re.S).group(0)
        assert "p.nombre}" not in helper.replace("escHtml(p.nombre)", "").replace("escapeHtml(p.nombre)", "")


def test_el_panel_define_escHtml(admin):
    html = admin.get("/adminview").get_data(as_text=True)
    assert "window.escHtml" in html


def test_escHtml_neutraliza_comillas_y_etiquetas(admin):
    # La función vive en el HTML del panel: se comprueba que cubre los 5 caracteres peligrosos.
    html = admin.get("/adminview").get_data(as_text=True)
    cuerpo = re.search(r"window\.escHtml = function.*?\};", html, re.S).group(0)
    for esc in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
        assert esc in cuerpo


@pytest.fixture
def datos_maliciosos(app, crear_club):
    cid = crear_club(f"Club {PAYLOAD}", f"Loc {PAYLOAD}")
    with app.app_context():
        db.session.add(Equipo(club_id=cid, categoria="Primera"))
        db.session.add(Jugador(numero_carnet=7, nombre=PAYLOAD, apellido="<b>X</b>", club_id=cid))
        db.session.commit()
    return cid


@pytest.mark.parametrize("ruta", ["/cargar_clubes", "/cargar_equipos", "/cargar_jugadores",
                                  "/asignar_jugador_categoria", "/admin/temporadas", "/adminview"])
def test_vistas_del_panel_escapan_nombres_de_clubes(admin, datos_maliciosos, ruta):
    html = admin.get(ruta).get_data(as_text=True)
    assert PAYLOAD not in html and "<b>X</b>" not in html


def test_campos_del_formulario_de_jugador_escapan_lo_escrito(admin, datos_maliciosos):
    r = admin.post("/cargar_jugadores", data={"csrf_token": token_de(admin, "/cargar_jugadores"),
                                              "numeroCarnet": "abc", "nombre": '"><script>alert(1)</script>',
                                              "apellido": "x", "club_id": str(datos_maliciosos)})
    assert "<script>alert(1)</script>" not in r.get_data(as_text=True)
