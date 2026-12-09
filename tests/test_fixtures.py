"""Panel de fixture: carga manual de partidos y generación automática."""
import pytest

from app.database.db import db
from app.models.models import Equipo, Partido, Torneo, Temporada
from conftest import token_de

AJAX = {"X-Requested-With": "XMLHttpRequest"}
PAGINA = "/adminview"


@pytest.fixture
def liga(app, crear_club, temporada_activa):
    """Dos clubes con Primera, Reserva, Quinta y Sexta + torneo inactivo (Clausura)."""
    with app.app_context():
        t = Temporada.query.filter_by(activa=True).one()
        db.session.add(Torneo(nombre="Clausura", temporada_id=t.id, activo=False))
        db.session.commit()
    a, b = crear_club("Club A", "Rosario"), crear_club("Club B", "Funes")
    with app.app_context():
        for cid in (a, b):
            for cat in ("Primera", "Reserva", "Quinta", "Sexta"):
                db.session.add(Equipo(club_id=cid, categoria=cat))
        db.session.commit()
    return a, b


def post(admin, ruta, **data):
    data.setdefault("csrf_token", token_de(admin, PAGINA))
    return admin.post(ruta, data=data, headers=AJAX)


def partidos(app):
    with app.app_context():
        return Partido.query.count()


class TestPartidoMayores:
    def test_crea_partidos_primera_y_reserva_en_ambos_torneos(self, app, admin, liga):
        a, b = liga
        r = post(admin, "/guardar_partido_mayores", jornada="1", club_local=a, club_visitante=b,
                 fecha="2030-05-01", hora="15:30")
        assert r.status_code == 200 and r.get_json()["success"]
        assert partidos(app) == 4

    def test_no_repite_un_cruce(self, app, admin, liga):
        a, b = liga
        post(admin, "/guardar_partido_mayores", jornada="1", club_local=a, club_visitante=b)
        r = post(admin, "/guardar_partido_mayores", jornada="2", club_local=a, club_visitante=b)
        assert r.status_code == 400 and partidos(app) == 4

    @pytest.mark.parametrize("campo,valor", [
        ("jornada", ""), ("jornada", "abc"), ("jornada", "0"), ("jornada", "-1"), ("jornada", "100"),
        ("jornada", "1.5"), ("jornada", "²"), ("jornada", "99999999999999999999"),
        ("club_local", ""), ("club_local", "abc"), ("club_local", "9999"), ("club_local", "-1"),
        ("club_visitante", "9999"),
        ("fecha", "01/05/2030"), ("fecha", "2030-13-40"), ("fecha", "x"),
        ("hora", "25:99"), ("hora", "tarde"),
    ])
    def test_datos_invalidos_dan_400_y_no_crean_nada(self, app, admin, liga, campo, valor):
        a, b = liga
        d = {"jornada": "1", "club_local": a, "club_visitante": b}
        d[campo] = valor
        r = post(admin, "/guardar_partido_mayores", **d)
        assert r.status_code == 400, (campo, valor)
        assert "error" in r.get_json() and partidos(app) == 0

    def test_mismo_club_local_y_visitante(self, app, admin, liga):
        r = post(admin, "/guardar_partido_mayores", jornada="1", club_local=liga[0], club_visitante=liga[0])
        assert r.status_code == 400

    def test_club_dado_de_baja(self, app, admin, liga):
        from app.models.models import Club
        with app.app_context():
            db.session.get(Club, liga[1]).activo = False
            db.session.commit()
        r = post(admin, "/guardar_partido_mayores", jornada="1", club_local=liga[0], club_visitante=liga[1])
        assert r.status_code == 400

    def test_sin_datos(self, admin):
        r = admin.post("/guardar_partido_mayores", data={}, headers={**AJAX, "X-CSRFToken": token_de(admin, PAGINA)})
        assert r.status_code == 400

    def test_sin_torneo_activo(self, app, admin, crear_club):
        a, b = crear_club("A"), crear_club("B")
        r = post(admin, "/guardar_partido_mayores", jornada="1", club_local=a, club_visitante=b)
        assert r.status_code == 400


class TestPartidoInferiores:
    def test_crea_en_categorias_comunes(self, app, admin, liga):
        a, b = liga
        r = post(admin, "/guardar_partido_inferiores", jornada="1", club_local=a, club_visitante=b)
        assert r.status_code == 200
        assert partidos(app) == 4  # quinta y sexta, ida y vuelta

    def test_acepta_json_con_ids_alternativos(self, app, admin, liga):
        a, b = liga
        r = admin.post("/guardar_partido_inferiores", json={"jornada": 3, "local_id": a, "visitante_id": b},
                       headers={"X-CSRFToken": token_de(admin, PAGINA)})
        assert r.status_code == 200 and partidos(app) == 4

    def test_json_invalido_o_lista_no_da_500(self, admin):
        tk = {"X-CSRFToken": token_de(admin, PAGINA)}
        assert admin.post("/guardar_partido_inferiores", data="no-json", content_type="application/json",
                          headers=tk).status_code == 400
        assert admin.post("/guardar_partido_inferiores", json=[1, 2], headers=tk).status_code == 400

    @pytest.mark.parametrize("campo,valor", [
        ("jornada", "x"), ("jornada", "0"), ("club_local", "9999"), ("club_visitante", ""),
        ("fecha", "mañana"), ("hora", "99:99"),
    ])
    def test_datos_invalidos(self, app, admin, liga, campo, valor):
        a, b = liga
        d = {"jornada": "1", "club_local": a, "club_visitante": b}
        d[campo] = valor
        assert post(admin, "/guardar_partido_inferiores", **d).status_code == 400
        assert partidos(app) == 0

    def test_sin_torneo_activo_no_da_500(self, app, admin, crear_club):
        a, b = crear_club("A"), crear_club("B")
        with app.app_context():
            t = Temporada(nombre="2027", activa=True)
            db.session.add(t)
            db.session.commit()
            for cid in (a, b):
                db.session.add(Equipo(club_id=cid, categoria="Quinta"))
            db.session.commit()
        r = post(admin, "/guardar_partido_inferiores", jornada="1", club_local=a, club_visitante=b)
        assert r.status_code == 400

    def test_sin_torneo_inactivo_crea_solo_la_ida(self, app, admin, crear_club, temporada_activa):
        a, b = crear_club("A"), crear_club("B")
        with app.app_context():
            for cid in (a, b):
                db.session.add(Equipo(club_id=cid, categoria="Quinta"))
            db.session.commit()
        r = post(admin, "/guardar_partido_inferiores", jornada="1", club_local=a, club_visitante=b)
        assert r.status_code == 200 and partidos(app) == 1


class TestGeneracionAutomatica:
    def test_mayores_genera_fixture(self, app, admin, liga):
        r = post(admin, "/generar_fixture_automatico_mayores")
        assert r.status_code == 200 and r.get_json()["ok"]
        assert partidos(app) > 0

    def test_mayores_no_pisa_partidos_existentes(self, app, admin, liga):
        post(admin, "/generar_fixture_automatico_mayores")
        antes = partidos(app)
        r = post(admin, "/generar_fixture_automatico_mayores")
        assert r.status_code == 400 and partidos(app) == antes

    def test_mayores_sin_clubes(self, admin, temporada_activa):
        assert post(admin, "/generar_fixture_automatico_mayores").status_code == 400

    def test_inferiores_genera_o_informa_sin_500(self, admin, liga):
        r = post(admin, "/generar_fixture_automatico_inferiores")
        assert r.status_code in (200, 400)

    def test_errores_internos_no_filtran_detalles(self, admin, liga, monkeypatch):
        from app.routes import views as v
        monkeypatch.setattr(v, "_round_robin", lambda ids: (_ for _ in ()).throw(RuntimeError("SECRETO-INTERNO")))
        for ruta in ("/generar_fixture_automatico_mayores", "/generar_fixture_automatico_inferiores"):
            r = post(admin, ruta)
            assert "SECRETO-INTERNO" not in r.get_data(as_text=True), ruta

    def test_periodista_no_puede(self, periodista):
        r = periodista.post("/generar_fixture_automatico_mayores",
                            data={"csrf_token": token_de(periodista)}, headers=AJAX)
        assert r.status_code in (302, 403)
