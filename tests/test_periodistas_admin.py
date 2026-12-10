"""Panel admin de periodistas: listado, edición de email y baja/alta."""
import datetime

import pytest

from app.database.db import db
from app.models.models import Noticia, Usuario
from conftest import _crear_usuario, _login, token_de

LISTA = "/crear_periodista"
CLAVE = "clave-segura-123"


def _periodista(app, email="juan@test.local", activo=True, nombre=None):
    id_ = _crear_usuario(app, email, "periodista", activo=activo)
    if nombre:
        with app.app_context():
            db.session.get(Usuario, id_).nombre_completo = nombre
            db.session.commit()
    return id_


def _estado(app, id_):
    with app.app_context():
        return db.session.get(Usuario, id_).activo


def _email(app, id_):
    with app.app_context():
        return db.session.get(Usuario, id_).email


def _post(c, ruta, **datos):
    return c.post(ruta, data={"csrf_token": token_de(c, LISTA), **datos})


class TestListado:
    def test_muestra_campos_e_inactivos(self, app, admin):
        _periodista(app, "ana@test.local", nombre="Ana Pérez")
        _periodista(app, "beto@test.local", activo=False, nombre="Beto Gómez")
        html = admin.get(LISTA).get_data(as_text=True)
        assert "Ana Pérez" in html and "ana@test.local" in html
        assert "Beto Gómez" in html and "beto@test.local" in html
        assert "Activo" in html and "De baja" in html
        assert datetime.datetime.now(datetime.timezone.utc).strftime("%d/%m/%Y") in html

    def test_no_lista_otros_roles(self, app, admin):
        _crear_usuario(app, "comun@test.local", "usuario")
        _periodista(app, "ana@test.local")
        html = admin.get(LISTA).get_data(as_text=True)
        tabla = html[html.index("<tbody>"):html.index("</tbody>")]
        assert "comun@test.local" not in tabla
        assert "admin@test.local" not in tabla
        assert "ana@test.local" in tabla

    def test_vacio(self, admin):
        assert "Todavía no hay periodistas" in admin.get(LISTA).get_data(as_text=True)

    def test_escapa_html_en_nombre(self, app, admin):
        _periodista(app, "x@test.local", nombre="<script>alert(1)</script>")
        html = admin.get(LISTA).get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html

    def test_crear_redirige_al_listado(self, admin, monkeypatch):
        monkeypatch.setattr("app.utils.email_utils.enviar_mail_periodista", lambda *a, **k: None)
        r = admin.post("/crear_periodista", data={
            "csrf_token": token_de(admin, "/crear_periodista"), "nombre_completo": "Nuevo Per",
            "email": "nuevo@test.local", "email_confirm": "nuevo@test.local"})
        assert r.status_code == 302 and r.headers["Location"].endswith(LISTA)
        assert "nuevo@test.local" in admin.get(LISTA).get_data(as_text=True)


class TestEditarEmail:
    def test_valido(self, app, admin):
        id_ = _periodista(app)
        r = _post(admin, f"/periodistas/{id_}/email", email="nuevo@test.local")
        assert r.status_code == 302
        assert _email(app, id_) == "nuevo@test.local"

    def test_la_clave_sigue_valiendo_con_el_email_nuevo(self, app, admin):
        id_ = _periodista(app)
        _post(admin, f"/periodistas/{id_}/email", email="nuevo@test.local")
        c = app.test_client()
        r = _login(c, "nuevo@test.local")
        assert r.status_code == 302 and "panel_periodista" in r.headers["Location"]

    @pytest.mark.parametrize("malo", ["", "sin-arroba", "a@b", "x" * 250 + "@t.com", "a b@t.com"])
    def test_invalido(self, app, admin, malo):
        id_ = _periodista(app)
        _post(admin, f"/periodistas/{id_}/email", email=malo)
        assert _email(app, id_) == "juan@test.local"

    def test_repetido_sin_distinguir_mayusculas(self, app, admin):
        id_ = _periodista(app)
        _periodista(app, "otro@test.local")
        _post(admin, f"/periodistas/{id_}/email", email="OTRO@test.local")
        assert _email(app, id_) == "juan@test.local"

    def test_mismo_email_propio_no_falla(self, app, admin):
        id_ = _periodista(app)
        _post(admin, f"/periodistas/{id_}/email", email="JUAN@test.local")
        assert _email(app, id_) == "JUAN@test.local"

    def test_no_edita_no_periodistas(self, app, admin):
        id_ = _crear_usuario(app, "comun@test.local", "usuario")
        assert _post(admin, f"/periodistas/{id_}/email", email="n@test.local").status_code == 404
        assert _email(app, id_) == "comun@test.local"

    def test_id_inexistente(self, admin):
        assert _post(admin, f"/periodistas/9999/email", email="n@test.local").status_code == 404

    def test_sin_csrf(self, app, admin):
        id_ = _periodista(app)
        r = admin.post(f"/periodistas/{id_}/email", data={"email": "n@test.local"})
        assert r.status_code in (400, 403)
        assert _email(app, id_) == "juan@test.local"

    def test_no_cambia_nombre_ni_rol(self, app, admin):
        id_ = _periodista(app, nombre="Juan P")
        _post(admin, f"/periodistas/{id_}/email", email="n@test.local", nombre_completo="Hack", rol="administrador")
        with app.app_context():
            u = db.session.get(Usuario, id_)
            assert u.nombre_completo == "Juan P" and u.rol == "periodista"


class TestBajaAlta:
    def test_baja_y_alta(self, app, admin):
        id_ = _periodista(app)
        assert _post(admin, f"/periodistas/{id_}/baja").status_code == 302
        assert _estado(app, id_) is False
        assert "De baja" in admin.get(LISTA).get_data(as_text=True)
        _post(admin, f"/periodistas/{id_}/alta")
        assert _estado(app, id_) is True

    def test_baja_no_aplica_a_no_periodistas(self, app, admin):
        id_ = _crear_usuario(app, "comun@test.local", "usuario")
        assert _post(admin, f"/periodistas/{id_}/baja").status_code == 404
        assert _estado(app, id_) is True

    def test_dado_de_baja_no_puede_entrar(self, app, admin):
        id_ = _periodista(app)
        _post(admin, f"/periodistas/{id_}/baja")
        c = app.test_client()
        r = _login(c, "juan@test.local")
        assert "login" in r.headers["Location"].lower()
        assert c.get("/panel_periodista").status_code in (302, 401)

    def test_reactivado_puede_entrar(self, app, admin):
        id_ = _periodista(app)
        _post(admin, f"/periodistas/{id_}/baja")
        _post(admin, f"/periodistas/{id_}/alta")
        c = app.test_client()
        r = _login(c, "juan@test.local")
        assert "panel_periodista" in r.headers["Location"]

    def test_sesion_abierta_se_invalida(self, app, admin):
        id_ = _periodista(app)
        c = app.test_client()
        _login(c, "juan@test.local")
        assert c.get("/panel_periodista").status_code == 200
        _post(admin, f"/periodistas/{id_}/baja")
        r = c.get("/panel_periodista")
        assert r.status_code in (302, 401)
        assert c.get("/cargar_noticia").status_code in (302, 401)

    def test_no_puede_publicar_tras_la_baja(self, app, admin):
        id_ = _periodista(app)
        c = app.test_client()
        _login(c, "juan@test.local")
        tk = token_de(c, "/cargar_noticia")
        _post(admin, f"/periodistas/{id_}/baja")
        r = c.post("/cargar_noticia", data={"csrf_token": tk, "titulo": "X", "contenido": "<p>y</p>",
                                            "categoria": "Liga"}, content_type="multipart/form-data")
        assert r.status_code in (302, 400, 401, 403)
        with app.app_context():
            assert Noticia.query.count() == 0

    def test_conserva_su_contenido(self, app, admin):
        id_ = _periodista(app)
        c = app.test_client()
        _login(c, "juan@test.local")
        c.post("/cargar_noticia", data={"csrf_token": token_de(c, "/cargar_noticia"), "titulo": "Previa",
                                        "contenido": "<p>hola</p>", "categoria": "Liga"},
               content_type="multipart/form-data")
        _post(admin, f"/periodistas/{id_}/baja")
        with app.app_context():
            assert Noticia.query.count() == 1
            assert db.session.get(Usuario, id_) is not None

    def test_activo_por_defecto(self, app):
        id_ = _crear_usuario(app, "d@test.local", "periodista")
        assert _estado(app, id_) is True
