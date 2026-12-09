"""Carga de videos: solo YouTube, URL canónica y render seguro."""
import pytest

from app.database.db import db
from app.models.models import Usuario, Video
from app.utils.videos import url_canonica, video_embed, video_enlace, youtube_id_valido
from conftest import _crear_usuario, _login, token_de

RUTA = "/cargar_video"
ID = "dQw4w9WgXcQ"
CANON = f"https://www.youtube.com/watch?v={ID}"

VALIDAS = [
    f"https://www.youtube.com/watch?v={ID}",
    f"http://youtube.com/watch?v={ID}&t=10s",
    f"https://m.youtube.com/watch?v={ID}",
    f"https://youtu.be/{ID}",
    f"https://youtu.be/{ID}?si=abc",
    f"https://www.youtube.com/embed/{ID}",
    f"https://www.youtube.com/shorts/{ID}",
    f"https://www.youtube-nocookie.com/embed/{ID}",
    f"  https://youtu.be/{ID}  ",
]
INVALIDAS = [
    "", "   ", "hola", "javascript:alert(1)", f"javascript://youtube.com/%0aalert(1)//watch?v={ID}",
    "data:text/html,<script>alert(1)</script>", f"ftp://youtube.com/watch?v={ID}",
    f"https://evil.com/watch?v={ID}", f"https://youtube.com.evil.com/watch?v={ID}",
    f"https://evil.com/?u=https://youtube.com/watch?v={ID}", f"https://youtu.be.evil.com/{ID}",
    f"https://user@evil.com@youtube.com/watch?v={ID}x", "https://www.youtube.com/watch?v=corto",
    "https://www.youtube.com/watch?v=" + "a" * 12, "https://www.youtube.com/watch",
    "https://www.youtube.com/", "https://youtu.be/", "https://vimeo.com/123456",
    f"https://www.youtube.com/watch?v={ID}\"onload=\"alert(1)", "https://www.youtube.com/embed/../x",
    "x" * 600, None, 5, ["a"],
]


class TestUtilidades:
    @pytest.mark.parametrize("url", VALIDAS)
    def test_urls_validas(self, url):
        assert youtube_id_valido(url) == ID
        assert url_canonica(url) == CANON

    @pytest.mark.parametrize("url", INVALIDAS)
    def test_urls_invalidas(self, url):
        assert youtube_id_valido(url) is None
        assert url_canonica(url) is None
        assert video_embed(url) == "about:blank"
        assert video_enlace(url) == "#"

    def test_filtros_producen_solo_urls_de_youtube(self):
        assert video_embed(CANON) == f"https://www.youtube.com/embed/{ID}"
        assert video_enlace(f"https://youtu.be/{ID}") == CANON


def publicar(c, **extra):
    d = {"csrf_token": token_de(c, RUTA), "titulo_video": "Resumen", "url": CANON,
         "descripcion": "Goles", "jornada_jugada": "3"}
    d.update(extra)
    return c.post(RUTA, data=d)


def videos(app):
    with app.app_context():
        return Video.query.order_by(Video.id_video).all()


class TestCarga:
    def test_alta_valida(self, app, admin):
        assert publicar(admin).status_code == 302
        v = videos(app)[0]
        assert (v.titulo_video, v.url, v.descripcion, v.jornada_jugada) == ("Resumen", CANON, "Goles", 3)

    @pytest.mark.parametrize("url", VALIDAS)
    def test_guarda_siempre_la_url_canonica(self, app, admin, url):
        publicar(admin, url=url)
        assert videos(app)[0].url == CANON

    @pytest.mark.parametrize("url", INVALIDAS[:-3])
    def test_url_invalida_no_se_guarda(self, app, admin, url):
        r = publicar(admin, url=url)
        assert r.status_code == 200 and videos(app) == []

    def test_jornada_y_descripcion_opcionales(self, app, admin):
        publicar(admin, jornada_jugada="", descripcion="")
        v = videos(app)[0]
        assert v.jornada_jugada is None and v.descripcion is None

    @pytest.mark.parametrize("campo,valor", [
        ("titulo_video", ""), ("titulo_video", "   "), ("titulo_video", "t" * 301),
        ("descripcion", "d" * 5001),
        ("jornada_jugada", "abc"), ("jornada_jugada", "0"), ("jornada_jugada", "-1"),
        ("jornada_jugada", "100"), ("jornada_jugada", "1.5"), ("jornada_jugada", "²"),
        ("jornada_jugada", "99999999999999999999"),
    ])
    def test_datos_invalidos_no_guardan(self, app, admin, campo, valor):
        r = publicar(admin, **{campo: valor})
        assert r.status_code == 200 and videos(app) == []

    def test_error_conserva_lo_escrito(self, admin):
        r = publicar(admin, url="https://evil.com/x", titulo_video="Mi título")
        assert 'value="Mi título"' in r.get_data(as_text=True)

    def test_campos_ausentes_no_dan_500(self, admin):
        assert admin.post(RUTA, data={"csrf_token": token_de(admin, RUTA)}).status_code == 200

    def test_falla_la_base_no_filtra(self, admin, monkeypatch):
        from app.routes import views as v
        monkeypatch.setattr(v, "Video", lambda **k: (_ for _ in ()).throw(RuntimeError("SECRETO-BD")))
        assert "SECRETO-BD" not in publicar(admin).get_data(as_text=True)

    def test_periodista_puede(self, app, periodista):
        assert publicar(periodista).status_code == 302 and len(videos(app)) == 1

    def test_usuario_comun_y_anonimo_no(self, app, cliente):
        r = cliente.post(RUTA, data={"csrf_token": token_de(cliente), "titulo_video": "x", "url": CANON})
        assert r.status_code == 302 and videos(app) == []
        _crear_usuario(app, "u@test.local", "usuario")
        c = app.test_client()
        _login(c, "u@test.local")
        r = c.post(RUTA, data={"csrf_token": token_de(c), "titulo_video": "x", "url": CANON})
        assert r.status_code == 302 and videos(app) == []


class TestRenderSeguro:
    """Filas viejas con URLs maliciosas no deben llegar a un iframe ni a un href."""

    def _video_viejo(self, app, url):
        _crear_usuario(app, "autor@test.local", "periodista")
        with app.app_context():
            autor = Usuario.query.filter_by(email="autor@test.local").one()
            db.session.add(Video(titulo_video="Viejo", url=url, id_autor=autor.id_usuario))
            db.session.commit()

    @pytest.mark.parametrize("url", ["javascript:alert(1)", "https://evil.example/x",
                                     'https://www.youtube.com/watch?v=" onload="alert(1)'])
    @pytest.mark.parametrize("pagina", ["/videos", "/"])
    def test_url_peligrosa_no_llega_al_html(self, app, cliente, url, pagina):
        self._video_viejo(app, url)
        r = cliente.get(pagina)
        html = r.get_data(as_text=True).lower()
        assert r.status_code == 200
        assert "javascript:alert" not in html and "evil.example" not in html and 'onload="alert' not in html

    def test_url_valida_se_embebe(self, app, cliente):
        self._video_viejo(app, f"https://youtu.be/{ID}")
        assert f"https://www.youtube.com/embed/{ID}" in cliente.get("/videos").get_data(as_text=True)
