"""Seguridad transversal: CSRF global, cabeceras, cookies y límite de tamaño."""
import io
import os
import subprocess
import sys

import pytest

from conftest import token_de

# Todas las rutas admin que cambian estado. Sin token deben rechazarse con 403
# (el CSRF se evalúa antes que la autenticación).
RUTAS_POST = [
    "/login",
    "/register",
    "/admin/temporadas",
    "/admin/activar_temporada/1",
    "/admin/activar_torneo/1",
    "/cargar_clubes",
    "/clubes/1/editar",
    "/clubes/1/baja",
    "/clubes/1/alta",
    "/cargar_equipos",
    "/equipos/1/baja",
    "/equipos/1/alta",
    "/cargar_jugadores",
    "/importar_jugadores_excel",
    "/asignar_jugador_categoria",
    "/guardar_partido_mayores",
    "/guardar_partido_inferiores",
    "/generar_fixture_automatico_mayores",
    "/generar_fixture_automatico_inferiores",
    "/api/guardar_primera",
    "/api/guardar_reserva",
    "/api/guardar_inferiores",
    "/get_partidos_cruce_inferiores",
    "/api/playoff/crear_partido",
    "/crear_periodista",
    "/admin/capturas/generar",
    "/cargar_video",
    "/cargar_noticia",
    "/recalcular_tabla/Primera",
    "/logout",
    "/cambiar_password",
]


class TestCSRFGlobal:
    @pytest.mark.parametrize("ruta", RUTAS_POST)
    def test_post_sin_token_es_rechazado(self, admin, ruta):
        assert admin.post(ruta, data={}).status_code == 403, ruta

    @pytest.mark.parametrize("ruta", RUTAS_POST)
    def test_post_con_token_falso_es_rechazado(self, admin, ruta):
        assert admin.post(ruta, data={"csrf_token": "falso"}).status_code == 403, ruta

    def test_json_sin_token_responde_json(self, admin):
        r = admin.post("/api/guardar_primera", json={})
        assert r.status_code == 403
        assert "error" in r.get_json()

    def test_cabecera_x_csrftoken_es_aceptada(self, admin):
        tk = token_de(admin, "/cargar_clubes")
        r = admin.post("/api/guardar_primera", json={}, headers={"X-CSRFToken": tk})
        assert r.status_code != 403

    def test_token_de_otra_sesion_no_sirve(self, app, admin):
        ajeno = token_de(app.test_client())
        assert admin.post("/clubes/1/baja", data={"csrf_token": ajeno}).status_code == 403

    def test_get_no_requiere_token(self, cliente):
        assert cliente.get("/login").status_code == 200

    def test_login_y_registro_traen_token(self, cliente):
        assert 'name="csrf_token"' in cliente.get("/login").get_data(as_text=True)
        assert 'name="csrf_token"' in cliente.get("/register").get_data(as_text=True)

    @pytest.mark.parametrize("ruta", [
        "/admin/temporadas", "/cargar_jugadores", "/importar_jugadores_excel",
        "/cargar_noticia", "/cargar_video", "/crear_periodista", "/cargar_clubes",
        "/cargar_equipos", "/asignar_jugador_categoria", "/admin/capturas",
    ])
    def test_paginas_admin_traen_token_en_formularios(self, admin, ruta):
        html = admin.get(ruta).get_data(as_text=True)
        assert 'name="csrf_token"' in html or 'name="csrf-token"' in html, ruta

    @pytest.mark.parametrize("ruta", [
        "/cargar_fixture_mayores", "/cargar_fixture_inferiores",
        "/cargar_estadisticas_mayores", "/cargar_estadisticas_inferiores",
        "/cargar_partidos_playoff",
    ])
    def test_paginas_con_fetch_traen_meta_token(self, admin, ruta):
        r = admin.get(ruta)
        if r.status_code == 200:
            assert 'name="csrf-token"' in r.get_data(as_text=True), ruta


class TestCabeceras:
    def test_cabeceras_basicas(self, cliente):
        h = cliente.get("/login").headers
        assert h["X-Content-Type-Options"] == "nosniff"
        assert h["Referrer-Policy"]
        assert "frame-ancestors" in h["Content-Security-Policy"]
        assert h["X-Frame-Options"] == "SAMEORIGIN"

    def test_cookie_de_sesion_httponly_y_samesite(self, cliente):
        cookie = cliente.get("/login").headers.get("Set-Cookie", "")
        assert "HttpOnly" in cookie
        assert "SameSite=Lax" in cookie


class TestTamano:
    def test_cuerpo_enorme_da_413(self, app, admin):
        tk = token_de(admin, "/importar_jugadores_excel")
        grande = io.BytesIO(b"0" * (app.config["MAX_CONTENT_LENGTH"] + 1024))
        r = admin.post(
            "/importar_jugadores_excel",
            data={"csrf_token": tk, "archivo": (grande, "x.csv")},
            content_type="multipart/form-data",
        )
        assert r.status_code == 413


class TestSecretKey:
    def _arrancar(self, valor):
        env = dict(os.environ, DATABASE_URL="sqlite://", DEMO_DATABASE_URL="sqlite://")
        env.pop("SECRET_KEY", None)
        if valor is not None:
            env["SECRET_KEY"] = valor
        return subprocess.run(
            [sys.executable, "-c", "import app"], env=env, capture_output=True, text=True,
            cwd=os.path.dirname(os.path.dirname(__file__)),
        )

    @pytest.mark.parametrize("valor", ["", "   ", "dev-secret"])
    def test_sin_secret_key_segura_no_arranca(self, valor):
        r = self._arrancar(valor)
        assert r.returncode != 0
        assert "SECRET_KEY" in r.stderr
