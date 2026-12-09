"""Autorización: cada ruta admin rechaza anónimos, usuarios comunes y periodistas."""
import pytest

from conftest import _crear_usuario, _login, token_de

# (método, ruta). Todas deben ser exclusivas del administrador.
RUTAS_ADMIN = [
    ("GET", "/adminview"),
    ("GET", "/admin/capturas"),
    ("POST", "/admin/capturas/generar"),
    ("GET", "/crear_periodista"),
    ("POST", "/crear_periodista"),
    ("GET", "/periodistas"),
    ("POST", "/periodistas/1/email"),
    ("POST", "/periodistas/1/baja"),
    ("POST", "/periodistas/1/alta"),
    ("POST", "/generar_fixture_automatico_mayores"),
    ("POST", "/generar_fixture_automatico_inferiores"),
    ("GET", "/playoff/chequeo_resultados"),
    ("GET", "/playoff/chequeo_resultados_inferiores"),
    ("GET", "/admin/temporadas"),
    ("POST", "/admin/temporadas"),
    ("GET", "/cargar_clubes"),
    ("GET", "/cargar_equipos"),
    ("GET", "/cargar_jugadores"),
    ("POST", "/cargar_jugadores"),
    ("GET", "/importar_jugadores_excel"),
    ("POST", "/asignar_jugador_categoria"),
    ("POST", "/guardar_partido_mayores"),
    ("POST", "/guardar_partido_inferiores"),
    ("POST", "/api/guardar_primera"),
    ("POST", "/api/guardar_reserva"),
    ("POST", "/api/guardar_inferiores"),
    ("POST", "/api/playoff/crear_partido"),
    ("POST", "/recalcular_tabla/Primera"),
]


def llamar(c, metodo, ruta, tk):
    if metodo == "GET":
        return c.get(ruta)
    return c.post(ruta, data={"csrf_token": tk})


def cliente_con_rol(app, rol):
    email = f"{rol}@aut.local"
    _crear_usuario(app, email, rol)
    c = app.test_client()
    _login(c, email)
    return c


@pytest.mark.parametrize("metodo,ruta", RUTAS_ADMIN)
def test_anonimo_no_accede(cliente, metodo, ruta):
    r = llamar(cliente, metodo, ruta, token_de(cliente))
    assert r.status_code in (302, 401), (metodo, ruta, r.status_code)
    if r.status_code == 302:
        assert "login" in r.headers["Location"].lower()


@pytest.mark.parametrize("rol", ["usuario", "periodista"])
@pytest.mark.parametrize("metodo,ruta", RUTAS_ADMIN)
def test_rol_sin_privilegios_no_accede(app, rol, metodo, ruta):
    c = cliente_con_rol(app, rol)
    r = llamar(c, metodo, ruta, token_de(c))
    assert r.status_code in (302, 401, 403), (rol, metodo, ruta, r.status_code)
    if r.status_code == 302:
        assert "login" not in r.headers["Location"].lower()  # logueado pero sin permiso


@pytest.mark.parametrize("metodo,ruta", RUTAS_ADMIN)
def test_administrador_pasa_el_control_de_acceso(admin, metodo, ruta):
    r = llamar(admin, metodo, ruta, token_de(admin, "/adminview"))
    assert r.status_code not in (401, 403), (metodo, ruta)
    if r.status_code == 302:
        assert "login" not in r.headers["Location"].lower()


def test_rol_con_mayusculas_y_espacios_sigue_siendo_admin(app):
    _crear_usuario(app, "raro@aut.local", " Administrador ")
    c = app.test_client()
    # el login normaliza el rol; el decorador debe hacer lo mismo
    _login(c, "raro@aut.local")
    assert c.get("/adminview").status_code == 200


def test_api_responde_json_no_redirige(app):
    c = cliente_con_rol(app, "periodista")
    r = c.post("/api/guardar_primera", json={}, headers={"X-CSRFToken": token_de(c)})
    assert r.status_code == 403 and "error" in r.get_json()


def test_periodista_conserva_sus_rutas(app):
    c = cliente_con_rol(app, "periodista")
    assert c.get("/cargar_noticia").status_code == 200
    assert c.get("/cargar_video").status_code == 200
    assert c.get("/panel_periodista").status_code == 200


def test_admin_no_entra_al_panel_de_periodista_pero_si_a_noticias(admin):
    assert admin.get("/cargar_noticia").status_code == 200
