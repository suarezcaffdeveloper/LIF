"""Designaciones arbitrales: carga del admin (PDF por jornada), página pública y limpieza."""
import datetime
import io

import pytest

from app.database.db import db
from app.models.models import Designacion
from app.utils import boletines as bol
from conftest import _crear_usuario, _login, token_de

RUTA = "/cargar_designacion"
PDF = b"%PDF-1.4\n" + b"0" * 64


@pytest.fixture(autouse=True)
def cloudinary_falso(monkeypatch):
    estado = {"n": 0, "borrados": [], "carpetas": []}

    def subir(archivo, **kw):
        estado["n"] += 1
        estado["carpetas"].append(kw.get("folder"))
        return {"secure_url": f"https://res.cloudinary.com/x/image/upload/v1/designaciones/lif/pdf{estado['n']}.pdf"}

    def borrar(public_id, **kw):
        estado["borrados"].append(public_id)
        return {"result": "ok"}

    monkeypatch.setattr("cloudinary.uploader.upload", subir)
    monkeypatch.setattr("cloudinary.uploader.destroy", borrar)
    return estado


def datos(c, ruta=RUTA, **extra):
    d = {"csrf_token": token_de(c, ruta), "titulo": "Designaciones - Fecha 17", "fecha": "2026-12-11",
         "bloque": "mayores", "archivo": (io.BytesIO(PDF), "designaciones.pdf")}
    d.update(extra)
    return d


def publicar(c, **extra):
    return c.post(RUTA, data=datos(c, **extra), content_type="multipart/form-data")


def guardadas(app):
    with app.app_context():
        return Designacion.query.order_by(Designacion.id_designacion).all()


def cargar(app, titulo="Designaciones", fecha=datetime.date(2026, 12, 11), bloque="mayores"):
    with app.app_context():
        d = Designacion(titulo=titulo, fecha=fecha, bloque=bloque,
                        archivo_url="https://res.cloudinary.com/x/image/upload/v1/designaciones/lif/abc.pdf")
        db.session.add(d)
        db.session.commit()
        return d.id_designacion


class TestAcceso:
    def test_anonimo_no_ve_el_formulario_ni_publica(self, app, cliente):
        assert cliente.get(RUTA).status_code in (302, 401, 403)
        assert cliente.post(RUTA, data={"titulo": "x"}).status_code in (302, 400, 401, 403)
        assert guardadas(app) == []

    def test_periodista_no_puede_cargar(self, app, cliente):
        _crear_usuario(app, "per@test.local", "periodista")
        _login(cliente, "per@test.local")
        assert cliente.get(RUTA).status_code in (302, 401, 403)
        assert guardadas(app) == []

    def test_admin_ve_el_formulario(self, admin):
        html = admin.get(RUTA).get_data(as_text=True)
        assert 'name="archivo"' in html and 'name="fecha"' in html and 'name="bloque"' in html


class TestCarga:
    def test_publicacion_valida(self, app, admin, cloudinary_falso):
        assert publicar(admin).status_code == 302
        d = guardadas(app)[0]
        assert (d.titulo, d.fecha, d.bloque) == ("Designaciones - Fecha 17", datetime.date(2026, 12, 11), "mayores")
        assert d.archivo_url.endswith(".pdf")
        assert cloudinary_falso["carpetas"] == ["designaciones/lif"]

    @pytest.mark.parametrize("campo,valor", [
        ("titulo", ""), ("titulo", "t" * 301),
        ("fecha", ""), ("fecha", "no-es-fecha"), ("fecha", "1990-01-01"),
        ("bloque", ""), ("bloque", "primera"),
    ])
    def test_datos_invalidos_no_se_guardan(self, app, admin, campo, valor):
        assert publicar(admin, **{campo: valor}).status_code == 200
        assert guardadas(app) == []

    def test_falta_el_archivo(self, app, admin):
        d = datos(admin)
        del d["archivo"]
        r = admin.post(RUTA, data=d, content_type="multipart/form-data")
        assert r.status_code == 200 and "designaciones" in r.get_data(as_text=True)
        assert guardadas(app) == []

    @pytest.mark.parametrize("nombre,contenido", [
        ("a.png", PDF), ("a.pdf", b"<html>no soy pdf</html>"), ("a.pdf", b""),
    ])
    def test_rechaza_archivos_que_no_son_pdf(self, app, admin, nombre, contenido):
        assert publicar(admin, archivo=(io.BytesIO(contenido), nombre)).status_code == 200
        assert guardadas(app) == []

    def test_rechaza_pdf_demasiado_grande(self, app, admin, monkeypatch):
        monkeypatch.setattr(bol, "PDF_MAX_BYTES", 32)
        assert publicar(admin).status_code == 200
        assert guardadas(app) == []

    def test_error_conserva_lo_escrito(self, admin):
        html = publicar(admin, titulo="Mi título", bloque="x").get_data(as_text=True)
        assert "Mi título" in html

    def test_falla_cloudinary_no_guarda_nada(self, app, admin, monkeypatch):
        def roto(*a, **k):
            raise RuntimeError("cloudinary caído secreto-123")
        monkeypatch.setattr("cloudinary.uploader.upload", roto)
        r = publicar(admin)
        assert r.status_code == 200 and "secreto-123" not in r.get_data(as_text=True)
        assert guardadas(app) == []

    def test_falla_la_base_borra_el_pdf_subido(self, admin, cloudinary_falso, monkeypatch):
        def roto():
            raise RuntimeError("db caída")
        monkeypatch.setattr(db.session, "commit", roto)
        publicar(admin)
        assert cloudinary_falso["borrados"] == ["designaciones/lif/pdf1"]

    def test_sin_csrf_no_publica(self, app, admin):
        d = datos(admin)
        d["csrf_token"] = "falso"
        assert admin.post(RUTA, data=d, content_type="multipart/form-data").status_code in (400, 403)
        assert guardadas(app) == []


class TestPagina:
    def test_vacia_muestra_proximamente(self, cliente):
        assert "Próximamente" in cliente.get("/designaciones").get_data(as_text=True)

    def test_lista_de_la_mas_nueva_a_la_mas_vieja_y_solo_la_ultima_abierta(self, app, cliente):
        cargar(app, "Fecha VIEJA", datetime.date(2026, 11, 4))
        cargar(app, "Fecha NUEVA", datetime.date(2026, 12, 11))
        cargar(app, "Fecha MEDIA", datetime.date(2026, 11, 25))
        html = cliente.get("/designaciones").get_data(as_text=True)
        assert html.index("Fecha NUEVA") < html.index("Fecha MEDIA") < html.index("Fecha VIEJA")
        assert html.count('<details class="bl-item"') == 3 and html.count(" open>") == 1
        assert "Diciembre 2026" in html and "Noviembre 2026" in html

    def test_botones_aviso_y_descarga_forzada(self, app, cliente):
        cargar(app)
        html = cliente.get("/designaciones").get_data(as_text=True)
        assert "Ver PDF" in html and "Descargar" in html
        assert "sujetas a modificaciones" in html
        assert "/image/upload/fl_attachment/v1/designaciones/lif/abc.pdf" in html

    def test_cada_item_lleva_su_bloque_para_el_filtro(self, app, cliente):
        cargar(app, "A", bloque="mayores")
        cargar(app, "B", bloque="inferiores", fecha=datetime.date(2026, 12, 1))
        html = cliente.get("/designaciones").get_data(as_text=True)
        assert 'data-bloque="mayores"' in html and 'data-bloque="inferiores"' in html
        assert 'data-filtro="inferiores"' in html and "data-bl-filtros" in html

    def test_html_en_el_titulo_se_escapa(self, app, cliente):
        cargar(app, "<script>alert(1)</script>")
        assert "<script>alert(1)</script>" not in cliente.get("/designaciones").get_data(as_text=True)

    def test_seccion_desactivada_da_404(self, cliente, monkeypatch):
        import app.routes.views as vistas
        monkeypatch.setattr(vistas, "SECCIONES_MENU", ())
        assert cliente.get("/designaciones").status_code == 404

    def test_boletines_sigue_mostrando_su_lista(self, app, cliente):
        html = cliente.get("/boletines").get_data(as_text=True)
        assert "designaciones" not in html.lower().split("<main", 1)[-1].split("</main>")[0]


class TestEdicionYBorrado:
    def test_editar_cambia_datos_sin_tocar_el_pdf(self, app, admin):
        publicar(admin)
        did = guardadas(app)[0].id_designacion
        ruta = f"/editar_designacion/{did}"
        d = datos(admin, ruta=ruta, titulo="Corregido", bloque="inferiores")
        del d["archivo"]
        assert admin.post(ruta, data=d, content_type="multipart/form-data").status_code == 302
        g = guardadas(app)[0]
        assert (g.titulo, g.bloque) == ("Corregido", "inferiores") and g.archivo_url.endswith("pdf1.pdf")

    def test_editar_con_pdf_nuevo_borra_el_viejo(self, app, admin, cloudinary_falso):
        publicar(admin)
        did = guardadas(app)[0].id_designacion
        ruta = f"/editar_designacion/{did}"
        assert admin.post(ruta, data=datos(admin, ruta=ruta), content_type="multipart/form-data").status_code == 302
        assert guardadas(app)[0].archivo_url.endswith("pdf2.pdf")
        assert cloudinary_falso["borrados"] == ["designaciones/lif/pdf1"]

    def test_editar_con_error_conserva_los_datos(self, app, admin):
        publicar(admin)
        did = guardadas(app)[0].id_designacion
        ruta = f"/editar_designacion/{did}"
        d = datos(admin, ruta=ruta, titulo="")
        del d["archivo"]
        assert admin.post(ruta, data=d, content_type="multipart/form-data").status_code == 200
        assert guardadas(app)[0].titulo == "Designaciones - Fecha 17"

    def test_editar_inexistente_da_404(self, admin):
        assert admin.get("/editar_designacion/999").status_code == 404

    def test_eliminar_borra_registro_y_pdf(self, app, admin, cloudinary_falso):
        did = cargar(app)
        r = admin.post(f"/eliminar_designacion/{did}", data={"csrf_token": token_de(admin, RUTA)})
        assert r.status_code == 302 and guardadas(app) == []
        assert cloudinary_falso["borrados"] == ["designaciones/lif/abc"]

    def test_eliminar_exige_admin(self, app, cliente):
        did = cargar(app)
        assert cliente.post(f"/eliminar_designacion/{did}").status_code in (302, 400, 401, 403)
        assert len(guardadas(app)) == 1

    def test_la_pagina_publica_se_actualiza_al_publicar(self, admin, cliente):
        publicar(admin, titulo="Aparece ya")
        assert "Aparece ya" in cliente.get("/designaciones").get_data(as_text=True)
