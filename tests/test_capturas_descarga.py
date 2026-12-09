"""Descarga de capturas para redes: individual y ZIP por categoría / jornada."""
import io
import zipfile
from unittest.mock import patch

import pytest

from app.database.db import db
from app.models.models import CapturaJornada, Temporada

PNG = b"\x89PNG\r\n\x1a\nfake"


class _Resp:
    content = PNG

    def raise_for_status(self):
        pass


@pytest.fixture
def capturas(app, temporada_activa):
    with app.app_context():
        t = Temporada.query.filter_by(activa=True).first()
        ids = []
        for cat in ("Primera", "Segunda"):
            for tipo in ("tabla_posiciones", "resultados", "proxima_fecha"):
                c = CapturaJornada(temporada_id=t.id, bloque="mayores", categoria=cat, jornada=5,
                                   tipo=tipo, cloudinary_url=f"https://res.cloudinary.com/x/{cat}_{tipo}.png",
                                   cloudinary_public_id=f"{cat}_{tipo}")
                db.session.add(c)
                db.session.flush()
                ids.append(c.id)
        db.session.commit()
        return ids


def _zip(resp):
    return zipfile.ZipFile(io.BytesIO(resp.data))


@patch("app.routes.views.requests.get", return_value=_Resp())
def test_individual(_get, admin, capturas):
    r = admin.get(f"/admin/capturas/{capturas[0]}/descargar")
    assert r.status_code == 200
    assert r.data == PNG
    assert "Jornada5_Primera_tabla_posiciones.png" in r.headers["Content-Disposition"]


@patch("app.routes.views.requests.get", return_value=_Resp())
def test_zip_categoria(_get, admin, capturas):
    r = admin.get("/admin/capturas/descargar?bloque=mayores&jornada=5&categoria=Primera")
    assert r.status_code == 200
    assert "Jornada5_Primera.zip" in r.headers["Content-Disposition"]
    assert sorted(_zip(r).namelist()) == ["proxima_fecha.png", "resultados.png", "tabla_posiciones.png"]


@patch("app.routes.views.requests.get", return_value=_Resp())
def test_zip_jornada(_get, admin, capturas):
    r = admin.get("/admin/capturas/descargar?bloque=mayores&jornada=5")
    assert r.status_code == 200
    assert "Jornada5_Mayores.zip" in r.headers["Content-Disposition"]
    nombres = _zip(r).namelist()
    assert len(nombres) == 6
    assert "Primera/tabla_posiciones.png" in nombres and "Segunda/resultados.png" in nombres


def test_inexistentes_y_parametros_invalidos(admin, capturas):
    assert admin.get("/admin/capturas/99999/descargar").status_code == 404
    assert admin.get("/admin/capturas/descargar?bloque=mayores&jornada=9").status_code == 404
    assert admin.get("/admin/capturas/descargar?bloque=xx&jornada=5").status_code == 400
    assert admin.get("/admin/capturas/descargar?bloque=mayores&jornada=abc").status_code == 400


def test_sin_sesion_admin(cliente, capturas):
    for ruta in (f"/admin/capturas/{capturas[0]}/descargar", "/admin/capturas/descargar?bloque=mayores&jornada=5"):
        r = cliente.get(ruta)
        assert r.status_code in (302, 401, 403)


def test_pagina_muestra_botones(admin, capturas):
    html = admin.get("/admin/capturas").get_data(as_text=True)
    assert "Descargar todo (.zip)" in html
    assert html.count('class="captura-dl"') == 6
