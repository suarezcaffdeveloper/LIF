"""Alta de periodistas y generación manual de capturas."""
import pytest

from app.models.models import Usuario
from app.routes import views as v
from conftest import _crear_usuario, _login, token_de

RUTA = "/crear_periodista"


@pytest.fixture(autouse=True)
def mails(monkeypatch):
    enviados = []
    monkeypatch.setattr("app.utils.email_utils.enviar_mail_periodista",
                        lambda destino, nombre, clave: enviados.append((destino, nombre, clave)))
    return enviados


def crear(c, **extra):
    d = {"csrf_token": token_de(c, RUTA if "tk" not in extra else "/login"), "nombre_completo": "Pepe Gómez",
         "email": "pepe@test.local", "email_confirm": "pepe@test.local"}
    extra.pop("tk", None)
    d.update(extra)
    return c.post(RUTA, data=d)


def usuarios(app, email=None):
    with app.app_context():
        q = Usuario.query.filter(Usuario.rol == "periodista")
        return q.all()


class TestCrearPeriodista:
    def test_alta_valida(self, app, admin, mails):
        r = crear(admin)
        assert r.status_code == 302
        with app.app_context():
            u = Usuario.query.filter_by(email="pepe@test.local").one()
            assert u.rol == "periodista" and u.nombre_completo == "Pepe Gómez"
            assert u.check_password(mails[0][2])
            assert u.contraseña != mails[0][2] and mails[0][2] not in u.contraseña
        assert len(mails[0][2]) >= 12

    def test_las_claves_generadas_no_se_repiten(self, app, admin, mails):
        crear(admin)
        crear(admin, email="otro@test.local", email_confirm="otro@test.local")
        assert mails[0][2] != mails[1][2]

    def test_el_nuevo_periodista_puede_entrar(self, app, admin, mails):
        crear(admin)
        c = app.test_client()
        r = c.post("/login", data={"email": "pepe@test.local", "password": mails[0][2],
                                   "csrf_token": token_de(c)})
        assert r.status_code == 302 and "panel_periodista" in r.headers["Location"]

    @pytest.mark.parametrize("cambio", [
        {"nombre_completo": ""}, {"nombre_completo": "   "}, {"nombre_completo": "n" * 121},
        {"email": "no-es-email", "email_confirm": "no-es-email"},
        {"email": "a b@c.com", "email_confirm": "a b@c.com"},
        {"email": "x" * 200 + "@t.local", "email_confirm": "x" * 200 + "@t.local"},
        {"email_confirm": "distinto@test.local"}, {"email_confirm": ""},
    ])
    def test_datos_invalidos_no_crean_ni_envian(self, app, admin, mails, cambio):
        r = crear(admin, **cambio)
        assert r.status_code == 200 and usuarios(app) == [] and mails == []

    def test_campos_ausentes_no_dan_500(self, admin):
        assert admin.post(RUTA, data={"csrf_token": token_de(admin, RUTA)}).status_code == 200

    def test_email_repetido_sin_distinguir_mayusculas(self, app, admin, mails):
        crear(admin)
        r = crear(admin, email="PEPE@Test.Local", email_confirm="PEPE@Test.Local")
        assert r.status_code == 200 and len(usuarios(app)) == 1 and len(mails) == 1

    def test_no_pisa_a_un_usuario_existente(self, app, admin, mails):
        _crear_usuario(app, "ya@test.local", "usuario")
        r = crear(admin, email="ya@test.local", email_confirm="ya@test.local")
        assert r.status_code == 200 and mails == []
        with app.app_context():
            assert Usuario.query.filter_by(email="ya@test.local").one().rol == "usuario"

    def test_no_se_puede_elegir_el_rol(self, app, admin):
        crear(admin, rol="administrador")
        with app.app_context():
            assert Usuario.query.filter_by(email="pepe@test.local").one().rol == "periodista"

    def test_html_en_el_nombre_se_escapa(self, admin):
        crear(admin, nombre_completo="<script>alert(1)</script>", email="mal")
        assert "<script>alert(1)</script>" not in admin.get(RUTA).get_data(as_text=True)

    def test_solo_admin(self, app, periodista, cliente):
        antes = len(usuarios(app))  # el fixture `periodista` ya es un periodista
        assert crear(periodista, tk=1).status_code == 302
        assert crear(cliente, tk=1).status_code == 302
        assert len(usuarios(app)) == antes


class TestCapturas:
    RUTA = "/admin/capturas/generar"

    def generar(self, c, **extra):
        d = {"csrf_token": token_de(c, "/admin/capturas"), "bloque": "mayores", "jornada": "1"}
        d.update(extra)
        return c.post(self.RUTA, data=d)

    @pytest.fixture(autouse=True)
    def llamadas(self, monkeypatch):
        llamadas = []
        monkeypatch.setattr(v, "generar_capturas_jornada", lambda **kw: llamadas.append(kw) or ["a"])
        return llamadas

    def test_valida(self, admin, llamadas):
        assert self.generar(admin).status_code == 302
        assert llamadas == [{"bloque": "mayores", "jornada": 1}]

    @pytest.mark.parametrize("cambio", [
        {"bloque": ""}, {"bloque": "gigantes"}, {"bloque": "../etc"}, {"jornada": ""}, {"jornada": "abc"},
        {"jornada": "0"}, {"jornada": "-1"}, {"jornada": "100"}, {"jornada": "1.5"}, {"jornada": "²"},
        {"jornada": "99999999999999999999"}, {"jornada": "1_0"},
    ])
    def test_invalidos_no_generan(self, admin, llamadas, cambio):
        assert self.generar(admin, **cambio).status_code == 302
        assert llamadas == []

    def test_error_interno_no_da_500_ni_filtra(self, admin, monkeypatch):
        monkeypatch.setattr(v, "generar_capturas_jornada", lambda **kw: (_ for _ in ()).throw(RuntimeError("SECRETO")))
        r = self.generar(admin, )
        assert r.status_code == 302
        assert "SECRETO" not in admin.get("/admin/capturas").get_data(as_text=True)

    def test_solo_admin(self, periodista, llamadas):
        r = periodista.post(self.RUTA, data={"csrf_token": token_de(periodista), "bloque": "mayores", "jornada": "1"})
        assert r.status_code == 302 and llamadas == []
