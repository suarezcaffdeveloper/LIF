"""Publicación de noticias: sanitizado de HTML, validaciones e imagen."""
import io

import pytest

from app.database.db import db
from app.models.models import Noticia, Usuario
from app.utils.sanitizar import sanear_html
from conftest import _crear_usuario, _login, token_de

RUTA = "/cargar_noticia"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

ATAQUES = [
    '<script>alert(1)</script>',
    '<img src=x onerror=alert(1)>',
    '<a href="javascript:alert(1)">clic</a>',
    '<a href="JaVaScRiPt:alert(1)">clic</a>',
    '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a>',
    '<iframe src="https://evil.example"></iframe>',
    '<svg onload=alert(1)>',
    '<body onload=alert(1)>',
    '<p onclick="alert(1)">hola</p>',
    '<style>body{display:none}</style>',
    '<form action="https://evil.example"><input name=x></form>',
    '<object data="x"></object><embed src="x">',
    '<meta http-equiv="refresh" content="0;url=https://evil.example">',
    '<math><mi xlink:href="javascript:alert(1)">x</mi></math>',
    '<img src="javascript:alert(1)">',
    '<div style="background:url(javascript:alert(1))">x</div>',
]
PELIGROSO = ("<script", "onerror", "onload", "onclick", "javascript:", "<iframe", "<svg", "<style",
             "<form", "<object", "<embed", "<meta", "data:text", "<math", "style=")


@pytest.fixture(autouse=True)
def cloudinary_falso(monkeypatch):
    monkeypatch.setattr("cloudinary.uploader.upload",
                        lambda archivo, **kw: {"secure_url": "https://res.cloudinary.com/x/image/upload/v1/n.png"})


def publicar(c, **extra):
    d = {"csrf_token": token_de(c, RUTA), "titulo": "Gran victoria", "contenido": "<p>Ganamos</p>", "categoria": "Liga"}
    d.update(extra)
    return c.post(RUTA, data=d, content_type="multipart/form-data")


def noticias(app):
    with app.app_context():
        return Noticia.query.order_by(Noticia.id_noticia).all()


class TestSanitizado:
    @pytest.mark.parametrize("ataque", ATAQUES)
    def test_sanear_html_elimina_vectores_de_xss(self, ataque):
        limpio = sanear_html(f"<p>antes</p>{ataque}<p>después</p>").lower()
        for malo in PELIGROSO:
            assert malo not in limpio, (ataque, limpio)
        assert "antes" in limpio and "después" in limpio

    def test_conserva_formato_legitimo(self):
        html = '<p>Hola <strong>mundo</strong> <em>x</em></p><ul><li>uno</li></ul><a href="https://ok.com/a">link</a>'
        limpio = sanear_html(html)
        assert "<strong>mundo</strong>" in limpio and "<li>uno</li>" in limpio
        assert 'href="https://ok.com/a"' in limpio
        assert 'rel="noopener noreferrer nofollow"' in limpio

    def test_vacio_y_none(self):
        assert sanear_html(None) == "" and sanear_html("") == ""

    @pytest.mark.parametrize("ataque", ATAQUES)
    def test_se_guarda_sanitizado(self, app, admin, ataque):
        publicar(admin, contenido=f"<p>ok</p>{ataque}")
        guardado = noticias(app)[0].contenido.lower()
        for malo in PELIGROSO:
            assert malo not in guardado, (ataque, guardado)

    @pytest.mark.parametrize("ataque", ATAQUES)
    def test_contenido_viejo_peligroso_se_sanea_al_mostrar(self, app, cliente, ataque):
        """Noticias guardadas antes de esta defensa no pueden ejecutar scripts."""
        _crear_usuario(app, "autor@test.local", "periodista")
        with app.app_context():
            autor = Usuario.query.filter_by(email="autor@test.local").one()
            n = Noticia(titulo="Vieja", contenido=f"<p>INICIOXX</p>{ataque}<p>FINXX</p>",
                        id_autor=autor.id_usuario, slug="vieja")
            db.session.add(n)
            db.session.commit()
            nid = n.id_noticia
        html = cliente.get(f"/noticia/{nid}").get_data(as_text=True).lower()
        cuerpo = html.split("inicioxx", 1)[1].split("finxx", 1)[0]
        for malo in PELIGROSO:
            assert malo not in cuerpo, (ataque, malo, cuerpo)

    def test_titulo_con_html_se_escapa(self, app, admin):
        publicar(admin, titulo="<script>alert(1)</script> Gol")
        html = admin.get(f"/noticia/{noticias(app)[0].id_noticia}").get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html


class TestValidaciones:
    def test_publicacion_valida(self, app, admin):
        r = publicar(admin)
        assert r.status_code == 302
        n = noticias(app)[0]
        assert (n.titulo, n.categoria, n.slug) == ("Gran victoria", "Liga", "gran-victoria")

    @pytest.mark.parametrize("campo,valor", [
        ("titulo", ""), ("titulo", "   "), ("contenido", ""), ("contenido", "   "),
        ("contenido", "<script>alert(1)</script>"),  # queda vacío tras sanear
        ("titulo", "t" * 301), ("categoria", "c" * 101), ("contenido", "x" * 50_001),
    ])
    def test_datos_invalidos_no_publican(self, app, admin, campo, valor):
        r = publicar(admin, **{campo: valor})
        assert r.status_code == 200 and noticias(app) == []

    def test_error_conserva_lo_escrito(self, admin):
        r = publicar(admin, titulo="Mi título", contenido="")
        assert 'value="Mi título"' in r.get_data(as_text=True)

    def test_campos_ausentes_no_dan_500(self, admin):
        r = admin.post(RUTA, data={"csrf_token": token_de(admin, RUTA)})
        assert r.status_code == 200

    def test_titulo_repetido_no_rompe(self, app, admin):
        publicar(admin)
        publicar(admin)
        assert [n.slug for n in noticias(app)] == ["gran-victoria", "gran-victoria-2"]

    def test_titulo_sin_letras_tiene_slug(self, app, admin):
        publicar(admin, titulo="⚽⚽⚽")
        publicar(admin, titulo="🏆🏆")
        assert [n.slug for n in noticias(app)] == ["noticia", "noticia-2"]

    def test_normaliza_espacios_del_titulo(self, app, admin):
        publicar(admin, titulo="  Gran    victoria  ")
        assert noticias(app)[0].titulo == "Gran victoria"

    def test_falla_la_base_no_filtra_detalles(self, admin, monkeypatch):
        from app.routes import views as v
        monkeypatch.setattr(v, "_slug_noticia_unico", lambda t: (_ for _ in ()).throw(RuntimeError("SECRETO-BD")))
        r = publicar(admin)
        assert "SECRETO-BD" not in r.get_data(as_text=True)


class TestImagen:
    def test_imagen_valida(self, app, admin):
        publicar(admin, imagen=(io.BytesIO(PNG), "p.png"))
        assert noticias(app)[0].imagen_url.startswith("https://res.cloudinary.com/")

    def test_sin_imagen(self, app, admin):
        publicar(admin)
        assert noticias(app)[0].imagen_url is None

    @pytest.mark.parametrize("nombre,contenido", [
        ("p.png", b"<?php system($_GET[0]); ?>"),          # extensión falsa
        ("p.svg", PNG), ("p.html", PNG), ("p.exe", PNG), ("p.png.php", PNG), ("p", PNG),
        ("p.gif", b"GIF89a" + b"\x00" * 64),
    ])
    def test_imagen_invalida_no_publica(self, app, admin, nombre, contenido):
        r = publicar(admin, imagen=(io.BytesIO(contenido), nombre))
        assert r.status_code == 200 and noticias(app) == []

    def test_imagen_demasiado_grande(self, app, admin):
        grande = PNG + b"0" * (5 * 1024 * 1024)
        r = publicar(admin, imagen=(io.BytesIO(grande), "g.png"))
        assert r.status_code == 200 and noticias(app) == []

    def test_imagen_de_4mb_si_se_acepta(self, app, admin):
        r = publicar(admin, imagen=(io.BytesIO(PNG + b"0" * (4 * 1024 * 1024)), "g.png"))
        assert r.status_code == 302

    def test_falla_cloudinary_no_publica_y_no_filtra(self, app, admin, monkeypatch):
        def roto(*a, **k):
            raise RuntimeError("CLAVE-CLOUDINARY-SECRETA")
        monkeypatch.setattr("cloudinary.uploader.upload", roto)
        r = publicar(admin, imagen=(io.BytesIO(PNG), "p.png"))
        assert r.status_code == 200 and noticias(app) == []
        assert "CLAVE-CLOUDINARY" not in r.get_data(as_text=True)

    def test_el_nombre_en_cloudinary_no_lo_controla_el_usuario(self, admin, monkeypatch):
        vistos = []
        monkeypatch.setattr("cloudinary.uploader.upload",
                            lambda archivo, **kw: vistos.append(kw) or {"secure_url": "https://res.cloudinary.com/x/n.png"})
        publicar(admin, titulo="../../etc/passwd", imagen=(io.BytesIO(PNG), "../../x.png"))
        assert "public_id" not in vistos[0]


class TestPermisos:
    def test_periodista_puede_publicar(self, app, periodista):
        assert publicar(periodista).status_code == 302
        assert len(noticias(app)) == 1

    def test_usuario_comun_no(self, app):
        _crear_usuario(app, "u@test.local", "usuario")
        c = app.test_client()
        _login(c, "u@test.local")
        r = c.post(RUTA, data={"csrf_token": token_de(c), "titulo": "x", "contenido": "y"})
        assert r.status_code == 302 and noticias(app) == []

    def test_anonimo_no(self, app, cliente):
        r = cliente.post(RUTA, data={"csrf_token": token_de(cliente), "titulo": "x", "contenido": "y"})
        assert r.status_code == 302 and noticias(app) == []
