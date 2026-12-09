"""Autenticación: mensajes genéricos, límite de intentos, sesión nueva, logout y registro."""
import pytest

from app.database.db import db
from app.models.models import Usuario
from app.routes import views as v
from conftest import _crear_usuario, token_de


@pytest.fixture(autouse=True)
def limpiar_limitadores():
    for lim in (v._LOGIN_POR_PAR, v._LOGIN_POR_IP, v._LOGIN_POR_EMAIL, v._REGISTROS_POR_IP):
        lim.reiniciar()
    yield


def intentar(c, email, password):
    return c.post("/login", data={"email": email, "password": password, "csrf_token": token_de(c)},
                  follow_redirects=True)


class TestLoginGenerico:
    def test_mismo_mensaje_email_inexistente_y_clave_mala(self, app, cliente):
        _crear_usuario(app, "a@test.local", "usuario")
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
        _crear_usuario(app, "b@test.local", "usuario")
        for _ in range(5):
            intentar(cliente, "b@test.local", "mala")
        r = cliente.post("/login", data={"email": "b@test.local", "password": "clave-segura-123",
                                         "csrf_token": token_de(cliente)})
        assert r.status_code == 429
        assert int(r.headers["Retry-After"]) > 0

    def test_bloqueo_no_deja_entrar_ni_con_clave_correcta(self, app, cliente):
        _crear_usuario(app, "c@test.local", "usuario")
        for _ in range(5):
            intentar(cliente, "c@test.local", "mala")
        cliente.post("/login", data={"email": "c@test.local", "password": "clave-segura-123",
                                     "csrf_token": token_de(cliente)})
        assert cliente.get("/dashboard").status_code == 302  # sigue sin sesión

    def test_acierto_reinicia_el_contador(self, app, cliente):
        _crear_usuario(app, "d@test.local", "usuario")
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
        _crear_usuario(app, "e@test.local", "usuario")
        for _ in range(5):
            intentar(cliente, "e@test.local", "mala")
        otra = app.test_client()
        r = otra.post("/login", data={"email": "e@test.local", "password": "clave-segura-123",
                                      "csrf_token": token_de(otra)},
                      environ_overrides={"REMOTE_ADDR": "10.9.9.9"})
        assert r.status_code == 302


class TestSesion:
    def test_login_descarta_datos_previos_de_sesion(self, app, cliente):
        _crear_usuario(app, "f@test.local", "usuario")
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


class TestRegistro:
    def datos(self, c, **extra):
        d = {"nombre": "Ana", "email": "ana@test.local", "password": "12345678",
             "verifypassword": "12345678", "csrf_token": token_de(c, "/register")}
        d.update(extra)
        return d

    def test_registro_valido_crea_usuario_con_rol_usuario(self, app, cliente):
        r = cliente.post("/register", data=self.datos(cliente))
        assert r.status_code == 302
        with app.app_context():
            assert Usuario.query.filter_by(email="ana@test.local").one().rol == "usuario"

    def test_no_se_puede_elegir_rol(self, app, cliente):
        cliente.post("/register", data=self.datos(cliente, rol="administrador"))
        with app.app_context():
            assert Usuario.query.filter_by(email="ana@test.local").one().rol == "usuario"

    @pytest.mark.parametrize("campo,valor", [
        ("email", "no-es-email"), ("email", "a@b"), ("email", "a b@c.com"),
        ("email", "x" * 200 + "@test.local"), ("nombre", ""), ("nombre", "   "),
        ("nombre", "n" * 121), ("password", "corta"), ("password", "p" * 129),
    ])
    def test_datos_invalidos_no_crean_usuario(self, app, cliente, campo, valor):
        d = self.datos(cliente, **{campo: valor})
        if campo == "password":
            d["verifypassword"] = valor
        r = cliente.post("/register", data=d)
        assert r.status_code == 200
        with app.app_context():
            assert Usuario.query.count() == 0

    def test_campos_ausentes_no_dan_500(self, cliente):
        r = cliente.post("/register", data={"csrf_token": token_de(cliente, "/register")})
        assert r.status_code == 200

    def test_limite_de_registros_por_ip(self, cliente):
        for i in range(10):
            cliente.post("/register", data=self.datos(cliente, email=f"u{i}@test.local"))
        r = cliente.post("/register", data=self.datos(cliente, email="u99@test.local"))
        assert r.status_code == 429
