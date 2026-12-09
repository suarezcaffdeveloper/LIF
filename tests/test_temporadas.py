"""Panel de temporadas y torneos."""
import pytest

from app.database.db import db
from app.ligas import FORMATO
from app.models.models import Fase, Temporada, Torneo
from conftest import token_de


def crear(admin, nombre, tk=None):
    return admin.post("/admin/temporadas", data={"nombre": nombre,
                                                 "csrf_token": tk or token_de(admin, "/admin/temporadas")})


def temporadas(app):
    with app.app_context():
        return [(t.nombre, t.activa) for t in Temporada.query.order_by(Temporada.nombre)]


class TestCrear:
    def test_crea_activa_con_torneos_y_fases(self, app, admin):
        r = crear(admin, "2030")
        assert r.status_code == 302
        with app.app_context():
            t = Temporada.query.filter_by(nombre="2030").one()
            assert t.activa
            assert {x.nombre for x in t.torneos} == set(FORMATO.TORNEOS)
            assert [x.nombre for x in t.torneos if x.activo] == [FORMATO.TORNEO_INICIAL]
            for torneo in t.torneos:
                assert Fase.query.filter_by(torneo_id=torneo.id).count() == len(FORMATO.FASES)

    def test_la_nueva_desactiva_a_las_anteriores(self, app, admin):
        crear(admin, "2030")
        crear(admin, "2031")
        assert temporadas(app) == [("2030", False), ("2031", True)]
        with app.app_context():
            assert Torneo.query.filter_by(activo=True).count() == 1

    @pytest.mark.parametrize("valor", [
        "", "   ", "abc", "20a5", "²⁰²⁶", "٢٠٢٦", "-2026", "2026.5", "202", "20266",
        "1999", "2101", "0000", "<script>", "2026; DROP TABLE temporada",
    ])
    def test_valores_invalidos_no_crean_nada(self, app, admin, valor):
        r = crear(admin, valor)
        assert r.status_code == 302
        assert temporadas(app) == []

    def test_campo_ausente_no_da_500(self, admin):
        r = admin.post("/admin/temporadas", data={"csrf_token": token_de(admin, "/admin/temporadas")})
        assert r.status_code == 302

    def test_duplicada_no_se_crea_dos_veces(self, app, admin):
        crear(admin, "2030")
        crear(admin, "2030")
        assert temporadas(app) == [("2030", True)]

    def test_espacios_alrededor_se_ignoran(self, app, admin):
        crear(admin, " 2030 ")
        assert temporadas(app) == [("2030", True)]

    def test_un_valor_invalido_no_desactiva_la_temporada_activa(self, app, admin, temporada_activa):
        crear(admin, "xx")
        assert temporadas(app) == [("2026", True)]


class TestActivar:
    def _dos(self, app):
        with app.app_context():
            a = Temporada(nombre="2030", activa=False)
            b = Temporada(nombre="2031", activa=True)
            db.session.add_all([a, b])
            db.session.flush()
            ta = Torneo(nombre="Apertura", temporada_id=a.id, activo=False)
            tb = Torneo(nombre="Apertura", temporada_id=b.id, activo=True)
            db.session.add_all([ta, tb])
            db.session.commit()
            return a.id, b.id, ta.id, tb.id

    def test_activar_temporada_deja_una_sola(self, app, admin):
        a, b, ta, tb = self._dos(app)
        r = admin.post(f"/admin/activar_temporada/{a}", data={"csrf_token": token_de(admin, "/admin/temporadas")})
        assert r.status_code == 302
        assert temporadas(app) == [("2030", True), ("2031", False)]
        with app.app_context():
            assert Torneo.query.filter_by(activo=True).count() == 0

    def test_temporada_inexistente_404(self, admin):
        r = admin.post("/admin/activar_temporada/9999", data={"csrf_token": token_de(admin, "/admin/temporadas")})
        assert r.status_code == 404

    def test_activar_torneo_de_la_temporada_activa(self, app, admin):
        a, b, ta, tb = self._dos(app)
        with app.app_context():
            otro = Torneo(nombre="Clausura", temporada_id=b, activo=False)
            db.session.add(otro)
            db.session.commit()
            otro_id = otro.id
        admin.post(f"/admin/activar_torneo/{otro_id}", data={"csrf_token": token_de(admin, "/admin/temporadas")})
        with app.app_context():
            assert [t.nombre for t in Torneo.query.filter_by(activo=True)] == ["Clausura"]

    def test_no_activa_torneo_de_temporada_inactiva(self, app, admin):
        a, b, ta, tb = self._dos(app)
        admin.post(f"/admin/activar_torneo/{ta}", data={"csrf_token": token_de(admin, "/admin/temporadas")})
        with app.app_context():
            assert [t.id for t in Torneo.query.filter_by(activo=True)] == [tb]

    def test_torneo_inexistente_404(self, admin):
        r = admin.post("/admin/activar_torneo/9999", data={"csrf_token": token_de(admin, "/admin/temporadas")})
        assert r.status_code == 404

    def test_ids_no_numericos_404(self, admin):
        tk = token_de(admin, "/admin/temporadas")
        assert admin.post("/admin/activar_torneo/abc", data={"csrf_token": tk}).status_code == 404
        assert admin.post("/admin/activar_temporada/-1", data={"csrf_token": tk}).status_code == 404

    def test_get_no_permitido(self, admin):
        assert admin.get("/admin/activar_temporada/1").status_code == 405
        assert admin.get("/admin/activar_torneo/1").status_code == 405


def test_pagina_lista_temporadas(admin, temporada_activa):
    html = admin.get("/admin/temporadas").get_data(as_text=True)
    assert "2026" in html
