"""Alta manual de jugadores y asignación a equipos."""
import io
from datetime import date, timedelta

import pytest

from app.database.db import db
from app.models.models import Jugador
from conftest import token_de

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(autouse=True)
def cloudinary_falso(monkeypatch):
    monkeypatch.setattr("cloudinary.uploader.upload",
                        lambda archivo, **kw: {"secure_url": "https://res.cloudinary.com/x/image/upload/v1/f.png"})


def datos(admin, cid, **extra):
    d = {"csrf_token": token_de(admin, "/cargar_jugadores"), "numeroCarnet": "100",
         "nombre": "Juan", "apellido": "Pérez", "club_id": str(cid), "fechaNacimiento": "2000-05-01"}
    d.update(extra)
    return d


def jugadores(app):
    with app.app_context():
        return Jugador.query.order_by(Jugador.numero_carnet).all()


def alta(admin, cid, **extra):
    return admin.post("/cargar_jugadores", data=datos(admin, cid, **extra))


class TestAlta:
    def test_alta_valida(self, app, admin, crear_club):
        cid = crear_club()
        r = alta(admin, cid)
        assert r.status_code == 302
        j = jugadores(app)[0]
        assert (j.numero_carnet, j.nombre, j.apellido, j.club_id) == (100, "Juan", "Pérez", cid)
        assert isinstance(j.numero_carnet, int)

    def test_normaliza_espacios_del_nombre(self, app, admin, crear_club):
        alta(admin, crear_club(), nombre="  Juan   Carlos ", apellido=" De   la Cruz")
        j = jugadores(app)[0]
        assert (j.nombre, j.apellido) == ("Juan Carlos", "De la Cruz")

    def test_fecha_opcional(self, app, admin, crear_club):
        alta(admin, crear_club(), fechaNacimiento="")
        assert jugadores(app)[0].fecha_nacimiento is None

    @pytest.mark.parametrize("campo,valor", [
        ("numeroCarnet", ""), ("numeroCarnet", "abc"), ("numeroCarnet", "-5"), ("numeroCarnet", "0"),
        ("numeroCarnet", "1.5"), ("numeroCarnet", "²"), ("numeroCarnet", "99999999999"),
        ("numeroCarnet", "100000000"),
        ("nombre", ""), ("nombre", "   "), ("nombre", "n" * 101),
        ("apellido", ""), ("apellido", "a" * 101),
        ("club_id", ""), ("club_id", "abc"), ("club_id", "9999"), ("club_id", "-1"),
        ("club_id", "99999999999999999999"),
        ("fechaNacimiento", "31/12/2000"), ("fechaNacimiento", "2000-13-45"),
        ("fechaNacimiento", "1800-01-01"),
        ("fechaNacimiento", (date.today() + timedelta(days=1)).isoformat()),
    ])
    def test_datos_invalidos_no_crean_jugador(self, app, admin, crear_club, campo, valor):
        r = alta(admin, crear_club(), **{campo: valor})
        assert r.status_code == 200, (campo, valor)
        assert jugadores(app) == []

    def test_campos_ausentes_no_dan_500(self, admin):
        r = admin.post("/cargar_jugadores", data={"csrf_token": token_de(admin, "/cargar_jugadores")})
        assert r.status_code == 200

    def test_club_dado_de_baja_no_acepta_jugadores(self, app, admin, crear_club):
        cid = crear_club(activo=False)
        assert alta(admin, cid).status_code == 200
        assert jugadores(app) == []

    def test_carnet_duplicado(self, app, admin, crear_club):
        cid = crear_club()
        alta(admin, cid)
        r = alta(admin, cid, nombre="Otro", apellido="Distinto")
        assert r.status_code == 200 and len(jugadores(app)) == 1

    def test_mismo_nombre_en_mismo_club(self, app, admin, crear_club):
        cid = crear_club()
        alta(admin, cid)
        r = alta(admin, cid, numeroCarnet="101")
        assert r.status_code == 200 and len(jugadores(app)) == 1

    def test_mismo_nombre_en_otro_club_es_valido(self, app, admin, crear_club):
        alta(admin, crear_club("A"))
        alta(admin, crear_club("B"), numeroCarnet="101")
        assert len(jugadores(app)) == 2

    def test_html_en_nombre_se_escapa_al_mostrarse(self, app, admin, crear_club):
        r = alta(admin, crear_club(), nombre="<script>alert(1)</script>")
        # el formulario se vuelve a mostrar o se guarda: en ambos casos nunca sin escapar
        html = admin.get("/cargar_jugadores").get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html


class TestFoto:
    def test_foto_valida(self, app, admin, crear_club):
        alta(admin, crear_club(), foto=(io.BytesIO(PNG), "f.png"))
        assert jugadores(app)[0].foto_url.startswith("https://res.cloudinary.com/")

    def test_foto_con_extension_falsa_se_rechaza(self, app, admin, crear_club):
        r = alta(admin, crear_club(), foto=(io.BytesIO(b"<?php echo 1;"), "f.png"))
        assert r.status_code == 200 and jugadores(app) == []

    def test_foto_con_extension_no_permitida(self, app, admin, crear_club):
        r = alta(admin, crear_club(), foto=(io.BytesIO(PNG), "f.svg"))
        assert r.status_code == 200 and jugadores(app) == []

    def test_foto_enorme(self, app, admin, crear_club):
        r = alta(admin, crear_club(), foto=(io.BytesIO(PNG + b"0" * (2 * 1024 * 1024)), "f.png"))
        assert r.status_code == 200 and jugadores(app) == []


# ------------------------------------------------- asignar jugador a equipo
from app.models.models import Equipo, JugadorEquipo  # noqa: E402

RUTA_ASIG = "/asignar_jugador_categoria"
AJAX = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def jugador_y_equipo(app, crear_club):
    cid = crear_club("Club Uno")
    with app.app_context():
        j = Jugador(numero_carnet=50, nombre="Ana", apellido="Gómez", club_id=cid)
        e = Equipo(club_id=cid, categoria="Primera")
        db.session.add_all([j, e])
        db.session.commit()
        return j.numero_carnet, e.id


def asignar(admin, carnet, equipo, ajax=True):
    return admin.post(RUTA_ASIG, data={"csrf_token": token_de(admin, RUTA_ASIG),
                                       "numero_carnet": carnet, "equipo_id": equipo},
                      headers=AJAX if ajax else {})


def asignaciones(app):
    with app.app_context():
        return JugadorEquipo.query.count()


class TestAsignar:
    def test_asignacion_valida(self, app, admin, jugador_y_equipo):
        r = asignar(admin, *jugador_y_equipo)
        assert r.status_code == 200 and r.get_json() == {"ok": True, "nombre": "Gómez, Ana"}
        assert asignaciones(app) == 1

    def test_sin_ajax_redirige(self, app, admin, jugador_y_equipo):
        assert asignar(admin, *jugador_y_equipo, ajax=False).status_code == 302
        assert asignaciones(app) == 1

    def test_duplicada(self, app, admin, jugador_y_equipo):
        asignar(admin, *jugador_y_equipo)
        r = asignar(admin, *jugador_y_equipo)
        assert r.status_code == 400 and r.get_json()["ok"] is False
        assert asignaciones(app) == 1

    @pytest.mark.parametrize("carnet,equipo", [
        ("", "1"), ("50", ""), ("abc", "1"), ("50", "abc"), ("-1", "1"), ("50", "-1"),
        ("1.5", "1"), ("²", "1"), ("99999999999999999999", "1"), ("50", "99999999999999999999"),
    ])
    def test_ids_invalidos(self, app, admin, jugador_y_equipo, carnet, equipo):
        r = asignar(admin, carnet, equipo)
        assert r.status_code == 400 and r.get_json()["ok"] is False
        assert asignaciones(app) == 0

    def test_jugador_inexistente_no_da_500(self, app, admin, jugador_y_equipo):
        r = asignar(admin, "9999", jugador_y_equipo[1])
        assert r.status_code == 404 and asignaciones(app) == 0

    def test_equipo_inexistente(self, app, admin, jugador_y_equipo):
        r = asignar(admin, jugador_y_equipo[0], "9999")
        assert r.status_code == 404 and asignaciones(app) == 0

    def test_equipo_dado_de_baja(self, app, admin, jugador_y_equipo):
        with app.app_context():
            db.session.get(Equipo, jugador_y_equipo[1]).activo = False
            db.session.commit()
        assert asignar(admin, *jugador_y_equipo).status_code == 404
        assert asignaciones(app) == 0

    def test_campos_ausentes(self, admin):
        r = admin.post(RUTA_ASIG, data={"csrf_token": token_de(admin, RUTA_ASIG)}, headers=AJAX)
        assert r.status_code == 400


def test_api_jugadores_por_equipo(admin, app, jugador_y_equipo):
    asignar(admin, *jugador_y_equipo)
    r = admin.get(f"/api/jugadores_por_equipo/{jugador_y_equipo[1]}")
    assert r.get_json()[0]["nombre"] == "Gómez, Ana"
