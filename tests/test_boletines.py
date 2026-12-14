"""Boletines oficiales: carga del admin (PDF + tabla de sanciones), página pública y limpieza."""
import datetime
import io

import pytest

from app.database.db import db
from app.models.models import Boletin, BoletinSancion
from app.utils import boletines as bol
from conftest import _crear_usuario, _login, token_de

RUTA = "/cargar_boletin"
PDF = b"%PDF-1.4\n" + b"0" * 64


@pytest.fixture(autouse=True)
def cloudinary_falso(monkeypatch):
    """Sube siempre a una URL distinta y registra qué se borra."""
    estado = {"n": 0, "borrados": []}

    def subir(archivo, **kw):
        estado["n"] += 1
        return {"secure_url": f"https://res.cloudinary.com/x/image/upload/v1/boletines/lif/pdf{estado['n']}.pdf"}

    def borrar(public_id, **kw):
        estado["borrados"].append(public_id)
        return {"result": "ok"}

    monkeypatch.setattr("cloudinary.uploader.upload", subir)
    monkeypatch.setattr("cloudinary.uploader.destroy", borrar)
    return estado


def datos(c, ruta=RUTA, **extra):
    d = {"csrf_token": token_de(c, ruta), "titulo": "Boletín N° 40", "fecha": "2026-12-09", "bloque": "ambos",
         "archivo": (io.BytesIO(PDF), "boletin.pdf")}
    d.update(extra)
    return d


def publicar(c, **extra):
    return c.post(RUTA, data=datos(c, **extra), content_type="multipart/form-data")


def boletines(app):
    with app.app_context():
        return Boletin.query.order_by(Boletin.id_boletin).all()


def sancion(jugador="Perez Juan", sancion_="3 fechas", **extra):
    d = {"s_jugador": [jugador], "s_sancion": [sancion_]}
    for k, v in extra.items():
        d[f"s_{k}"] = [v]
    return d


def cargar(app, titulo="Boletín", fecha=datetime.date(2026, 12, 9), bloque="ambos", filas=()):
    with app.app_context():
        b = Boletin(titulo=titulo, fecha=fecha, bloque=bloque,
                    archivo_url="https://res.cloudinary.com/x/image/upload/v1/boletines/lif/abc.pdf")
        b.sanciones = [BoletinSancion(orden=i, jugador=j, sancion=s) for i, (j, s) in enumerate(filas)]
        db.session.add(b)
        db.session.commit()
        return b.id_boletin


class TestAcceso:
    def test_anonimo_no_ve_el_formulario_ni_publica(self, app, cliente):
        assert cliente.get(RUTA).status_code in (302, 401, 403)
        r = cliente.post(RUTA, data={"titulo": "x"})
        assert r.status_code in (302, 400, 401, 403)
        assert boletines(app) == []

    def test_periodista_no_puede_cargar(self, app, cliente):
        _crear_usuario(app, "per@test.local", "periodista")
        _login(cliente, "per@test.local")
        assert cliente.get(RUTA).status_code in (302, 401, 403)
        assert boletines(app) == []

    def test_admin_ve_el_formulario(self, admin):
        html = admin.get(RUTA).get_data(as_text=True)
        assert 'name="archivo"' in html and 'name="fecha"' in html and "Tabla de sancionados" in html
        assert "s_dni" not in html


class TestCarga:
    def test_publicacion_valida_con_sanciones(self, app, admin):
        r = publicar(admin, **sancion(club="Brandsen", categoria="6ta", partido="A vs B", articulo="186"))
        assert r.status_code == 302
        b = boletines(app)[0]
        assert (b.titulo, b.fecha, b.bloque) == ("Boletín N° 40", datetime.date(2026, 12, 9), "ambos")
        assert b.archivo_url.endswith(".pdf")
        with app.app_context():
            s = Boletin.query.one().sanciones[0]
            assert (s.jugador, s.club, s.categoria, s.partido, s.sancion, s.articulo) == (
                "Perez Juan", "Brandsen", "6ta", "A vs B", "3 fechas", "186")

    def test_sin_tabla_es_valido(self, app, admin):
        assert publicar(admin).status_code == 302
        with app.app_context():
            assert Boletin.query.one().sanciones == []

    def test_filas_vacias_se_ignoran_y_el_orden_se_conserva(self, app, admin):
        publicar(admin, s_jugador=["Uno", "", "Dos"], s_sancion=["1 fecha", "", "2 fechas"], s_club=["", "", ""])
        with app.app_context():
            assert [s.jugador for s in Boletin.query.one().sanciones] == ["Uno", "Dos"]

    @pytest.mark.parametrize("campo,valor", [
        ("titulo", ""), ("titulo", "   "), ("titulo", "t" * 301),
        ("fecha", ""), ("fecha", "no-es-fecha"), ("fecha", "1990-01-01"), ("fecha", "2026-13-40"),
        ("bloque", ""), ("bloque", "primera"),
    ])
    def test_datos_invalidos_no_se_guardan(self, app, admin, campo, valor):
        r = publicar(admin, **{campo: valor})
        assert r.status_code == 200
        assert boletines(app) == []

    def test_falta_el_archivo(self, app, admin):
        d = datos(admin)
        del d["archivo"]
        assert admin.post(RUTA, data=d, content_type="multipart/form-data").status_code == 200
        assert boletines(app) == []

    @pytest.mark.parametrize("nombre,contenido", [
        ("boletin.png", PDF),                       # extensión equivocada
        ("boletin.pdf", b"<html>no soy pdf</html>"),  # extensión PDF, contenido falso
        ("boletin.pdf", b""),                       # vacío
    ])
    def test_rechaza_archivos_que_no_son_pdf(self, app, admin, nombre, contenido):
        r = publicar(admin, archivo=(io.BytesIO(contenido), nombre))
        assert r.status_code == 200
        assert boletines(app) == []

    def test_rechaza_pdf_demasiado_grande(self, app, admin, monkeypatch):
        monkeypatch.setattr(bol, "PDF_MAX_BYTES", 32)
        assert publicar(admin).status_code == 200
        assert boletines(app) == []

    @pytest.mark.parametrize("extra", [
        {"s_jugador": ["Perez"], "s_sancion": [""]},       # falta la sanción
        {"s_jugador": [""], "s_sancion": ["3 fechas"]},    # falta el jugador
        {"s_jugador": ["x" * 151], "s_sancion": ["1"]},    # demasiado largo
    ])
    def test_fila_incompleta_o_larga_no_se_guarda(self, app, admin, extra):
        assert publicar(admin, **extra).status_code == 200
        assert boletines(app) == []

    def test_error_conserva_lo_escrito_en_el_formulario(self, admin):
        html = publicar(admin, titulo="Mi boletín", bloque="x", **sancion(jugador="Garcia Pedro")).get_data(as_text=True)
        assert "Mi boletín" in html and "Garcia Pedro" in html

    def test_falla_cloudinary_no_guarda_nada(self, app, admin, monkeypatch):
        def roto(*a, **k):
            raise RuntimeError("cloudinary caído secreto-123")
        monkeypatch.setattr("cloudinary.uploader.upload", roto)
        r = publicar(admin)
        assert r.status_code == 200
        assert boletines(app) == []
        assert "secreto-123" not in r.get_data(as_text=True)

    def test_falla_la_base_borra_el_pdf_subido(self, app, admin, cloudinary_falso, monkeypatch):
        def roto():
            raise RuntimeError("db caída")
        monkeypatch.setattr(db.session, "commit", roto)
        publicar(admin)
        assert cloudinary_falso["borrados"] == ["boletines/lif/pdf1"]

    def test_sin_csrf_no_publica(self, app, admin):
        d = datos(admin)
        d["csrf_token"] = "falso"
        assert admin.post(RUTA, data=d, content_type="multipart/form-data").status_code in (400, 403)
        assert boletines(app) == []


class TestPagina:
    def test_vacia_muestra_proximamente(self, cliente):
        html = cliente.get("/boletines").get_data(as_text=True)
        assert "Próximamente" in html

    def test_lista_del_mas_nuevo_al_mas_viejo_y_solo_el_ultimo_abierto(self, app, cliente):
        cargar(app, "Boletín VIEJO", datetime.date(2026, 11, 4))
        cargar(app, "Boletín NUEVO", datetime.date(2026, 12, 9))
        cargar(app, "Boletín MEDIO", datetime.date(2026, 11, 25))
        html = cliente.get("/boletines").get_data(as_text=True)
        assert html.index("Boletín NUEVO") < html.index("Boletín MEDIO") < html.index("Boletín VIEJO")
        assert html.count('<details class="bl-item"') == 3
        assert html.count(" open>") == 1
        assert html.index(" open>") < html.index("Boletín MEDIO")  # el abierto es el más nuevo
        assert "Diciembre 2026" in html and "Noviembre 2026" in html

    def test_muestra_tabla_botones_y_descarga_forzada(self, app, cliente):
        cargar(app, filas=[("Perez Juan", "3 fechas"), ("Lopez Ana", "1 fecha")])
        html = cliente.get("/boletines").get_data(as_text=True)
        assert "Perez Juan" in html and "3 fechas" in html and "2 sancionados" in html
        assert "Ver PDF" in html and "Descargar" in html
        assert "/image/upload/fl_attachment/v1/boletines/lif/abc.pdf" in html

    def test_columnas_vacias_no_se_muestran(self, app, cliente):
        cargar(app, filas=[("Perez Juan", "3 fechas")])
        html = cliente.get("/boletines").get_data(as_text=True)
        assert 'scope="col">Jugador' in html and 'scope="col">Sanción' in html
        assert 'scope="col">Club' not in html and 'scope="col">Artículo' not in html

    def test_sin_sanciones_solo_muestra_el_pdf(self, app, cliente):
        cargar(app)
        html = cliente.get("/boletines").get_data(as_text=True)
        assert "Ver PDF" in html and "bl-tabla-wrap" not in html.split("</style>")[-1]

    def test_cada_item_lleva_su_bloque_para_el_filtro(self, app, cliente):
        cargar(app, "A", bloque="mayores")
        cargar(app, "B", bloque="inferiores", fecha=datetime.date(2026, 12, 1))
        html = cliente.get("/boletines").get_data(as_text=True)
        assert 'data-bloque="mayores"' in html and 'data-bloque="inferiores"' in html
        assert 'data-filtro="inferiores"' in html

    def test_html_en_titulo_y_sanciones_se_escapa(self, app, cliente):
        cargar(app, "<script>alert(1)</script>", filas=[("<img src=x onerror=alert(1)>", "<b>x</b>")])
        html = cliente.get("/boletines").get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html
        assert "<img src=x onerror=alert(1)>" not in html and "<b>x</b>" not in html

    def test_seccion_desactivada_da_404(self, cliente, monkeypatch):
        import app.routes.views as vistas
        monkeypatch.setattr(vistas, "SECCIONES_MENU", ())
        assert cliente.get("/boletines").status_code == 404


class TestEdicionYBorrado:
    def test_editar_cambia_datos_y_reemplaza_las_filas_sin_tocar_el_pdf(self, app, admin):
        publicar(admin, **sancion())
        bid = boletines(app)[0].id_boletin
        ruta = f"/editar_boletin/{bid}"
        d = datos(admin, ruta=ruta, titulo="Boletín corregido", bloque="inferiores",
                  s_jugador=["Nuevo"], s_sancion=["5 fechas"])
        del d["archivo"]
        assert admin.post(ruta, data=d, content_type="multipart/form-data").status_code == 302
        with app.app_context():
            b = Boletin.query.one()
            assert (b.titulo, b.bloque) == ("Boletín corregido", "inferiores")
            assert [s.jugador for s in b.sanciones] == ["Nuevo"]
            assert b.archivo_url.endswith("pdf1.pdf")
            assert BoletinSancion.query.count() == 1

    def test_editar_con_pdf_nuevo_borra_el_viejo(self, app, admin, cloudinary_falso):
        publicar(admin)
        bid = boletines(app)[0].id_boletin
        ruta = f"/editar_boletin/{bid}"
        assert admin.post(ruta, data=datos(admin, ruta=ruta), content_type="multipart/form-data").status_code == 302
        assert boletines(app)[0].archivo_url.endswith("pdf2.pdf")
        assert cloudinary_falso["borrados"] == ["boletines/lif/pdf1"]

    def test_editar_con_error_conserva_el_boletin(self, app, admin):
        publicar(admin)
        bid = boletines(app)[0].id_boletin
        ruta = f"/editar_boletin/{bid}"
        d = datos(admin, ruta=ruta, titulo="")
        del d["archivo"]
        assert admin.post(ruta, data=d, content_type="multipart/form-data").status_code == 200
        assert boletines(app)[0].titulo == "Boletín N° 40"

    def test_el_formulario_de_edicion_trae_las_filas(self, app, admin):
        bid = cargar(app, filas=[("Perez Juan", "3 fechas")])
        html = admin.get(f"/editar_boletin/{bid}").get_data(as_text=True)
        assert "Perez Juan" in html and "Ver PDF actual" in html

    def test_editar_inexistente_da_404(self, admin):
        assert admin.get("/editar_boletin/999").status_code == 404

    def test_eliminar_borra_filas_y_pdf(self, app, admin, cloudinary_falso):
        bid = cargar(app, filas=[("Perez Juan", "3 fechas")])
        r = admin.post(f"/eliminar_boletin/{bid}", data={"csrf_token": token_de(admin, RUTA)})
        assert r.status_code == 302
        with app.app_context():
            assert Boletin.query.count() == 0 and BoletinSancion.query.count() == 0
        assert cloudinary_falso["borrados"] == ["boletines/lif/abc"]

    def test_eliminar_exige_admin(self, app, cliente):
        bid = cargar(app)
        assert cliente.post(f"/eliminar_boletin/{bid}").status_code in (302, 400, 401, 403)
        assert len(boletines(app)) == 1

    def test_la_pagina_publica_se_actualiza_al_publicar(self, app, admin, cliente):
        publicar(admin, titulo="Aparece ya")
        assert "Aparece ya" in cliente.get("/boletines").get_data(as_text=True)


class TestUtilidades:
    def test_url_descarga(self):
        url = "https://res.cloudinary.com/x/image/upload/v1/boletines/lif/a.pdf"
        assert bol.url_descarga(url) == "https://res.cloudinary.com/x/image/upload/fl_attachment/v1/boletines/lif/a.pdf"
        assert bol.url_descarga(bol.url_descarga(url)) == bol.url_descarga(url)
        assert bol.url_descarga("https://otro.com/a.pdf") == "https://otro.com/a.pdf"
        assert bol.url_descarga(None) is None

    @pytest.mark.parametrize("url,esperado", [
        ("https://res.cloudinary.com/x/image/upload/v1/boletines/lif/a.pdf", "boletines/lif/a"),
        ("https://res.cloudinary.com/x/image/upload/v1700000000/boletines/lif/abc123.pdf", "boletines/lif/abc123"),
        ("https://res.cloudinary.com/x/image/upload/boletines/lif/a.pdf", "boletines/lif/a"),
        ("https://otro.com/a.pdf", None),
        ("", None),
    ])
    def test_public_id_de_url(self, url, esperado):
        assert bol.public_id_de_url(url) == esperado

    def test_agrupar_por_mes_respeta_el_orden(self):
        class B:
            def __init__(self, f): self.fecha = f
        b = [B(datetime.date(2026, 12, 9)), B(datetime.date(2026, 12, 2)), B(datetime.date(2025, 12, 30))]
        grupos = bol.agrupar_por_mes(b)
        assert [(g[0], len(g[1])) for g in grupos] == [("Diciembre 2026", 2), ("Diciembre 2025", 1)]


# ───────────── Importación de sancionados desde una planilla ─────────────
import openpyxl  # noqa: E402
import pandas as pd  # noqa: E402

from app.routes import views as vistas  # noqa: E402

RUTA_IMPORT = "/boletin/importar_sanciones"


def df(cabecera, filas):
    return pd.DataFrame(filas, columns=cabecera)


def xlsx(cabecera, filas):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(cabecera))
    for f in filas:
        ws.append(list(f))
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def importar(c, contenido=None, nombre="s.xlsx", **form):
    d = dict(form)
    if contenido is not None:
        d["archivo"] = (io.BytesIO(contenido), nombre)
    return c.post(RUTA_IMPORT, data=d, content_type="multipart/form-data",
                  headers={"X-CSRFToken": token_de(c, RUTA)})


class TestParseoDePlanilla:
    def test_reconoce_encabezados_del_tribunal_e_ignora_dni_y_fecha(self):
        d = df(["PARTIDO", "DIVISIÓN", "FECHA", "JUGADOR", "DNI", "CLUB", "SANCIÓN", "NORMA"],
               [["A vs B", "6TA", "6-12", "ALMIRANDA BENJAMIN", "50.249.971", "BRANDSEN", "3 FECHAS", "186 207"]])
        filas, avisos = bol.filas_desde_planilla(d)
        assert filas == [{"jugador": "ALMIRANDA BENJAMIN", "club": "BRANDSEN", "categoria": "6TA",
                          "partido": "A vs B", "sancion": "3 FECHAS", "articulo": "186 207"}]
        assert avisos == []
        assert "50.249.971" not in str(filas)

    def test_encabezados_sin_importar_mayusculas_tildes_ni_signos(self):
        d = df(["  jugador ", "Categoría", "Sanción", "Artículo."], [["Perez", "7ma", "2 fechas", "186"]])
        assert bol.filas_desde_planilla(d)[0][0]["categoria"] == "7ma"

    def test_apellido_y_nombre_en_columnas_separadas(self):
        d = df(["Apellido", "Nombre", "Sanción"], [["Perez", "Juan", "1 fecha"]])
        assert bol.filas_desde_planilla(d)[0][0]["jugador"] == "Perez Juan"

    def test_solo_nombre_se_toma_como_jugador(self):
        d = df(["Nombre", "Sanción"], [["Perez Juan", "1 fecha"]])
        assert bol.filas_desde_planilla(d)[0][0]["jugador"] == "Perez Juan"

    def test_titulos_de_seccion_y_filas_vacias_se_saltean_sin_avisar(self):
        d = df(["Partido", "Jugador", "Sanción"],
               [["DIVISIONAL A", None, None], [None, None, None], ["A vs B", "Perez", "1 fecha"]])
        filas, avisos = bol.filas_desde_planilla(d)
        assert [f["jugador"] for f in filas] == ["Perez"] and avisos == []

    def test_fila_incompleta_se_incluye_con_aviso_y_numero_de_fila(self):
        d = df(["Jugador", "Sanción"], [["Perez", "1 fecha"], ["", "3 fechas"], ["Lopez", None]])
        filas, avisos = bol.filas_desde_planilla(d)
        assert len(filas) == 3
        assert any("Fila 3" in a and "jugador" in a for a in avisos)
        assert any("Fila 4" in a and "sancion" in a for a in avisos)

    def test_numeros_enteros_no_traen_punto_cero(self):
        d = df(["Jugador", "Sanción", "Artículo"], [["Perez", 3.0, 186.0]])
        f = bol.filas_desde_planilla(d)[0][0]
        assert (f["sancion"], f["articulo"]) == ("3", "186")

    def test_valores_largos_se_recortan_con_aviso(self):
        d = df(["Jugador", "Sanción"], [["x" * 200, "1 fecha"]])
        filas, avisos = bol.filas_desde_planilla(d)
        assert len(filas[0]["jugador"]) == 150 and any("recort" in a for a in avisos)

    @pytest.mark.parametrize("cabecera", [["Club", "Partido"], ["Jugador", "Club"], ["Sanción", "Club"]])
    def test_sin_columnas_obligatorias_da_error_claro(self, cabecera):
        with pytest.raises(ValueError, match="jugador y sanción"):
            bol.filas_desde_planilla(df(cabecera, [["a", "b"]]))

    def test_planilla_sin_sancionados(self):
        with pytest.raises(ValueError, match="no tiene sancionados"):
            bol.filas_desde_planilla(df(["Jugador", "Sanción"], [[None, None]]))

    def test_demasiadas_filas(self, monkeypatch):
        monkeypatch.setattr(bol, "IMPORT_FILAS_MAX", 2)
        with pytest.raises(ValueError, match="máximo"):
            bol.filas_desde_planilla(df(["Jugador", "Sanción"], [["a", "1"], ["b", "1"], ["c", "1"]]))


class TestEndpointImportar:
    def test_devuelve_filas_de_un_xlsx_sin_guardar_nada(self, app, admin):
        contenido = xlsx(["JUGADOR", "DNI", "CLUB", "SANCIÓN"], [["Perez Juan", "11.111.111", "Brandsen", "3 fechas"]])
        r = importar(admin, contenido)
        assert r.status_code == 200
        j = r.get_json()
        assert j["filas"][0]["jugador"] == "Perez Juan" and j["avisos"] == []
        assert "11.111.111" not in r.get_data(as_text=True)
        assert boletines(app) == []

    def test_acepta_csv(self, admin):
        r = importar(admin, "Jugador,Sanción\nPerez,1 fecha\n".encode(), nombre="s.csv")
        assert r.status_code == 200 and r.get_json()["filas"][0]["sancion"] == "1 fecha"

    def test_google_sheets(self, admin, monkeypatch):
        monkeypatch.setattr(vistas, "_leer_sheet", lambda url: b"Jugador,Sanci\xc3\xb3n\nGomez,2 fechas\n")
        r = importar(admin, sheets_url="https://docs.google.com/spreadsheets/d/abc123/edit")
        assert r.status_code == 200 and r.get_json()["filas"][0]["jugador"] == "Gomez"

    def test_sheets_invalido_da_error(self, admin):
        r = importar(admin, sheets_url="https://evil.example/x")
        assert r.status_code == 400 and "inválida" in r.get_json()["error"]

    @pytest.mark.parametrize("contenido,nombre", [
        (b"no soy un excel", "s.xlsx"),
        (b"%PDF-1.4 hola", "s.pdf"),
        (b"", "s.csv"),
    ])
    def test_archivos_invalidos(self, admin, contenido, nombre):
        r = importar(admin, contenido, nombre=nombre)
        assert r.status_code == 400 and r.get_json()["error"]

    def test_sin_archivo_ni_enlace(self, admin):
        r = importar(admin)
        assert r.status_code == 400

    def test_columnas_faltantes_dan_error_legible(self, admin):
        r = importar(admin, xlsx(["Club", "Partido"], [["a", "b"]]))
        assert r.status_code == 400 and "JUGADOR" in r.get_json()["error"]

    def test_solo_admin(self, app, cliente):
        assert cliente.post(RUTA_IMPORT).status_code in (302, 400, 401, 403)
        _crear_usuario(app, "per2@test.local", "periodista")
        _login(cliente, "per2@test.local")
        r = cliente.post(RUTA_IMPORT, data={"archivo": (io.BytesIO(b"x"), "s.csv")},
                         content_type="multipart/form-data")
        assert r.status_code in (302, 400, 401, 403)

    def test_exige_csrf(self, admin):
        r = admin.post(RUTA_IMPORT, data={"archivo": (io.BytesIO(b"Jugador,Sanci\xc3\xb3n\na,b\n"), "s.csv")},
                       content_type="multipart/form-data")
        assert r.status_code in (400, 403)

    def test_el_formulario_trae_el_panel_de_importacion(self, admin):
        html = admin.get(RUTA).get_data(as_text=True)
        assert "Importar desde Excel" in html and "/boletin/importar_sanciones" in html
