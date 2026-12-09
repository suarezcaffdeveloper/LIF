import io

import pytest

from app.database.db import db
from app.models.models import Club, Equipo
from app.ligas import LIGA
from conftest import token_de

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


@pytest.fixture(autouse=True)
def cloudinary_falso(monkeypatch):
    llamadas = []

    def falso(archivo, **kw):
        llamadas.append(kw)
        return {"secure_url": "https://res.cloudinary.com/x/image/upload/v1/escudo.png"}

    monkeypatch.setattr("cloudinary.uploader.upload", falso)
    return llamadas


def club(app, id_):
    with app.app_context():
        return db.session.get(Club, id_)


def datos(token, **extra):
    d = {"csrf_token": token, "nombre": "Club Nuevo", "localidad": "Rosario"}
    d.update(extra)
    return d


# ---------------------------------------------------------------- permisos
class TestPermisos:
    RUTAS = ["/cargar_clubes", "/clubes/1/editar", "/clubes/1/baja", "/clubes/1/alta"]

    def test_anonimo_no_accede(self, cliente, crear_club):
        crear_club()
        tk = token_de(cliente)  # con token válido, lo que frena el pedido es la falta de login
        for ruta in self.RUTAS:
            r = cliente.post(ruta, data={"nombre": "x", "csrf_token": tk})
            assert r.status_code in (302, 401), ruta
            assert "login" in r.headers.get("Location", "").lower() or r.status_code == 401
        assert cliente.get("/cargar_clubes").status_code in (302, 401)

    def test_periodista_no_accede(self, periodista, crear_club):
        id_ = crear_club()
        r = periodista.post(f"/clubes/{id_}/baja", data={"csrf_token": token_de(periodista)})
        assert r.status_code == 302
        r = periodista.get("/cargar_clubes")
        assert r.status_code == 302

    def test_periodista_no_puede_dar_de_baja(self, app, periodista, crear_club):
        id_ = crear_club()
        periodista.post(f"/clubes/{id_}/baja")
        assert club(app, id_).activo is True

    def test_get_en_rutas_de_mutacion_no_permitido(self, admin, crear_club):
        id_ = crear_club()
        for accion in ("editar", "baja", "alta"):
            assert admin.get(f"/clubes/{id_}/{accion}").status_code == 405


# -------------------------------------------------------------------- CSRF
class TestCSRF:
    def test_sin_token_403(self, app, admin, crear_club):
        id_ = crear_club()
        assert admin.post(f"/clubes/{id_}/baja").status_code == 403
        assert admin.post(f"/clubes/{id_}/alta").status_code == 403
        assert admin.post(f"/clubes/{id_}/editar", data={"nombre": "Hack"}).status_code == 403
        assert admin.post("/cargar_clubes", data={"nombre": "Hack"}).status_code == 403
        assert club(app, id_).activo is True
        assert club(app, id_).nombre == "Club Uno"

    def test_token_invalido_403(self, app, admin, token, crear_club):
        id_ = crear_club()
        assert admin.post(f"/clubes/{id_}/baja", data={"csrf_token": token + "x"}).status_code == 403
        assert admin.post(f"/clubes/{id_}/baja", data={"csrf_token": ""}).status_code == 403
        assert club(app, id_).activo is True

    def test_token_de_otra_sesion_403(self, app, admin, token, crear_club):
        id_ = crear_club()
        otra = app.test_client()
        otra.post("/login", data={"email": "admin@test.local", "password": "clave-segura-123"})
        r = otra.post(f"/clubes/{id_}/baja", data={"csrf_token": token})
        assert r.status_code == 403
        assert club(app, id_).activo is True

    def test_token_por_cabecera(self, app, admin, token, crear_club):
        id_ = crear_club()
        r = admin.post(f"/clubes/{id_}/baja", headers={"X-CSRF-Token": token})
        assert r.status_code == 302
        assert club(app, id_).activo is False

    def test_el_formulario_incluye_el_token(self, admin, token, crear_club):
        crear_club()
        html = admin.get("/cargar_clubes").get_data(as_text=True)
        assert token in html


# -------------------------------------------------------------------- listado
class TestListado:
    def test_lista_clubes_activos_y_de_baja(self, admin, crear_club):
        crear_club("Atlético Activo")
        crear_club("Deportivo Inactivo", activo=False)
        html = admin.get("/cargar_clubes").get_data(as_text=True)
        assert "Atlético Activo" in html and "Deportivo Inactivo" in html
        assert "De baja" in html and "Dar de alta" in html and "Dar de baja" in html
        assert "Eliminar" not in html

    def test_nombre_se_escapa(self, admin, crear_club):
        crear_club('<script>alert(1)</script>')
        html = admin.get("/cargar_clubes").get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_atributo_data_se_escapa(self, admin, crear_club):
        crear_club('x" onmouseover="alert(1)')
        html = admin.get("/cargar_clubes").get_data(as_text=True)
        assert 'data-nombre="x" onmouseover' not in html


# ----------------------------------------------------------------------- alta
class TestAlta:
    def test_alta_correcta(self, app, admin, token):
        r = admin.post("/cargar_clubes", data=datos(token))
        assert r.status_code == 302
        with app.app_context():
            c = Club.query.filter_by(nombre="Club Nuevo").one()
            assert c.activo is True and c.localidad == "Rosario"

    def test_nombre_vacio(self, app, admin, token):
        admin.post("/cargar_clubes", data=datos(token, nombre="   "))
        with app.app_context():
            assert Club.query.count() == 0

    def test_nombre_demasiado_largo(self, app, admin, token):
        admin.post("/cargar_clubes", data=datos(token, nombre="a" * 151))
        with app.app_context():
            assert Club.query.count() == 0

    def test_duplicado_sin_distinguir_mayusculas(self, app, admin, token, crear_club):
        crear_club("Club Uno")
        admin.post("/cargar_clubes", data=datos(token, nombre="club UNO"))
        with app.app_context():
            assert Club.query.count() == 1

    def test_escudo_con_extension_falsa(self, app, admin, token):
        d = datos(token, escudo=(io.BytesIO(b"<?php evil ?>"), "escudo.png"))
        admin.post("/cargar_clubes", data=d, content_type="multipart/form-data")
        with app.app_context():
            assert Club.query.count() == 0

    def test_escudo_extension_no_permitida(self, app, admin, token):
        d = datos(token, escudo=(io.BytesIO(PNG), "escudo.svg"))
        admin.post("/cargar_clubes", data=d, content_type="multipart/form-data")
        with app.app_context():
            assert Club.query.count() == 0

    def test_escudo_demasiado_grande(self, app, admin, token):
        d = datos(token, escudo=(io.BytesIO(PNG + b"0" * (2 * 1024 * 1024)), "e.png"))
        admin.post("/cargar_clubes", data=d, content_type="multipart/form-data")
        with app.app_context():
            assert Club.query.count() == 0

    def test_escudo_valido(self, app, admin, token, cloudinary_falso):
        d = datos(token, escudo=(io.BytesIO(PNG), "e.png"))
        admin.post("/cargar_clubes", data=d, content_type="multipart/form-data")
        with app.app_context():
            c = Club.query.one()
            assert c.escudo_url.startswith("https://res.cloudinary.com/")
        assert len(cloudinary_falso) == 1

    def test_falla_cloudinary_no_rompe(self, app, admin, token, monkeypatch):
        def roto(*a, **k):
            raise RuntimeError("caído")
        monkeypatch.setattr("cloudinary.uploader.upload", roto)
        d = datos(token, escudo=(io.BytesIO(PNG), "e.png"))
        r = admin.post("/cargar_clubes", data=d, content_type="multipart/form-data")
        assert r.status_code == 302
        with app.app_context():
            assert Club.query.count() == 0


# --------------------------------------------------------------------- editar
class TestEditar:
    def test_edita_nombre_y_localidad(self, app, admin, token, crear_club):
        id_ = crear_club()
        r = admin.post(f"/clubes/{id_}/editar", data=datos(token, nombre="  Club   Renombrado ", localidad="Funes"))
        assert r.status_code == 302
        c = club(app, id_)
        assert c.nombre == "Club Renombrado" and c.localidad == "Funes"

    def test_edita_escudo(self, app, admin, token, crear_club):
        id_ = crear_club()
        d = datos(token, escudo=(io.BytesIO(JPG), "nuevo.jpg"))
        admin.post(f"/clubes/{id_}/editar", data=d, content_type="multipart/form-data")
        assert club(app, id_).escudo_url.endswith("escudo.png")

    def test_sin_archivo_conserva_el_escudo(self, app, admin, token, crear_club):
        id_ = crear_club()
        with app.app_context():
            db.session.get(Club, id_).escudo_url = "https://res.cloudinary.com/x/image/upload/v1/viejo.png"
            db.session.commit()
        admin.post(f"/clubes/{id_}/editar", data=datos(token, nombre="Otro"))
        assert club(app, id_).escudo_url.endswith("viejo.png")

    def test_nombre_vacio_no_cambia(self, app, admin, token, crear_club):
        id_ = crear_club()
        admin.post(f"/clubes/{id_}/editar", data=datos(token, nombre=""))
        assert club(app, id_).nombre == "Club Uno"

    def test_duplicado_con_otro_club(self, app, admin, token, crear_club):
        crear_club("Club Dos")
        id_ = crear_club("Club Uno")
        admin.post(f"/clubes/{id_}/editar", data=datos(token, nombre="CLUB DOS"))
        assert club(app, id_).nombre == "Club Uno"

    def test_puede_conservar_su_propio_nombre(self, app, admin, token, crear_club):
        id_ = crear_club("Club Uno")
        admin.post(f"/clubes/{id_}/editar", data=datos(token, nombre="Club Uno", localidad="Granadero"))
        assert club(app, id_).localidad == "Granadero"

    def test_escudo_invalido_no_cambia_nada(self, app, admin, token, crear_club):
        id_ = crear_club()
        d = datos(token, nombre="Cambiado", escudo=(io.BytesIO(b"no soy imagen"), "x.png"))
        admin.post(f"/clubes/{id_}/editar", data=d, content_type="multipart/form-data")
        assert club(app, id_).nombre == "Club Uno"

    def test_id_inexistente_404(self, admin, token):
        assert admin.post("/clubes/9999/editar", data=datos(token)).status_code == 404

    def test_id_no_numerico_404(self, admin, token):
        assert admin.post("/clubes/abc/editar", data=datos(token)).status_code == 404

    def test_inyeccion_sql_en_nombre_es_texto(self, app, admin, token, crear_club):
        id_ = crear_club()
        raro = "x'; DROP TABLE club;--"
        admin.post(f"/clubes/{id_}/editar", data=datos(token, nombre=raro))
        assert club(app, id_).nombre == raro
        with app.app_context():
            assert Club.query.count() == 1


# ------------------------------------------------------------------ baja/alta
class TestBajaAlta:
    def test_baja_y_alta(self, app, admin, token, crear_club):
        id_ = crear_club()
        assert admin.post(f"/clubes/{id_}/baja", data={"csrf_token": token}).status_code == 302
        assert club(app, id_).activo is False
        assert admin.post(f"/clubes/{id_}/alta", data={"csrf_token": token}).status_code == 302
        assert club(app, id_).activo is True

    def test_baja_es_idempotente(self, app, admin, token, crear_club):
        id_ = crear_club()
        for _ in range(2):
            admin.post(f"/clubes/{id_}/baja", data={"csrf_token": token})
        assert club(app, id_).activo is False

    def test_baja_conserva_equipos(self, app, admin, token, crear_club):
        id_ = crear_club()
        with app.app_context():
            db.session.add(Equipo(club_id=id_, categoria="primera"))
            db.session.commit()
        admin.post(f"/clubes/{id_}/baja", data={"csrf_token": token})
        admin.post(f"/clubes/{id_}/alta", data={"csrf_token": token})
        with app.app_context():
            assert Equipo.query.filter_by(club_id=id_).count() == 1

    def test_id_inexistente_404(self, admin, token):
        assert admin.post("/clubes/9999/baja", data={"csrf_token": token}).status_code == 404
        assert admin.post("/clubes/9999/alta", data={"csrf_token": token}).status_code == 404

    def test_no_existe_ruta_de_eliminar(self, admin, token, crear_club):
        id_ = crear_club()
        for ruta in (f"/clubes/{id_}/eliminar", f"/clubes/{id_}/borrar", f"/clubes/{id_}"):
            assert admin.post(ruta, data={"csrf_token": token}).status_code in (404, 405)
        assert admin.delete(f"/clubes/{id_}").status_code in (404, 405)


# ------------------------------------------------- efecto de la baja en la web
class TestEfectoDeLaBaja:
    def test_inicio_oculta_club_de_baja(self, admin, crear_club):
        crear_club("Visible FC")
        crear_club("Oculto FC", activo=False)
        html = admin.get("/").get_data(as_text=True)
        assert "Visible FC" in html
        assert "Oculto FC" not in html

    def test_pagina_del_club_404_si_esta_de_baja(self, cliente, crear_club):
        activo = crear_club("Visible FC")
        baja = crear_club("Oculto FC", activo=False)
        assert cliente.get(f"/club/{activo}").status_code == 200
        assert cliente.get(f"/club/{baja}").status_code == 404

    def test_alta_devuelve_el_club_a_la_web(self, app, admin, token, crear_club):
        id_ = crear_club("Vuelve FC")
        publico = app.test_client()  # anónimo: sin los avisos flash del admin
        admin.post(f"/clubes/{id_}/baja", data={"csrf_token": token})
        assert "Vuelve FC" not in publico.get("/").get_data(as_text=True)
        admin.post(f"/clubes/{id_}/alta", data={"csrf_token": token})
        assert "Vuelve FC" in publico.get("/").get_data(as_text=True)

    def test_tabla_de_posiciones_excluye_club_de_baja(self, app, cliente, temporada_activa, crear_club):
        cat = LIGA.slugs_categorias[0]
        a = crear_club("Tabla Activo")
        b = crear_club("Tabla Baja", activo=False)
        with app.app_context():
            db.session.add_all([Equipo(club_id=a, categoria=cat), Equipo(club_id=b, categoria=cat)])
            db.session.commit()
        html = cliente.get(f"/tabla_posiciones/{cat}").get_data(as_text=True)
        assert "Tabla Activo" in html
        assert "Tabla Baja" not in html

    def test_cargar_equipos_no_ofrece_club_de_baja(self, admin, crear_club):
        crear_club("Ofrecido FC")
        crear_club("Retirado FC", activo=False)
        html = admin.get("/cargar_equipos").get_data(as_text=True)
        assert "Ofrecido FC" in html
        assert "Retirado FC" not in html

    def test_cargar_equipo_a_club_de_baja_rechazado(self, app, admin, crear_club):
        id_ = crear_club("Retirado FC", activo=False)
        admin.post("/cargar_equipos", data={"club_id": id_, "categoria": "primera"})
        with app.app_context():
            assert Equipo.query.count() == 0
