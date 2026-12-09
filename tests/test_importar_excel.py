"""Importación masiva de jugadores desde Excel/CSV/Google Sheets."""
import io
import zipfile

import openpyxl
import pytest
import requests

from app.database.db import db
from app.models.models import Equipo, Jugador, JugadorEquipo
from app.routes import views as v
from conftest import token_de

RUTA = "/importar_jugadores_excel"
CABECERA = "numero_carnet,nombre,apellido,club,categoria,fecha_nacimiento\n"


def subir(admin, contenido, nombre="j.csv", **extra):
    if isinstance(contenido, str):
        contenido = contenido.encode("utf-8")
    d = {"csrf_token": token_de(admin, RUTA), "fuente": "archivo", "archivo": (io.BytesIO(contenido), nombre)}
    d.update(extra)
    return admin.post(RUTA, data=d, content_type="multipart/form-data", follow_redirects=True)


def xlsx(filas, cabecera=("numero_carnet", "nombre", "apellido", "club", "categoria", "fecha_nacimiento")):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(cabecera))
    for f in filas:
        ws.append(list(f))
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def jugadores(app):
    with app.app_context():
        return {j.numero_carnet: (j.nombre, j.apellido) for j in Jugador.query.all()}


class TestCSV:
    def test_importa_filas_validas(self, app, admin, crear_club):
        crear_club("Club Uno")
        r = subir(admin, CABECERA + "1,Ana,Gómez,Club Uno,,2000-01-02\n2,Beto,Ruiz,club uno,,03/04/1999\n")
        assert r.status_code == 200
        assert jugadores(app) == {1: ("Ana", "Gómez"), 2: ("Beto", "Ruiz")}

    def test_asigna_equipo_si_existe(self, app, admin, crear_club):
        cid = crear_club("Club Uno")
        with app.app_context():
            db.session.add(Equipo(club_id=cid, categoria="Primera"))
            db.session.commit()
        subir(admin, CABECERA + "1,Ana,Gómez,Club Uno,primera,\n")
        with app.app_context():
            assert JugadorEquipo.query.count() == 1

    def test_existente_se_omite(self, app, admin, crear_club):
        crear_club("Club Uno")
        subir(admin, CABECERA + "1,Ana,Gómez,Club Uno,,\n")
        r = subir(admin, CABECERA + "1,Ana,Gómez,Club Uno,,\n")
        assert "1 omitidos" in r.get_data(as_text=True)
        assert len(jugadores(app)) == 1

    def test_celdas_vacias_no_crean_jugador_nan(self, app, admin, crear_club):
        crear_club("Club Uno")
        subir(admin, CABECERA + "1,,Gómez,Club Uno,,\n2,Ana,,Club Uno,,\n,Beto,Ruiz,Club Uno,,\n")
        assert jugadores(app) == {}

    @pytest.mark.parametrize("carnet", ["abc", "-3", "0", "1.5", "100000000", "99999999999999"])
    def test_carnets_invalidos_se_omiten(self, app, admin, crear_club, carnet):
        crear_club("Club Uno")
        r = subir(admin, CABECERA + f"{carnet},Ana,Gómez,Club Uno,,\n")
        assert r.status_code == 200 and jugadores(app) == {}

    def test_nombre_demasiado_largo(self, app, admin, crear_club):
        crear_club("Club Uno")
        subir(admin, CABECERA + f"1,{'n' * 101},Gómez,Club Uno,,\n")
        assert jugadores(app) == {}

    def test_club_inexistente_o_de_baja(self, app, admin, crear_club):
        crear_club("Baja", activo=False)
        r = subir(admin, CABECERA + "1,Ana,Gómez,Baja,,\n2,Beto,Ruiz,Fantasma,,\n")
        assert jugadores(app) == {} and "no encontrado" in r.get_data(as_text=True)

    def test_fecha_invalida_carga_sin_fecha(self, app, admin, crear_club):
        crear_club("Club Uno")
        subir(admin, CABECERA + "1,Ana,Gómez,Club Uno,,31-31-2000\n2,Beto,Ruiz,Club Uno,,1800-01-01\n")
        with app.app_context():
            assert [j.fecha_nacimiento for j in Jugador.query.order_by(Jugador.numero_carnet)] == [None, None]

    def test_duplicado_de_nombre_en_el_club_no_tumba_el_resto(self, app, admin, crear_club):
        crear_club("Club Uno")
        r = subir(admin, CABECERA + "1,Ana,Gómez,Club Uno,,\n2,Ana,Gómez,Club Uno,,\n3,Beto,Ruiz,Club Uno,,\n")
        assert set(jugadores(app)) == {1, 3}
        assert "Traceback" not in r.get_data(as_text=True)

    def test_columnas_faltantes(self, app, admin):
        r = subir(admin, "numero_carnet,nombre\n1,Ana\n")
        assert "no tiene las columnas" in r.get_data(as_text=True)

    def test_html_en_celdas_se_escapa(self, app, admin, crear_club):
        crear_club("Club Uno")
        r = subir(admin, CABECERA + "1,Ana,Gómez,<script>alert(1)</script>,,\n")
        assert "<script>alert(1)</script>" not in r.get_data(as_text=True)

    def test_no_se_filtran_excepciones(self, app, admin, monkeypatch):
        monkeypatch.setattr(v.pd, "read_csv", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("SECRETO-INTERNO")))
        r = subir(admin, CABECERA + "1,Ana,Gómez,Club Uno,,\n")
        assert "SECRETO-INTERNO" not in r.get_data(as_text=True)


class TestArchivoInvalido:
    def test_sin_archivo(self, admin):
        d = {"csrf_token": token_de(admin, RUTA), "fuente": "archivo"}
        r = admin.post(RUTA, data=d, follow_redirects=True)
        assert "Debe seleccionar un archivo" in r.get_data(as_text=True)

    def test_vacio(self, admin):
        assert "vac" in subir(admin, b"").get_data(as_text=True)

    @pytest.mark.parametrize("nombre", ["j.xls", "j.txt", "j.exe", "j.csv.php", "j"])
    def test_extension_no_permitida(self, admin, nombre):
        assert "Formato no soportado" in subir(admin, CABECERA, nombre=nombre).get_data(as_text=True)

    def test_csv_binario(self, admin):
        assert "no es un CSV" in subir(admin, b"\x00\x01\x02" * 100).get_data(as_text=True)

    def test_xlsx_falso(self, admin):
        assert "no es un Excel" in subir(admin, b"esto no es un zip", nombre="j.xlsx").get_data(as_text=True)

    def test_zip_que_no_es_excel(self, admin):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("a.txt", "hola")
        r = subir(admin, b.getvalue(), nombre="j.xlsx")
        assert r.status_code == 200 and "Traceback" not in r.get_data(as_text=True)

    def test_zip_bomb(self, admin):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("relleno.bin", b"\x00" * (v.IMPORT_MAX_DESCOMPRIMIDO + 1024))
        assert len(b.getvalue()) < v.IMPORT_MAX_BYTES
        assert "demasiado grande" in subir(admin, b.getvalue(), nombre="j.xlsx").get_data(as_text=True)

    def test_archivo_mayor_al_limite(self, admin):
        grande = CABECERA + ("1,Ana,Gómez,Club Uno,,\n" * 100000)
        assert len(grande) > v.IMPORT_MAX_BYTES
        assert "supera el m" in subir(admin, grande).get_data(as_text=True)

    def test_demasiadas_filas(self, admin):
        filas = "".join(f"{i},A,B,C,,\n" for i in range(1, v.IMPORT_MAX_FILAS + 5))
        assert "2000 filas" in subir(admin, CABECERA + filas).get_data(as_text=True)


class TestXlsx:
    def test_importa_xlsx_con_carnets_numericos(self, app, admin, crear_club):
        crear_club("Club Uno")
        subir(admin, xlsx([(7, "Ana", "Gómez", "Club Uno", None, None),
                           (8.0, "Beto", "Ruiz", "Club Uno", None, None)]), nombre="j.xlsx")
        assert set(jugadores(app)) == {7, 8}

    def test_xlsx_con_filas_vacias_y_nan(self, app, admin, crear_club):
        crear_club("Club Uno")
        subir(admin, xlsx([(7, None, "Gómez", "Club Uno", None, None)]), nombre="j.xlsx")
        assert jugadores(app) == {}


class FakeResp:
    def __init__(self, contenido, status=200):
        self._c, self.status_code = contenido, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("boom")

    def iter_content(self, n):
        for i in range(0, len(self._c), n):
            yield self._c[i:i + n]


class TestSheets:
    def enviar(self, admin, url):
        return admin.post(RUTA, data={"csrf_token": token_de(admin, RUTA), "fuente": "sheets", "sheets_url": url},
                          follow_redirects=True)

    @pytest.mark.parametrize("url", ["", "http://evil.com/x", "https://docs.google.com/otra/cosa",
                                     "http://169.254.169.254/spreadsheets/d/../"])
    def test_url_invalida(self, admin, monkeypatch, url):
        llamadas = []
        monkeypatch.setattr(v.requests, "get", lambda *a, **k: llamadas.append(a))
        assert "URL de Google Sheets inv" in self.enviar(admin, url).get_data(as_text=True)
        assert llamadas == []

    def test_solo_se_consulta_docs_google_con_timeout(self, app, admin, crear_club, monkeypatch):
        crear_club("Club Uno")
        vistas = []

        def falso(url, **kw):
            vistas.append((url, kw))
            return FakeResp((CABECERA + "1,Ana,Gómez,Club Uno,,\n").encode())

        monkeypatch.setattr(v.requests, "get", falso)
        self.enviar(admin, "http://otro.com/spreadsheets/d/ABC-123/edit?gid=5")
        url, kw = vistas[0]
        assert url == "https://docs.google.com/spreadsheets/d/ABC-123/export?format=csv&gid=5"
        assert kw["timeout"] == v.IMPORT_TIMEOUT
        assert set(jugadores(app)) == {1}

    def test_error_de_red_no_filtra_detalles(self, admin, monkeypatch):
        def roto(*a, **k):
            raise requests.ConnectionError("HOST-INTERNO-10.0.0.1")
        monkeypatch.setattr(v.requests, "get", roto)
        r = self.enviar(admin, "https://docs.google.com/spreadsheets/d/ABC/edit")
        html = r.get_data(as_text=True)
        assert "HOST-INTERNO" not in html and "No se pudo leer la hoja" in html

    def test_respuesta_enorme_se_corta(self, admin, monkeypatch):
        monkeypatch.setattr(v.requests, "get", lambda *a, **k: FakeResp(b"a" * (v.IMPORT_MAX_BYTES + 10)))
        r = self.enviar(admin, "https://docs.google.com/spreadsheets/d/ABC/edit")
        assert "supera el m" in r.get_data(as_text=True)

    def test_http_error(self, admin, monkeypatch):
        monkeypatch.setattr(v.requests, "get", lambda *a, **k: FakeResp(b"", 403))
        r = self.enviar(admin, "https://docs.google.com/spreadsheets/d/ABC/edit")
        assert "No se pudo leer la hoja" in r.get_data(as_text=True)
