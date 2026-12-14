"""Autenticación: mensajes genéricos, límite de intentos, sesión nueva, logout y sin registro público."""
import pytest

from app.database.db import db
from app.models.models import Usuario
from app.routes import views as v
from conftest import _crear_usuario, token_de


@pytest.fixture(autouse=True)
def limpiar_limitadores():
    for lim in (v._LOGIN_POR_PAR, v._LOGIN_POR_IP, v._LOGIN_POR_EMAIL):
        lim.reiniciar()
    yield


def intentar(c, email, password):
    return c.post("/login", data={"email": email, "password": password, "csrf_token": token_de(c)},
                  follow_redirects=True)


class TestLoginGenerico:
    def test_mismo_mensaje_email_inexistente_y_clave_mala(self, app, cliente):
        _crear_usuario(app, "a@test.local", "periodista")
        r1 = intentar(cliente, "nadie@test.local", "x").get_data(as_text=True)
        r2 = intentar(cliente, "a@test.local", "mala").get_data(as_text=True)
        assert v.MENSAJE_LOGIN in r1 and v.MENSAJE_LOGIN in r2
        assert "no está registrado" not in r1 and "incorrecta" not in r2

    def test_campos_vacios_no_rompen(self, cliente):
        r = cliente.post("/login", data={"csrf_token": token_de(cliente)}, follow_redirects=True)
        assert r.status_code == 200 and v.MENSAJE_LOGIN in r.get_data(as_text=True)

    def test_login_correcto_redirige_por_rol(self, app, cliente):
        _crear_usuario(app, "adm@test.local", "administrador")
        r = cliente.post("/login", data={"email": "adm@test.local", "password": "clave-segura-123",
                                         "csrf_token": token_de(cliente)})
        assert r.status_code == 302 and "/adminview" in r.headers["Location"]


class TestRateLimit:
    def test_cinco_fallos_bloquean_el_sexto(self, app, cliente):
        _crear_usuario(app, "b@test.local", "periodista")
        for _ in range(5):
            intentar(cliente, "b@test.local", "mala")
        r = cliente.post("/login", data={"email": "b@test.local", "password": "clave-segura-123",
                                         "csrf_token": token_de(cliente)})
        assert r.status_code == 429
        assert int(r.headers["Retry-After"]) > 0

    def test_bloqueo_no_deja_entrar_ni_con_clave_correcta(self, app, cliente):
        _crear_usuario(app, "c@test.local", "periodista")
        for _ in range(5):
            intentar(cliente, "c@test.local", "mala")
        cliente.post("/login", data={"email": "c@test.local", "password": "clave-segura-123",
                                     "csrf_token": token_de(cliente)})
        assert cliente.get("/dashboard").status_code == 302  # sigue sin sesión

    def test_acierto_reinicia_el_contador(self, app, cliente):
        _crear_usuario(app, "d@test.local", "periodista")
        for _ in range(4):
            intentar(cliente, "d@test.local", "mala")
        intentar(cliente, "d@test.local", "clave-segura-123")
        cliente.post("/logout", data={"csrf_token": token_de(cliente, "/dashboard")})
        for _ in range(4):
            assert intentar(cliente, "d@test.local", "mala").status_code == 200

    def test_una_ip_con_muchos_emails_se_bloquea(self, cliente):
        for i in range(20):
            intentar(cliente, f"x{i}@test.local", "mala")
        r = cliente.post("/login", data={"email": "otro@test.local", "password": "x",
                                         "csrf_token": token_de(cliente)})
        assert r.status_code == 429

    def test_bloqueo_de_un_par_no_afecta_a_otra_ip(self, app, cliente):
        _crear_usuario(app, "e@test.local", "periodista")
        for _ in range(5):
            intentar(cliente, "e@test.local", "mala")
        otra = app.test_client()
        r = otra.post("/login", data={"email": "e@test.local", "password": "clave-segura-123",
                                      "csrf_token": token_de(otra)},
                      environ_overrides={"REMOTE_ADDR": "10.9.9.9"})
        assert r.status_code == 302


class TestSesion:
    def test_login_descarta_datos_previos_de_sesion(self, app, cliente):
        _crear_usuario(app, "f@test.local", "periodista")
        tk = token_de(cliente)
        with cliente.session_transaction() as s:
            s["dato_previo"] = "fijado"
        cliente.post("/login", data={"email": "f@test.local", "password": "clave-segura-123",
                                     "csrf_token": tk})
        with cliente.session_transaction() as s:
            assert "dato_previo" not in s
            assert "_user_id" in s


class TestLogout:
    def test_get_no_cierra_sesion(self, admin):
        assert admin.get("/logout").status_code == 302
        assert admin.get("/adminview").status_code == 200

    def test_post_sin_token_no_cierra_sesion(self, admin):
        assert admin.post("/logout").status_code == 403
        assert admin.get("/adminview").status_code == 200

    def test_post_con_token_cierra_sesion(self, admin):
        r = admin.post("/logout", data={"csrf_token": token_de(admin, "/adminview")})
        assert r.status_code == 302
        assert admin.get("/adminview").status_code == 302

    def test_la_pagina_trae_el_formulario_de_logout(self, admin):
        html = admin.get("/adminview").get_data(as_text=True)
        assert 'id="form-logout"' in html


def _entrar(c, email):
    return c.post("/login", data={"email": email, "password": "clave-segura-123", "csrf_token": token_de(c)})


class TestSinRegistroPublico:
    def test_register_ya_no_existe(self, cliente):
        assert cliente.get("/register").status_code == 404
        assert cliente.post("/register", data={}).status_code in (400, 404)

    def test_login_no_ofrece_crear_cuenta(self, cliente):
        html = cliente.get("/login").get_data(as_text=True)
        assert "/register" not in html and "Creá una" not in html

    def test_rol_usuario_no_puede_entrar(self, app, cliente):
        _crear_usuario(app, "pub@test.local", "usuario")
        r = _entrar(cliente, "pub@test.local")
        assert r.status_code == 302 and r.headers["Location"].endswith("/login")
        with cliente.session_transaction() as s:
            assert "_user_id" not in s

    @pytest.mark.parametrize("rol", ["administrador", "periodista", "delegado"])
    def test_roles_del_equipo_si_entran(self, app, cliente, rol):
        _crear_usuario(app, f"{rol}@test.local", rol)
        r = _entrar(cliente, f"{rol}@test.local")
        assert r.status_code == 302 and not r.headers["Location"].endswith("/login")
