"""Alta de partidos de playoff y consulta de cruces de inferiores."""
import pytest

from app.database.db import db
from app.models.models import Club, Equipo, Fase, Partido, Temporada, Torneo
from conftest import token_de

RUTA = "/api/playoff/crear_partido"


@pytest.fixture
def playoff(app, temporada_activa):
    with app.app_context():
        torneo = Torneo.query.filter_by(activo=True).one()
        cuartos = Fase(nombre="Cuartos", torneo_id=torneo.id, orden=1, ida_vuelta=True)
        semi = Fase(nombre="Semifinal", torneo_id=torneo.id, orden=2, ida_vuelta=False)
        final = Fase(nombre="Final", torneo_id=torneo.id, orden=3, ida_vuelta=False)
        db.session.add_all([cuartos, semi, final])
        ids = {"torneo": torneo.id}
        for k in ("a", "b"):
            c = Club(nombre=f"Club {k}", localidad="X")
            db.session.add(c)
            db.session.flush()
            ids[k] = c.id
            for cat in ("Primera", "Quinta"):
                db.session.add(Equipo(club_id=c.id, categoria=cat))
        db.session.commit()
        return ids


def enviar(admin, payload, ruta=RUTA):
    return admin.post(ruta, json=payload, headers={"X-CSRFToken": token_de(admin, "/adminview")})


def payload(m, **extra):
    d = {"torneo_id": m["torneo"], "fase_nombre": "Cuartos", "categoria": "primera",
         "club_local_id": m["a"], "club_visitante_id": m["b"], "jornada": 1, "ida_vuelta": True,
         "fecha_partido": "2030-06-01", "hora_partido": "16:00"}
    d.update(extra)
    return d


def cantidad(app):
    with app.app_context():
        return Partido.query.count()


class TestCrearPartidoPlayoff:
    def test_ida_y_vuelta_crea_dos_partidos(self, app, admin, playoff):
        r = enviar(admin, payload(playoff))
        assert r.status_code == 200 and len(r.get_json()["ids"]) == 2 and cantidad(app) == 2

    def test_partido_unico_en_fase_sin_ida_y_vuelta(self, app, admin, playoff):
        with app.app_context():  # con Cuartos jugados, la Semifinal se puede cargar
            from app.models.models import Equipo
            fase = Fase.query.filter_by(nombre="Cuartos").one()
            ea = Equipo.query.filter_by(club_id=playoff["a"], categoria="Primera").one()
            eb = Equipo.query.filter_by(club_id=playoff["b"], categoria="Primera").one()
            db.session.add(Partido(jornada=1, categoria="primera", equipo_local_id=ea.id, equipo_visitante_id=eb.id,
                                   torneo_id=playoff["torneo"], fase_id=fase.id, jugado=True, goles_local=1, goles_visitante=0))
            db.session.commit()
        r = enviar(admin, payload(playoff, fase_nombre="Semifinal", ida_vuelta=False, jornada=None))
        assert r.status_code == 200 and len(r.get_json()["ids"]) == 1

    def test_duplicado(self, app, admin, playoff):
        enviar(admin, payload(playoff))
        assert enviar(admin, payload(playoff)).status_code == 409
        assert cantidad(app) == 2

    def test_acepta_ids_como_texto_numerico(self, app, admin, playoff):
        r = enviar(admin, payload(playoff, torneo_id=str(playoff["torneo"]), club_local_id=str(playoff["a"])))
        assert r.status_code == 200

    @pytest.mark.parametrize("cambio", [
        {"torneo_id": "abc"}, {"torneo_id": -1}, {"torneo_id": 1.5}, {"torneo_id": [1]}, {"torneo_id": True},
        {"club_local_id": "x"}, {"club_visitante_id": {"a": 1}}, {"club_local_id": 99999999999999999999},
        {"fase_id": "x", "fase_nombre": ""}, {"jornada": "x"}, {"jornada": 3}, {"jornada": -1},
        {"categoria": 5}, {"categoria": ["primera"]}, {"categoria": "juvenil"},
        {"fase_nombre": 5}, {"ida_vuelta": 5}, {"ida_vuelta": [1]},
        {"fecha_partido": 20300601}, {"fecha_partido": "01/06/2030"}, {"fecha_partido": "2030-13-45"},
        {"hora_partido": 1600}, {"hora_partido": "99:99"},
    ])
    def test_payload_invalido_da_4xx_y_no_crea(self, app, admin, playoff, cambio):
        r = enviar(admin, payload(playoff, **cambio))
        assert 400 <= r.status_code < 500, (cambio, r.status_code)
        assert cantidad(app) == 0

    def test_mismo_club(self, app, admin, playoff):
        assert enviar(admin, payload(playoff, club_visitante_id=playoff["a"])).status_code == 400

    def test_torneo_inexistente_es_404_no_500(self, admin, playoff):
        assert enviar(admin, payload(playoff, torneo_id=999999)).status_code == 404

    def test_sin_temporada_activa_no_da_500(self, app, admin, playoff):
        with app.app_context():
            Temporada.query.update({"activa": False})
            db.session.commit()
        assert enviar(admin, payload(playoff)).status_code == 400

    def test_club_inexistente(self, admin, playoff):
        assert enviar(admin, payload(playoff, club_local_id=999999)).status_code == 404

    def test_fase_inexistente(self, admin, playoff):
        assert enviar(admin, payload(playoff, fase_nombre="Inventada")).status_code == 404

    def test_fase_posterior_requiere_la_anterior(self, app, admin, playoff):
        r = enviar(admin, payload(playoff, fase_nombre="Final", ida_vuelta=False))
        assert r.status_code == 400 and cantidad(app) == 0

    @pytest.mark.parametrize("cuerpo", [[], "x", 5, None, {}])
    def test_cuerpo_invalido(self, admin, cuerpo):
        assert enviar(admin, cuerpo).status_code == 400

    def test_sin_content_type_json(self, admin):
        r = admin.post(RUTA, data="x", content_type="text/plain",
                       headers={"X-CSRFToken": token_de(admin, "/adminview")})
        assert r.status_code == 400

    def test_error_interno_no_filtra(self, admin, playoff, monkeypatch):
        from app.routes import views as v
        monkeypatch.setattr(v, "FORMATO", None)
        r = enviar(admin, payload(playoff))
        assert r.status_code == 500 and "NoneType" not in r.get_data(as_text=True)


class TestCrucesInferiores:
    RUTA = "/get_partidos_cruce_inferiores"

    @pytest.mark.parametrize("cuerpo", [
        {"jornada": "x", "local": 1, "visitante": 2}, {"jornada": 1, "local": None, "visitante": 2},
        {"jornada": 1, "local": 1}, {"jornada": 0, "local": 1, "visitante": 2},
        {"jornada": 1, "local": [1], "visitante": 2}, {"jornada": 1, "local": -1, "visitante": 2},
        [], "x", None,
    ])
    def test_datos_invalidos_dan_400(self, admin, cuerpo):
        assert enviar(admin, cuerpo, self.RUTA).status_code == 400

    def test_consulta_valida_sin_partidos(self, admin, playoff):
        r = enviar(admin, {"jornada": 1, "local": playoff["a"], "visitante": playoff["b"]}, self.RUTA)
        assert r.status_code == 200 and r.get_json() == {}

    def test_consulta_devuelve_partido_pendiente(self, app, admin, playoff):
        with app.app_context():
            ea = Equipo.query.filter_by(club_id=playoff["a"], categoria="Quinta").one()
            eb = Equipo.query.filter_by(club_id=playoff["b"], categoria="Quinta").one()
            db.session.add(Partido(jornada=1, categoria="quinta", equipo_local_id=ea.id,
                                   equipo_visitante_id=eb.id, torneo_id=playoff["torneo"], jugado=False))
            db.session.commit()
        r = enviar(admin, {"jornada": 1, "local": playoff["a"], "visitante": playoff["b"]}, self.RUTA)
        assert "Quinta" in r.get_json()
