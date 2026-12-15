"""Delegados: permisos, carga de goles en vivo, cierre del partido y marcador público."""
import datetime as dt

import pytest

from app.database.db import db
from app.models.models import (Club, Equipo, EstadoJugadorPartido, EventoPartido, Fase, Jugador, JugadorEquipo,
                               Partido, Torneo)
from app.routes import views as v
from app.routes.delegado import SEGUNDOS_DUPLICADO
from conftest import _crear_usuario, _login, token_de


@pytest.fixture(autouse=True)
def sin_efectos_externos(monkeypatch):
    """El cierre del delegado no debe generar capturas ni nada más: si lo intentara, el test falla."""
    def _boom(*a, **k):
        raise AssertionError("el cierre del delegado no debe disparar capturas ")
    monkeypatch.setattr(v, "jornada_completa", lambda *a, **k: True)
    monkeypatch.setattr(v, "generar_capturas_jornada", _boom)


@pytest.fixture
def mundo(app, temporada_activa):
    """Dos clubes con Primera/Reserva/Quinta, 2 jugadores por club (en Primera) y un partido de cada."""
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
        carnet = 100
        for k in ("a", "b"):
            for n in range(2):
                carnet += 1
                db.session.add(Jugador(numero_carnet=carnet, nombre=f"N{carnet}", apellido=f"A{carnet}", club_id=ids[k]))
                db.session.flush()
                db.session.add(JugadorEquipo(numero_carnet=carnet, equipo_id=ids[f"{k}_primera"]))
                ids[f"j_{k}{n}"] = carnet
        for cat in ("primera", "reserva", "quinta"):
            p = Partido(jornada=1, categoria=cat, equipo_local_id=ids[f"a_{cat}"],
                        equipo_visitante_id=ids[f"b_{cat}"], torneo_id=ids["torneo"], jugado=False)
            db.session.add(p)
            db.session.flush()
            ids[f"p_{cat}"] = p.id
        db.session.commit()
        return ids


@pytest.fixture
def del_cli(app):
    _crear_usuario(app, "del@test.local", "delegado")
    c = app.test_client()
    _login(c, "del@test.local")
    return c


def post(c, ruta, payload=None):
    return c.post(ruta, json=payload or {}, headers={"X-CSRFToken": token_de(c, "/delegado?lista=1")})


_n = {"i": 0}


def tok():
    _n["i"] += 1
    return f"tok-{_n['i']:06d}-abcdef"


def gol(c, m, lado="local", jugador=None, cat="primera", token=None, confirmar=True):
    # Por defecto confirma el aviso de "gol repetido": la mayoría de los tests cargan varios goles seguidos.
    return post(c, f"/api/delegado/partido/{m['p_' + cat]}/gol",
                {"lado": lado, "jugador_id": jugador, "token": token or tok(), "confirmar_duplicado": confirmar})


def gc(c, m, lado, jugador=None, cat="primera", confirmar=True):
    return post(c, f"/api/delegado/partido/{m['p_' + cat]}/gol_contra",
                {"lado": lado, "jugador_id": jugador, "token": tok(), "confirmar_duplicado": confirmar})


def iniciar(c, m, cat="primera"):
    return post(c, f"/api/delegado/partido/{m['p_' + cat]}/iniciar")


def finalizar(c, m, cat="primera", **extra):
    return post(c, f"/api/delegado/partido/{m['p_' + cat]}/finalizar", extra)


def estado(app, pid):
    with app.app_context():
        p = db.session.get(Partido, pid)
        return p.estado, p.jugado, p.goles_local, p.goles_visitante


class TestPermisos:
    def test_login_lleva_al_panel(self, app):
        _crear_usuario(app, "d2@test.local", "delegado")
        c = app.test_client()
        r = _login(c, "d2@test.local")
        assert r.status_code == 302 and r.headers["Location"].endswith("/delegado")

    def test_delegado_ve_su_panel(self, del_cli, mundo):
        assert del_cli.get("/delegado").status_code == 200

    @pytest.mark.parametrize("ruta", ["/adminview", "/cargar_estadisticas_mayores", "/cargar_clubes", "/crear_periodista"])
    def test_no_entra_al_admin(self, del_cli, ruta):
        r = del_cli.get(ruta)
        assert r.status_code in (302, 403)
        if r.status_code == 302:
            assert "/adminview" not in r.headers["Location"] or ruta == "/adminview"
            assert del_cli.get(ruta, follow_redirects=True).status_code == 200  # cae en el inicio, no en el admin

    def test_no_usa_la_api_admin(self, del_cli, mundo):
        r = post(del_cli, "/api/guardar_primera", {"partido_id": mundo["p_primera"], "goles_local": 0, "goles_visitante": 0})
        assert r.status_code == 403

    def test_anonimo_no_carga(self, app, mundo):
        c = app.test_client()
        r = c.post(f"/api/delegado/partido/{mundo['p_primera']}/iniciar", json={},
                   headers={"X-CSRFToken": token_de(c, "/login")})
        assert r.status_code == 401

    def test_usuario_comun_no_carga(self, app, mundo):
        # Un rol 'usuario' ya no puede iniciar sesión: queda como anónimo.
        _crear_usuario(app, "u@test.local", "usuario")
        c = app.test_client()
        _login(c, "u@test.local")
        assert c.get("/delegado", follow_redirects=False).status_code == 302
        r = c.post(f"/api/delegado/partido/{mundo['p_primera']}/iniciar", json={},
                   headers={"X-CSRFToken": token_de(c, "/login")})
        assert r.status_code in (401, 403)

    def test_delegado_dado_de_baja_no_entra(self, app):
        _crear_usuario(app, "baja@test.local", "delegado", activo=False)
        c = app.test_client()
        _login(c, "baja@test.local")
        assert c.get("/delegado").status_code in (302, 401)

    def test_admin_tambien_puede_cargar(self, admin, mundo):
        assert admin.get("/delegado").status_code == 200
        assert post(admin, f"/api/delegado/partido/{mundo['p_primera']}/iniciar").status_code == 200

    def test_csrf_obligatorio(self, del_cli, mundo):
        r = del_cli.post(f"/api/delegado/partido/{mundo['p_primera']}/iniciar", json={})
        assert r.status_code in (400, 403)
        assert estado(del_cli.application, mundo["p_primera"])[0] == "programado"


class TestFlujo:
    def test_flujo_completo(self, app, del_cli, mundo):
        assert iniciar(del_cli, mundo).status_code == 200
        assert estado(app, mundo["p_primera"])[0] == "en_juego"
        assert gol(del_cli, mundo, "local", mundo["j_a0"]).status_code == 201
        assert gol(del_cli, mundo, "local", mundo["j_a0"]).status_code == 201
        assert gol(del_cli, mundo, "visitante", mundo["j_b1"]).status_code == 201
        # En vivo el resultado oficial no se toca.
        assert estado(app, mundo["p_primera"]) == ("en_juego", False, 0, 0)

        r = finalizar(del_cli, mundo)
        assert r.status_code == 200, r.get_json()
        assert estado(app, mundo["p_primera"]) == ("finalizado", True, 2, 1)
        with app.app_context():
            assert db.session.get(EstadoJugadorPartido, (mundo["j_a0"], mundo["p_primera"])).cant_goles == 2
            assert db.session.get(EstadoJugadorPartido, (mundo["j_b1"], mundo["p_primera"])).cant_goles == 1
            assert db.session.get(Partido, mundo["p_primera"]).cerrado_por is not None

    def test_la_tabla_y_los_goleadores_se_actualizan_al_cerrar(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"])
        with app.app_context():  # en vivo todavía no cuenta para la tabla
            assert {f["nombre_equipo"]: f["cantidad_puntos"] for f in v.recalcular_tabla_posiciones("primera")} == \
                {"Club A": 0, "Club B": 0}
        finalizar(del_cli, mundo)
        with app.app_context():
            tabla = {f["nombre_equipo"]: f["cantidad_puntos"] for f in v.recalcular_tabla_posiciones("primera")}
            assert tabla == {"Club A": 3, "Club B": 0}
            goleadores = v.consulta_estadistica(EstadoJugadorPartido.cant_goles, "primera", limite=5)
            assert [(g.total) for g in goleadores][:1] == [1]

    def test_gol_en_contra(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        # Un jugador de B (visitante) mete un gol en contra: suma para A (local).
        r = gc(del_cli, mundo, "visitante", mundo["j_b0"])
        assert r.status_code == 201
        partido = r.get_json()["partido"]
        assert partido["local"]["goles"] == 1 and partido["visitante"]["goles"] == 0
        assert finalizar(del_cli, mundo).status_code == 200
        assert estado(app, mundo["p_primera"]) == ("finalizado", True, 1, 0)
        with app.app_context():  # el autor del gol en contra no figura como goleador
            assert db.session.get(EstadoJugadorPartido, (mundo["j_b0"], mundo["p_primera"])) is None

    def test_gol_en_contra_sin_identificar_puede_cerrar(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        gc(del_cli, mundo, "local", None)
        assert finalizar(del_cli, mundo).status_code == 200
        assert estado(app, mundo["p_primera"]) == ("finalizado", True, 0, 1)

    def test_no_se_cierra_con_goles_sin_autor(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", None)
        r = finalizar(del_cli, mundo)
        assert r.status_code == 400 and r.get_json()["sin_autor"] == 1
        assert estado(app, mundo["p_primera"])[1] is False
        evento_id = r_evento(app)
        r = post(del_cli, f"/api/delegado/evento/{evento_id}/autor", {"jugador_id": mundo["j_a1"]})
        assert r.status_code == 200
        assert finalizar(del_cli, mundo).status_code == 200

    def test_reserva_tambien(self, app, del_cli, mundo):
        iniciar(del_cli, mundo, "reserva")
        # La Reserva no tiene plantel cargado en este test: el gol queda sin autor y se anula.
        r = gol(del_cli, mundo, "local", None, cat="reserva")
        assert r.status_code == 201
        assert post(del_cli, f"/api/delegado/evento/{r.get_json()['partido']['eventos'][0]['id']}/anular").status_code == 200
        assert finalizar(del_cli, mundo, "reserva").status_code == 200
        assert estado(app, mundo["p_reserva"]) == ("finalizado", True, 0, 0)

    def test_un_empate_0_a_0(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        assert finalizar(del_cli, mundo).status_code == 200
        assert estado(app, mundo["p_primera"]) == ("finalizado", True, 0, 0)


def r_evento(app):
    with app.app_context():
        return EventoPartido.query.filter_by(anulado=False).first().id


class TestReglas:
    def test_no_hay_goles_sin_iniciar(self, del_cli, mundo):
        r = gol(del_cli, mundo, "local", mundo["j_a0"])
        assert r.status_code == 400 and "iniciar" in r.get_json()["message"].lower()

    def test_no_se_finaliza_sin_iniciar(self, del_cli, mundo):
        assert finalizar(del_cli, mundo).status_code == 400

    def test_jugador_de_otro_equipo(self, del_cli, mundo):
        iniciar(del_cli, mundo)
        r = gol(del_cli, mundo, "local", mundo["j_b0"])  # j_b0 es del visitante
        assert r.status_code == 400

    def test_jugador_inexistente_o_invalido(self, del_cli, mundo):
        iniciar(del_cli, mundo)
        assert gol(del_cli, mundo, "local", 99999).status_code == 400
        assert gol(del_cli, mundo, "local", "abc").status_code == 400
        assert gol(del_cli, mundo, "otro", None).status_code == 400

    def test_token_obligatorio(self, del_cli, mundo):
        iniciar(del_cli, mundo)
        r = post(del_cli, f"/api/delegado/partido/{mundo['p_primera']}/gol", {"lado": "local", "jugador_id": None})
        assert r.status_code == 400

    def test_reintento_con_el_mismo_token_no_duplica(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        t = tok()
        assert gol(del_cli, mundo, "local", mundo["j_a0"], token=t).status_code == 201
        r = gol(del_cli, mundo, "local", mundo["j_a0"], token=t)
        assert r.status_code == 200 and r.get_json()["partido"]["local"]["goles"] == 1
        with app.app_context():
            assert EventoPartido.query.count() == 1

    def test_gol_repetido_pide_confirmacion(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        assert gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False).status_code == 201
        r = gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False)  # el otro delegado, tokens distintos
        assert r.status_code == 409 and r.get_json()["duplicado"] is True
        with app.app_context():
            assert EventoPartido.query.count() == 1
        r = gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=True)  # "es otro gol"
        assert r.status_code == 201 and r.get_json()["partido"]["local"]["goles"] == 2

    def test_gol_distinto_no_se_frena(self, del_cli, mundo):
        iniciar(del_cli, mundo)
        assert gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False).status_code == 201
        assert gol(del_cli, mundo, "local", mundo["j_a1"], confirmar=False).status_code == 201  # otro jugador
        assert gol(del_cli, mundo, "visitante", mundo["j_b0"], confirmar=False).status_code == 201  # otro equipo
        assert gc(del_cli, mundo, "local", confirmar=False).status_code == 201  # en contra no es un gol propio

    def test_sin_identificar_repetido_tambien_avisa(self, del_cli, mundo):
        iniciar(del_cli, mundo)
        assert gol(del_cli, mundo, "local", None, confirmar=False).status_code == 201
        assert gol(del_cli, mundo, "local", None, confirmar=False).status_code == 409

    def test_pasada_la_ventana_no_avisa(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False)
        with app.app_context():
            e = EventoPartido.query.one()
            e.creado_en = dt.datetime.utcnow() - dt.timedelta(seconds=SEGUNDOS_DUPLICADO + 5)
            db.session.commit()
        assert gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False).status_code == 201

    def test_gol_anulado_no_cuenta_como_repetido(self, del_cli, mundo):
        iniciar(del_cli, mundo)
        r = gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False)
        post(del_cli, f"/api/delegado/evento/{r.get_json()['partido']['eventos'][0]['id']}/anular")
        assert gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False).status_code == 201

    def test_la_hora_del_toque_vale_para_la_cola_offline(self, del_cli, mundo):
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"], confirmar=False)
        viejo = int((dt.datetime.utcnow() - dt.timedelta(minutes=3)).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        # un gol que se tocó hace 3 minutos y recién llega no se confunde con el de hace instantes
        r = post(del_cli, f"/api/delegado/partido/{mundo['p_primera']}/gol",
                 {"lado": "local", "jugador_id": mundo["j_a0"], "token": tok(), "ts": viejo})
        assert r.status_code == 201

    def test_inferiores_no_se_cargan_en_vivo(self, del_cli, mundo):
        r = iniciar(del_cli, mundo, "quinta")
        assert r.status_code == 400

    def test_partido_inexistente(self, del_cli, mundo):
        assert post(del_cli, "/api/delegado/partido/999999/iniciar").status_code == 404

    def test_partido_de_otro_torneo(self, app, del_cli, mundo):
        with app.app_context():
            t = Torneo(nombre="Clausura", temporada_id=db.session.get(Torneo, mundo["torneo"]).temporada_id, activo=False)
            db.session.add(t)
            db.session.flush()
            db.session.get(Partido, mundo["p_primera"]).torneo_id = t.id
            db.session.commit()
        assert iniciar(del_cli, mundo).status_code == 400

    def test_partido_finalizado_queda_bloqueado(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"])
        eid = r_evento(app)
        finalizar(del_cli, mundo)
        assert gol(del_cli, mundo, "local", mundo["j_a0"]).status_code == 400
        assert post(del_cli, f"/api/delegado/evento/{eid}/anular").status_code == 403
        assert iniciar(del_cli, mundo).status_code == 400
        assert finalizar(del_cli, mundo).status_code == 400

    def test_partido_cargado_por_el_admin_no_se_pisa(self, app, admin, mundo):
        r = admin.post("/api/guardar_primera", json={
            "partido_id": mundo["p_primera"], "goles_local": 0, "goles_visitante": 0},
            headers={"X-CSRFToken": token_de(admin, "/adminview")})
        assert r.status_code == 200
        assert estado(app, mundo["p_primera"])[0] == "finalizado"  # el admin también deja el estado coherente
        assert iniciar(admin, mundo).status_code == 400

    def test_anular_actualiza_el_marcador(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        r = gol(del_cli, mundo, "local", mundo["j_a0"])
        eid = r.get_json()["partido"]["eventos"][0]["id"]
        r = post(del_cli, f"/api/delegado/evento/{eid}/anular")
        assert r.get_json()["partido"]["local"]["goles"] == 0
        assert post(del_cli, f"/api/delegado/evento/{eid}/anular").status_code == 400  # ya anulado
        with app.app_context():
            e = db.session.get(EventoPartido, eid)
            assert e.anulado and e.anulado_por is not None  # queda rastro

    def test_deshacer_inicio_solo_sin_goles(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        assert post(del_cli, f"/api/delegado/partido/{mundo['p_primera']}/deshacer_inicio").status_code == 200
        assert estado(app, mundo["p_primera"])[0] == "programado"
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", None)
        assert post(del_cli, f"/api/delegado/partido/{mundo['p_primera']}/deshacer_inicio").status_code == 400

    def test_iniciar_dos_veces_no_falla(self, del_cli, mundo):
        assert iniciar(del_cli, mundo).status_code == 200
        assert iniciar(del_cli, mundo).status_code == 200  # otro delegado ya lo había iniciado

    def test_penales_en_playoff(self, app, del_cli, mundo):
        with app.app_context():
            fase = Fase(nombre="Final", orden=3, torneo_id=mundo["torneo"], ida_vuelta=False)
            db.session.add(fase)
            db.session.flush()
            db.session.get(Partido, mundo["p_primera"]).fase_id = fase.id
            db.session.commit()
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"])
        gol(del_cli, mundo, "visitante", mundo["j_b0"])
        r = finalizar(del_cli, mundo)
        assert r.status_code == 400 and r.get_json()["requiere_penales"] is True
        r = finalizar(del_cli, mundo, penales={"local": 3, "visitante": 3})
        assert r.status_code == 400  # los penales no pueden empatar
        r = finalizar(del_cli, mundo, penales={"local": 0, "visitante": 3})  # 0 es un dato válido
        assert r.status_code == 200, r.get_json()
        with app.app_context():
            p = db.session.get(Partido, mundo["p_primera"])
            assert (p.penales_local, p.penales_visitante, p.definido_por_penales) == (0, 3, True)


class TestEnVivoPublico:
    def test_lista_solo_los_partidos_en_juego(self, app, del_cli, mundo):
        c = app.test_client()
        assert c.get("/api/en_vivo").get_json() == {"partidos": []}
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"])
        gc(del_cli, mundo, "local", None)
        datos = c.get("/api/en_vivo").get_json()["partidos"]
        assert len(datos) == 1
        p = datos[0]
        assert p["local"]["goles"] == 1 and p["visitante"]["goles"] == 1
        assert p["goles_local"] == [f"A{mundo['j_a0']}"]
        assert p["goles_visitante"] == ["En contra"]
        assert "no-store" in c.get("/api/en_vivo").headers["Cache-Control"]

    def test_al_finalizar_queda_como_finalizado_con_resultado_y_goleadores(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"])
        gol(del_cli, mundo, "local", mundo["j_a0"])
        gc(del_cli, mundo, "visitante", None)
        assert finalizar(del_cli, mundo).status_code == 200
        datos = app.test_client().get("/api/en_vivo").get_json()["partidos"]
        assert len(datos) == 1
        p = datos[0]
        assert p["estado"] == "finalizado" and "penales" not in p
        assert (p["local"]["goles"], p["visitante"]["goles"]) == (3, 0)  # el gol en contra suma al rival
        assert p["goles_local"] == [f"A{mundo['j_a0']}"] * 2 + ["En contra"]
        assert p["goles_visitante"] == []

    def test_finalizado_muestra_penales(self, app, del_cli, mundo):
        with app.app_context():
            fase = Fase(nombre="Final", orden=3, torneo_id=mundo["torneo"], ida_vuelta=False)
            db.session.add(fase)
            db.session.flush()
            db.session.get(Partido, mundo["p_primera"]).fase_id = fase.id
            db.session.commit()
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"])
        gol(del_cli, mundo, "visitante", mundo["j_b0"])
        assert finalizar(del_cli, mundo, penales={"local": 4, "visitante": 3}).status_code == 200
        p = app.test_client().get("/api/en_vivo").get_json()["partidos"][0]
        assert p["penales"] == {"local": 4, "visitante": 3}

    def test_se_va_a_los_30_minutos(self, app, del_cli, mundo):
        import datetime as dt
        iniciar(del_cli, mundo)
        finalizar(del_cli, mundo)
        c = app.test_client()
        with app.app_context():
            p = db.session.get(Partido, mundo["p_primera"])
            p.fin_real = dt.datetime.utcnow() - dt.timedelta(minutes=29)
            db.session.commit()
        assert len(c.get("/api/en_vivo").get_json()["partidos"]) == 1
        with app.app_context():
            p = db.session.get(Partido, mundo["p_primera"])
            p.fin_real = dt.datetime.utcnow() - dt.timedelta(minutes=31)
            db.session.commit()
        assert c.get("/api/en_vivo").get_json()["partidos"] == []

    def test_cargado_por_el_admin_no_aparece(self, app, mundo):
        with app.app_context():
            p = db.session.get(Partido, mundo["p_primera"])
            p.jugado = True
            p.goles_local = 1
            db.session.commit()
        assert app.test_client().get("/api/en_vivo").get_json()["partidos"] == []

    def test_en_juego_va_antes_que_finalizado(self, app, del_cli, mundo):
        iniciar(del_cli, mundo, "primera")
        iniciar(del_cli, mundo, "reserva")
        finalizar(del_cli, mundo, "primera")
        estados = [x["estado"] for x in app.test_client().get("/api/en_vivo").get_json()["partidos"]]
        assert estados == ["en_juego", "finalizado"]

    def test_no_expone_datos_del_delegado(self, app, del_cli, mundo):
        iniciar(del_cli, mundo)
        gol(del_cli, mundo, "local", mundo["j_a0"])
        crudo = app.test_client().get("/api/en_vivo").get_data(as_text=True)
        assert "del@test.local" not in crudo and "creado_por" not in crudo and "token" not in crudo


class TestAltaDeDelegados:
    def _alta(self, admin, club, email="nuevo@test.local", nombre="Nuevo Delegado"):
        return admin.post("/crear_delegado", data={
            "nombre_completo": nombre, "email": email, "club_id": club,
            "csrf_token": token_de(admin, "/crear_delegado")})

    def test_solo_el_admin_ve_la_pantalla(self, app, del_cli, periodista, cliente):
        assert del_cli.get("/crear_delegado").status_code == 302
        assert periodista.get("/crear_delegado").status_code == 302
        assert cliente.get("/crear_delegado").status_code == 302

    def test_alta_muestra_la_clave_una_vez_y_puede_entrar(self, app, admin, mundo):
        import re
        r = self._alta(admin, mundo["a"])
        html = r.get_data(as_text=True)
        assert r.status_code == 200 and "Contraseña temporal" in html
        clave = re.search(r'class="de-clave">([^<]+)<', html).group(1)
        with app.app_context():
            from app.models.models import Usuario
            u = Usuario.query.filter_by(email="nuevo@test.local").one()
            assert u.rol == "delegado" and u.club_id == mundo["a"] and u.debe_cambiar_password
            assert u.contraseña != clave  # se guarda el hash, no la clave
        assert "Contraseña temporal" not in admin.get("/crear_delegado").get_data(as_text=True)

        c = app.test_client()
        r = c.post("/login", data={"email": "nuevo@test.local", "password": clave, "csrf_token": token_de(c, "/login")})
        assert r.status_code == 302 and r.headers["Location"].endswith("/delegado")
        # Cuenta con clave temporal: lo único que puede hacer es cambiarla.
        assert c.get("/delegado").status_code == 302 and "/cambiar_password" in c.get("/delegado").headers["Location"]

    def test_valida_email_y_club(self, app, admin, mundo):
        assert "email válido" in avisos(self._alta(admin, mundo["a"], email="malo"))
        assert "Elegí el club" in avisos(self._alta(admin, ""))
        assert "Elegí el club" in avisos(self._alta(admin, "9999"))
        assert "Delegado creado" in avisos(self._alta(admin, mundo["a"]))
        assert "ya está registrado" in avisos(self._alta(admin, mundo["b"]))

    def test_baja_y_nueva_clave(self, app, admin, mundo):
        self._alta(admin, mundo["a"])
        with app.app_context():
            from app.models.models import Usuario
            uid = Usuario.query.filter_by(email="nuevo@test.local").one().id_usuario
        tk = lambda: token_de(admin, "/crear_delegado")  # noqa: E731
        r = admin.post(f"/delegados/{uid}/clave", data={"csrf_token": tk()})
        assert "Contraseña temporal" in r.get_data(as_text=True)
        admin.post(f"/delegados/{uid}/baja", data={"csrf_token": tk()})
        with app.app_context():
            assert Usuario_activo(uid) is False
        admin.post(f"/delegados/{uid}/alta", data={"csrf_token": tk()})
        with app.app_context():
            assert Usuario_activo(uid) is True

    def test_no_se_opera_sobre_otros_roles(self, app, admin, periodista):
        with app.app_context():
            from app.models.models import Usuario
            pid = Usuario.query.filter_by(email="per@test.local").one().id_usuario
        r = admin.post(f"/delegados/{pid}/baja", data={"csrf_token": token_de(admin, "/crear_delegado")})
        assert r.status_code == 404


def Usuario_activo(uid):
    from app.models.models import Usuario
    return db.session.get(Usuario, uid).activo


def avisos(respuesta):
    """Texto de los avisos flash de una pantalla admin (van como JSON dentro de la página)."""
    import json
    import re
    m = re.search(r'id="ad-flashes">(.*?)</script>', respuesta.get_data(as_text=True), re.S)
    return " ".join(texto for _cat, texto in json.loads(m.group(1))) if m else ""


class TestPanelDeCruces:
    def test_un_cruce_junta_primera_y_reserva(self, del_cli, mundo):
        html = del_cli.get("/delegado").get_data(as_text=True)
        assert html.count('class="ad-card dg-cruce"') == 1  # Primera + Reserva = una sola tarjeta
        assert "Primera" in html and "Reserva" in html
        assert "Quinta" not in html  # inferiores no se cargan en vivo
        assert "Club A" in html and "Club B" in html

    def test_la_tarjeta_abre_el_partido_sin_empezar(self, del_cli, mundo):
        html = del_cli.get("/delegado").get_data(as_text=True)
        assert f"/delegado/partido/{mundo['p_primera']}" in html  # sin nada en juego: el primero sin terminar
        assert "Próximos cruces" in html and "Fecha 1" in html

    def test_cruce_en_juego_se_retoma_solo(self, del_cli, mundo):
        iniciar(del_cli, mundo, "reserva")
        r = del_cli.get("/delegado")
        assert r.status_code == 302 and r.headers["Location"].endswith(f"/delegado/partido/{mundo['p_reserva']}")
        # Con ?lista=1 se ve la lista igual (es lo que usa el botón "← Cruces").
        html = del_cli.get("/delegado?lista=1").get_data(as_text=True)
        assert "En juego ahora" in html and f"/delegado/partido/{mundo['p_reserva']}" in html

    def test_cruce_terminado_va_a_ya_jugados(self, del_cli, mundo):
        for cat in ("primera", "reserva"):
            iniciar(del_cli, mundo, cat)
            finalizar(del_cli, mundo, cat)
        html = del_cli.get("/delegado").get_data(as_text=True)
        assert "Ya jugados" in html and "En juego ahora" not in html
        assert "No quedan cruces por jugar" in html

    def test_las_jornadas_siguientes_van_aparte_y_en_orden(self, app, del_cli, mundo):
        with app.app_context():
            for jornada in (3, 2):
                for cat in ("primera", "reserva"):
                    db.session.add(Partido(jornada=jornada, categoria=cat, equipo_local_id=mundo[f"b_{cat}"],
                                           equipo_visitante_id=mundo[f"a_{cat}"], torneo_id=mundo["torneo"], jugado=False))
            db.session.commit()
        html = del_cli.get("/delegado").get_data(as_text=True)
        assert "Más adelante" in html
        assert html.index("Fecha 1") < html.index("Fecha 2") < html.index("Fecha 3")
        assert html.count('class="ad-card dg-cruce"') == 3  # uno por jornada (Primera + Reserva juntas)

    def test_las_pestanas_enlazan_los_partidos_del_cruce(self, del_cli, mundo):
        html = del_cli.get(f"/delegado/partido/{mundo['p_primera']}").get_data(as_text=True)
        assert 'aria-label="Categorías del cruce"' in html
        assert f"/delegado/partido/{mundo['p_reserva']}" in html
        assert f"/delegado/partido/{mundo['p_quinta']}" not in html

    def test_partido_que_no_se_carga_en_vivo_vuelve_al_panel(self, del_cli, mundo):
        r = del_cli.get(f"/delegado/partido/{mundo['p_quinta']}")
        assert r.status_code == 302 and r.headers["Location"].endswith("/delegado")

    def test_escapa_nombres_de_clubes(self, app, del_cli, mundo):
        with app.app_context():
            db.session.get(Club, mundo["a"]).nombre = "<script>alert(1)</script>"
            db.session.commit()
        html = del_cli.get("/delegado").get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html


class TestMenus:
    def test_menu_del_delegado(self, del_cli, mundo):
        html = del_cli.get("/delegado").get_data(as_text=True)
        assert "Cruces" in html and "Delegado" in html
        for ajeno in ("Capturas para redes", "Temporadas y torneos", "Importar Excel", "/cargar_clubes"):
            assert ajeno not in html  # nada del menú del admin

    def test_menu_del_admin_tiene_carga_en_vivo(self, admin):
        html = admin.get("/adminview").get_data(as_text=True)
        assert "Carga en vivo" in html and "/delegado" in html

    def test_menu_del_periodista_no_cambia(self, periodista):
        html = periodista.get("/panel_periodista").get_data(as_text=True)
        assert "Carga en vivo" not in html and "Periodista" in html

    def test_el_delegado_ve_el_sitio_publico_con_su_enlace(self, del_cli, mundo):
        r = del_cli.get("/")
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert "Panel delegado" in html and 'href="/delegado"' in html

    def test_visitante_y_usuario_no_ven_el_enlace(self, app, cliente):
        assert "Panel delegado" not in cliente.get("/").get_data(as_text=True)

    def test_los_8_temas_tienen_el_enlace(self):
        import pathlib
        temas = pathlib.Path(__file__).resolve().parent.parent / "app" / "themes"
        carpetas = [t for t in temas.iterdir() if (t / "templates" / "base.html").exists()]
        assert len(carpetas) == 8
        for t in carpetas:
            assert "delegado.panel" in (t / "templates" / "base.html").read_text(encoding="utf-8"), t.name


def test_el_js_del_delegado_tiene_sintaxis_valida():
    """Un error de sintaxis en delegado.js deja la pantalla en 'Cargando…' sin que falle ningún otro test."""
    import pathlib
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node no está instalado")
    js = pathlib.Path(__file__).resolve().parent.parent / "app" / "static" / "delegado" / "delegado.js"
    r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
