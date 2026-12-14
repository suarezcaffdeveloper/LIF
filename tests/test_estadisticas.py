"""Carga de estadísticas de partidos (Primera/Reserva y Inferiores)."""
import pytest

from app.database.db import db
from app.models.models import (Club, Equipo, EstadoJugadorPartido, Jugador, Partido, TablaPosiciones,
                               Temporada, Torneo)
from app.routes import views as v
from conftest import token_de


@pytest.fixture(autouse=True)
def sin_efectos_externos(monkeypatch):
    """Nada de capturas: la jornada nunca se considera completa salvo que el test lo pida."""
    monkeypatch.setattr(v, "jornada_completa", lambda *a, **k: False)
    monkeypatch.setattr(v, "generar_capturas_jornada", lambda *a, **k: None)


@pytest.fixture
def mundo(app, temporada_activa):
    """Dos clubes con equipos Primera/Reserva/Quinta, 2 jugadores por club y un partido de cada."""
    with app.app_context():
        torneo = Torneo.query.filter_by(activo=True).one()
        ids = {"torneo": torneo.id}
        for k, nombre in (("a", "Club A"), ("b", "Club B")):
            c = Club(nombre=nombre, localidad="X")
            db.session.add(c)
            db.session.flush()
            ids[k] = c.id
            for cat in ("Primera", "Reserva", "Quinta"):
                e = Equipo(club_id=c.id, categoria=cat)
                db.session.add(e)
                db.session.flush()
                ids[f"{k}_{cat.lower()}"] = e.id
        base = 100
        for k in ("a", "b"):
            for n in range(2):
                base += 1
                db.session.add(Jugador(numero_carnet=base, nombre=f"J{base}", apellido="Z", club_id=ids[k]))
                ids[f"j_{k}{n}"] = base
        db.session.flush()
        for cat in ("primera", "reserva", "quinta"):
            p = Partido(jornada=1, categoria=cat, equipo_local_id=ids[f"a_{cat}"],
                        equipo_visitante_id=ids[f"b_{cat}"], torneo_id=ids["torneo"], jugado=False)
            db.session.add(p)
            db.session.flush()
            ids[f"p_{cat}"] = p.id
        db.session.commit()
        return ids


def enviar(admin, ruta, payload):
    return admin.post(ruta, json=payload, headers={"X-CSRFToken": token_de(admin, "/adminview")})


def partido(app, pid):
    with app.app_context():
        p = db.session.get(Partido, pid)
        return p.jugado, p.goles_local, p.goles_visitante


def base(m, cat="primera", **extra):
    d = {"partido_id": m[f"p_{cat}"], "goles_local": 1, "goles_visitante": 0,
         "goleadores_local": [{"jugador_id": m["j_a0"], "goles": 1}], "goleadores_visitante": [],
         "amarillas_local": [], "amarillas_visitante": [], "rojas_local": [], "rojas_visitante": []}
    d.update(extra)
    return d


class TestPrimeraReserva:
    @pytest.mark.parametrize("ruta,cat", [("/api/guardar_primera", "primera"), ("/api/guardar_reserva", "reserva")])
    def test_guarda_resultado_valido(self, app, admin, mundo, ruta, cat):
        r = enviar(admin, ruta, base(mundo, cat))
        assert r.status_code == 200 and r.get_json()["success"]
        assert partido(app, mundo[f"p_{cat}"]) == (True, 1, 0)
        with app.app_context():
            assert db.session.get(EstadoJugadorPartido, (mundo["j_a0"], mundo[f"p_{cat}"])).cant_goles == 1

    def test_tarjetas(self, app, admin, mundo):
        r = enviar(admin, "/api/guardar_primera",
                   base(mundo, amarillas_local=[mundo["j_a1"]], rojas_visitante=[mundo["j_b0"]]))
        assert r.status_code == 200
        with app.app_context():
            assert db.session.get(EstadoJugadorPartido, (mundo["j_a1"], mundo["p_primera"])).tarjetas_amarillas == 1
            assert db.session.get(EstadoJugadorPartido, (mundo["j_b0"], mundo["p_primera"])).tarjetas_rojas == 1

    def test_no_se_carga_dos_veces(self, app, admin, mundo):
        enviar(admin, "/api/guardar_primera", base(mundo))
        r = enviar(admin, "/api/guardar_primera", base(mundo, goles_local=1))
        assert r.status_code == 400

    def test_categoria_cruzada_se_rechaza(self, admin, mundo):
        r = enviar(admin, "/api/guardar_reserva", base(mundo, "primera"))
        assert r.status_code == 400

    def test_goles_deben_coincidir_con_goleadores(self, app, admin, mundo):
        r = enviar(admin, "/api/guardar_primera", base(mundo, goles_local=3))
        assert r.status_code == 400 and partido(app, mundo["p_primera"])[0] is False

    def test_goleador_duplicado(self, admin, mundo):
        g = [{"jugador_id": mundo["j_a0"], "goles": 1}, {"jugador_id": mundo["j_a0"], "goles": 1}]
        assert enviar(admin, "/api/guardar_primera", base(mundo, goles_local=2, goleadores_local=g)).status_code == 400

    def test_amarilla_y_roja_mismo_jugador(self, admin, mundo):
        r = enviar(admin, "/api/guardar_primera",
                   base(mundo, amarillas_local=[mundo["j_a1"]], rojas_local=[mundo["j_a1"]]))
        assert r.status_code == 400

    def test_empate_sin_penales_en_fase_normal_se_guarda(self, app, admin, mundo):
        r = enviar(admin, "/api/guardar_primera", base(mundo, goles_local=0, goleadores_local=[]))
        assert r.status_code == 200 and partido(app, mundo["p_primera"]) == (True, 0, 0)

    def test_partido_inexistente(self, admin, mundo):
        assert enviar(admin, "/api/guardar_primera", base(mundo, partido_id=999999)).status_code == 404

    @pytest.mark.parametrize("cambio", [
        {"partido_id": None}, {"partido_id": "abc"}, {"partido_id": -1}, {"partido_id": 1.5},
        {"partido_id": True}, {"partido_id": [1]},
        {"goles_local": "x"}, {"goles_local": -1}, {"goles_local": 100}, {"goles_local": None},
        {"goles_local": {"a": 1}}, {"goles_visitante": 1e10},
        {"goleadores_local": "no-lista"}, {"goleadores_local": [1, 2]}, {"goleadores_local": [None]},
        {"goleadores_local": [{"jugador_id": "x", "goles": 1}]},
        {"goleadores_local": [{"jugador_id": 101, "goles": "x"}]},
        {"goleadores_local": [{"jugador_id": 101, "goles": -1}]},
        {"goleadores_local": [{"jugador_id": 999999, "goles": 1}]},
        {"goleadores_local": [{"jugador_id": 101, "goles": 1}] * 41},
        {"amarillas_local": "x"}, {"amarillas_local": [None]}, {"amarillas_local": [0]},
        {"amarillas_local": ["a"]}, {"amarillas_local": {"101": 1}}, {"amarillas_local": [999999]},
        {"rojas_visitante": [[1]]},
        {"penales": 1.5}, {"penales": True}, {"penales": {"local": "x", "visitante": 1}},
        {"penales": {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}},
    ])
    def test_payload_malformado_da_400_sin_tocar_la_base(self, app, admin, mundo, cambio):
        payload = base(mundo)
        payload.update(cambio)
        r = enviar(admin, "/api/guardar_primera", payload)
        assert r.status_code == 400, cambio
        assert r.get_json()["success"] is False
        assert partido(app, mundo["p_primera"])[0] is False

    @pytest.mark.parametrize("cuerpo", [[], [1], "texto", 5, None])
    def test_cuerpo_que_no_es_objeto(self, admin, mundo, cuerpo):
        assert enviar(admin, "/api/guardar_primera", cuerpo).status_code == 400

    def test_json_roto_o_sin_content_type(self, admin):
        tk = {"X-CSRFToken": token_de(admin, "/adminview")}
        assert admin.post("/api/guardar_primera", data="{roto", content_type="application/json",
                          headers=tk).status_code == 400
        assert admin.post("/api/guardar_primera", data="x=1", headers=tk).status_code == 400

    def test_jornada_completa_genera_capturas_sin_mails(self, admin, mundo, monkeypatch):
        llamadas = []
        monkeypatch.setattr(v, "jornada_completa", lambda *a, **k: True)
        monkeypatch.setattr(v, "generar_capturas_jornada", lambda **kw: llamadas.append(kw))
        r = enviar(admin, "/api/guardar_primera", base(mundo))
        assert r.status_code == 200 and r.get_json()["jornada_completa"] is True
        assert len(llamadas) == 1 and llamadas[0]["bloque"] == "mayores"
        assert "mail" not in r.get_json()["message"].lower()

    def test_error_en_capturas_no_filtra_detalle(self, admin, mundo, monkeypatch):
        monkeypatch.setattr(v, "jornada_completa", lambda *a, **k: True)
        monkeypatch.setattr(v, "generar_capturas_jornada", lambda **kw: (_ for _ in ()).throw(RuntimeError("CAPTURA-SECRETA")))
        r = enviar(admin, "/api/guardar_primera", base(mundo))
        assert r.status_code == 200 and "CAPTURA-SECRETA" not in r.get_data(as_text=True)

    def test_error_interno_no_filtra_detalle(self, admin, mundo, monkeypatch):
        monkeypatch.setattr(v, "recalcular_tabla_posiciones", lambda c: (_ for _ in ()).throw(RuntimeError("BD-SECRETA")))
        r = enviar(admin, "/api/guardar_primera", base(mundo))
        assert r.status_code == 500 and "BD-SECRETA" not in r.get_data(as_text=True)


class TestInferiores:
    def test_guarda_resultado_valido(self, app, admin, mundo):
        r = enviar(admin, "/api/guardar_inferiores", base(mundo, "quinta"))
        assert r.status_code == 200 and r.get_json()["success"]
        assert partido(app, mundo["p_quinta"]) == (True, 1, 0)

    def test_tarjetas_como_lista_y_como_dict(self, app, admin, mundo):
        r = enviar(admin, "/api/guardar_inferiores",
                   base(mundo, "quinta", amarillas_local=[mundo["j_a1"]], rojas_visitante={str(mundo["j_b0"]): 1}))
        assert r.status_code == 200
        with app.app_context():
            assert db.session.get(EstadoJugadorPartido, (mundo["j_a1"], mundo["p_quinta"])).tarjetas_amarillas == 1
            assert db.session.get(EstadoJugadorPartido, (mundo["j_b0"], mundo["p_quinta"])).tarjetas_rojas == 1

    def test_no_se_carga_dos_veces(self, admin, mundo):
        enviar(admin, "/api/guardar_inferiores", base(mundo, "quinta"))
        assert enviar(admin, "/api/guardar_inferiores", base(mundo, "quinta")).status_code == 409

    def test_goles_deben_coincidir(self, app, admin, mundo):
        assert enviar(admin, "/api/guardar_inferiores", base(mundo, "quinta", goles_visitante=2)).status_code == 400
        assert partido(app, mundo["p_quinta"])[0] is False

    @pytest.mark.parametrize("cambio", [
        {"partido_id": "abc"}, {"partido_id": None}, {"goles_local": "x"}, {"goles_local": 100},
        {"goleadores_local": "x"}, {"goleadores_local": [{"jugador_id": 999999, "goles": 1}]},
        {"amarillas_local": [None]}, {"amarillas_local": {"x": 1}}, {"amarillas_local": {"101": "x"}},
        {"amarillas_local": [999999]}, {"penales": "texto"}, {"penales": [1, 2]}, {"penales": 5},
        {"penales": {"local": "x", "visitante": 1}},
    ])
    def test_payload_malformado_da_400(self, app, admin, mundo, cambio):
        payload = base(mundo, "quinta")
        payload.update(cambio)
        r = enviar(admin, "/api/guardar_inferiores", payload)
        assert r.status_code == 400, cambio
        assert partido(app, mundo["p_quinta"])[0] is False

    @pytest.mark.parametrize("cuerpo", [[], "texto", None])
    def test_cuerpo_que_no_es_objeto(self, admin, mundo, cuerpo):
        assert enviar(admin, "/api/guardar_inferiores", cuerpo).status_code == 400

    def test_sin_content_type_json_ya_no_se_acepta(self, admin, mundo):
        # antes get_json(force=True) parseaba cualquier Content-Type (CSRF con text/plain)
        r = admin.post("/api/guardar_inferiores", data='{"partido_id": 1}', content_type="text/plain",
                       headers={"X-CSRFToken": token_de(admin, "/adminview")})
        assert r.status_code == 400

    def test_partido_inexistente(self, admin, mundo):
        r = enviar(admin, "/api/guardar_inferiores", base(mundo, "quinta", partido_id=999999))
        assert r.status_code in (404, 500)
