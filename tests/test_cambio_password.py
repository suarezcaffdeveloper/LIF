"""Cambio de contraseña obligatorio del periodista (clave temporal enviada por mail)."""
import pytest

from app.database.db import db
from app.models.models import Usuario
from app.routes import cuenta as c
from conftest import token_de

TEMP = "clave-temporal-1"
NUEVA = "clave-nueva-segura-9"
RUTA = "/cambiar_password"


@pytest.fixture(autouse=True)
def limpiar_limitador():
    from app.routes import views as v
    c._FALLOS_CLAVE_ACTUAL.reiniciar()
    v._REGISTROS_POR_IP.reiniciar()  # otras suites agotan los 10 registros/hora por IP
    yield


def crear(app, email, rol="periodista", debe=True, clave=TEMP):
    with app.app_context():
        u = Usuario(nombre_completo=email, email=email, rol=rol, debe_cambiar_password=debe)
        u.set_password(clave)
        db.session.add(u)
        db.session.commit()


def entrar(app, email, clave=TEMP):
    cl = app.test_client()
    r = cl.post("/login", data={"email": email, "password": clave, "csrf_token": token_de(cl)})
    assert r.status_code == 302, "no pudo iniciar sesión"
    return cl


def cambiar(cl, actual=TEMP, nueva=NUEVA, confirmar=None, **extra):
    d = {"csrf_token": token_de(cl, RUTA), "password_actual": actual, "password_nueva": nueva,
         "password_confirmar": nueva if confirmar is None else confirmar}
    d.update(extra)
    return cl.post(RUTA, data=d)


def usuario(app, email):
    with app.app_context():
        u = Usuario.query.filter_by(email=email).one()
        return u.debe_cambiar_password, u


@pytest.fixture
def periodista_nuevo(app):
    crear(app, "nuevo@test.local")
    return entrar(app, "nuevo@test.local")


class TestAltaMarcaLaCuenta:
    def test_el_admin_crea_al_periodista_con_la_marca(self, app, admin, monkeypatch):
        monkeypatch.setattr("app.utils.email_utils.enviar_mail_periodista", lambda *a: None)
        r = admin.post("/crear_periodista", data={
            "csrf_token": token_de(admin, "/crear_periodista"), "nombre_completo": "Pepe",
            "email": "pepe@test.local", "email_confirm": "pepe@test.local"})
        assert r.status_code == 302
        with app.app_context():
            assert Usuario.query.filter_by(email="pepe@test.local").one().debe_cambiar_password is True

    def test_cuentas_normales_no_quedan_marcadas(self, app, cliente):
        cliente.post("/register", data={"nombre": "Ana", "email": "ana@test.local", "password": "12345678",
                                        "verifypassword": "12345678", "csrf_token": token_de(cliente, "/register")})
        with app.app_context():
            assert Usuario.query.filter_by(email="ana@test.local").one().debe_cambiar_password is False


class TestBloqueoHastaCambiar:
    @pytest.mark.parametrize("ruta", [
        "/panel_periodista", "/dashboard", "/cargar_noticia", "/cargar_video", "/", "/noticias",
    ])
    def test_redirige_a_cambiar_password(self, periodista_nuevo, ruta):
        r = periodista_nuevo.get(ruta)
        assert r.status_code == 302 and r.headers["Location"].endswith(RUTA), ruta

    def test_el_post_a_otras_rutas_tambien_se_frena(self, periodista_nuevo):
        r = periodista_nuevo.post("/cargar_noticia", data={"csrf_token": token_de(periodista_nuevo, RUTA),
                                                           "titulo": "x", "contenido": "y"})
        assert r.status_code == 302 and r.headers["Location"].endswith(RUTA)

    def test_api_y_ajax_reciben_json_403(self, periodista_nuevo):
        tk = {"X-CSRFToken": token_de(periodista_nuevo, RUTA)}
        r = periodista_nuevo.post("/api/guardar_primera", json={}, headers=tk)
        assert r.status_code == 403 and "contraseña" in r.get_json()["error"]
        r = periodista_nuevo.get("/cargar_noticia", headers={"X-Requested-With": "XMLHttpRequest"})
        assert r.status_code == 403

    def test_la_pantalla_de_cambio_y_logout_si_se_pueden_usar(self, periodista_nuevo):
        r = periodista_nuevo.get(RUTA)
        assert r.status_code == 200 and "Contraseña temporal" in r.get_data(as_text=True)
        r = periodista_nuevo.post("/logout", data={"csrf_token": token_de(periodista_nuevo, RUTA)})
        assert r.status_code == 302 and "login" in r.headers["Location"].lower()

    def test_los_estaticos_no_se_bloquean(self, periodista_nuevo):
        r = periodista_nuevo.get("/static/admin/admin.js")
        assert r.status_code == 200

    def test_sin_la_marca_no_se_bloquea_nada(self, app):
        crear(app, "ok@test.local", debe=False)
        cl = entrar(app, "ok@test.local")
        assert cl.get("/panel_periodista").status_code == 200
        assert cl.get("/cargar_noticia").status_code == 200

    def test_admin_y_usuario_comun_no_se_ven_afectados(self, app, admin):
        assert admin.get("/adminview").status_code == 200
        crear(app, "u@test.local", rol="usuario", debe=False)
        assert entrar(app, "u@test.local").get("/").status_code == 200

    def test_la_marca_vale_para_cualquier_rol(self, app):
        crear(app, "adm@test.local", rol="administrador", debe=True)
        cl = entrar(app, "adm@test.local")
        r = cl.get("/adminview")
        assert r.status_code == 302 and r.headers["Location"].endswith(RUTA)

    def test_anonimo_va_al_login(self, cliente):
        r = cliente.get(RUTA)
        assert r.status_code == 302 and "login" in r.headers["Location"].lower()


class TestCambio:
    def test_cambio_correcto_libera_la_cuenta(self, app, periodista_nuevo):
        r = cambiar(periodista_nuevo)
        assert r.status_code == 302 and "panel_periodista" in r.headers["Location"]
        debe, u = usuario(app, "nuevo@test.local")
        assert debe is False
        with app.app_context():
            u = Usuario.query.filter_by(email="nuevo@test.local").one()
            assert u.check_password(NUEVA) and not u.check_password(TEMP)
        assert periodista_nuevo.get("/panel_periodista").status_code == 200
        assert periodista_nuevo.get("/cargar_noticia").status_code == 200

    def test_la_clave_vieja_deja_de_servir_y_la_nueva_sirve(self, app, periodista_nuevo):
        cambiar(periodista_nuevo)
        otro = app.test_client()
        r = otro.post("/login", data={"email": "nuevo@test.local", "password": TEMP, "csrf_token": token_de(otro)})
        assert r.status_code == 302 and "login" in r.headers["Location"].lower()
        entrar(app, "nuevo@test.local", NUEVA)

    def test_despues_de_cambiar_ya_no_pide_cambiarla_otra_vez(self, app, periodista_nuevo):
        cambiar(periodista_nuevo)
        cl = entrar(app, "nuevo@test.local", NUEVA)
        assert cl.get("/panel_periodista").status_code == 200

    @pytest.mark.parametrize("cambio", [
        {"actual": "incorrecta"}, {"actual": ""},
        {"nueva": "corta", "confirmar": "corta"},
        {"nueva": "x" * 129, "confirmar": "x" * 129},
        {"nueva": "", "confirmar": ""},
        {"confirmar": "otra-distinta-1"},
        {"nueva": TEMP, "confirmar": TEMP},   # igual a la actual
    ])
    def test_datos_invalidos_no_cambian_nada(self, app, periodista_nuevo, cambio):
        r = cambiar(periodista_nuevo, **cambio)
        assert r.status_code == 200
        debe, _ = usuario(app, "nuevo@test.local")
        assert debe is True
        with app.app_context():
            assert Usuario.query.filter_by(email="nuevo@test.local").one().check_password(TEMP)

    def test_campos_ausentes_no_dan_500(self, periodista_nuevo):
        r = periodista_nuevo.post(RUTA, data={"csrf_token": token_de(periodista_nuevo, RUTA)})
        assert r.status_code == 200

    def test_exige_token_csrf(self, periodista_nuevo):
        r = periodista_nuevo.post(RUTA, data={"password_actual": TEMP, "password_nueva": NUEVA,
                                              "password_confirmar": NUEVA})
        assert r.status_code == 403

    def test_cinco_fallos_bloquean_incluso_con_la_clave_correcta(self, app, periodista_nuevo):
        for _ in range(5):
            cambiar(periodista_nuevo, actual="incorrecta")
        r = cambiar(periodista_nuevo)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
        assert usuario(app, "nuevo@test.local")[0] is True

    def test_el_bloqueo_es_por_usuario(self, app, periodista_nuevo):
        for _ in range(5):
            cambiar(periodista_nuevo, actual="incorrecta")
        crear(app, "otro@test.local")
        otro = entrar(app, "otro@test.local")
        assert cambiar(otro).status_code == 302

    def test_falla_la_base_no_filtra_detalles(self, periodista_nuevo, monkeypatch):
        monkeypatch.setattr(c.db.session, "commit", lambda: (_ for _ in ()).throw(RuntimeError("SECRETO-BD")))
        r = cambiar(periodista_nuevo)
        assert r.status_code == 200 and "SECRETO-BD" not in r.get_data(as_text=True)

    def test_la_contrasena_no_se_guarda_en_claro_ni_se_muestra(self, app, periodista_nuevo):
        r = cambiar(periodista_nuevo)
        _, u = usuario(app, "nuevo@test.local")
        assert NUEVA not in (u.contraseña or "")
        assert NUEVA not in r.get_data(as_text=True)

    def test_cambio_voluntario_de_un_usuario_sin_marca(self, app):
        crear(app, "libre@test.local", debe=False)
        cl = entrar(app, "libre@test.local")
        assert cl.get(RUTA).status_code == 200
        r = cambiar(cl)
        assert r.status_code == 302
        assert "Contraseña actual" in cl.get(RUTA).get_data(as_text=True)
