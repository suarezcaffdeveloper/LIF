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


# --------------------------------------------------------------------------
# Videos propios (Cloudflare R2): subida directa, validación, edición y baja
# --------------------------------------------------------------------------
import json  # noqa: E402

from app.utils import videos_r2  # noqa: E402

BASE = "https://videos.test.local"


@pytest.fixture
def r2(monkeypatch):
    """R2 configurado y simulado: guarda en un dict lo que 'existe' en el bucket."""
    for k, v in {"R2_ACCOUNT_ID": "acc", "R2_ACCESS_KEY_ID": "k", "R2_SECRET_ACCESS_KEY": "s",
                 "R2_BUCKET": "b", "R2_PUBLIC_URL": BASE}.items():
        monkeypatch.setenv(k, v)
    bucket = {}
    borrados = []

    class Falso:
        def generate_presigned_url(self, op, Params, ExpiresIn):
            return f"https://acc.r2.test/{Params['Key']}?firma=1"

        def head_object(self, Bucket, Key):
            if Key not in bucket:
                raise KeyError(Key)
            return {"ContentLength": bucket[Key]}

        def delete_object(self, Bucket, Key):
            borrados.append(Key)
            bucket.pop(Key, None)

    monkeypatch.setattr(videos_r2, "_cliente", lambda: Falso())
    bucket["borrados"] = borrados  # acceso cómodo desde los tests
    return bucket


def firmar(c, **datos):
    d = {"tipo_mime": "video/mp4", "tamano": 1000}
    d.update(datos)
    return c.post("/video/firmar", data=json.dumps(d), content_type="application/json",
                  headers={"X-CSRFToken": token_de(c, RUTA)})


def clave_nueva(r2, tamano=1000, ext="mp4"):
    clave = f"{videos_r2.prefijo()}{'ab' * 16}.{ext}"
    r2[clave] = tamano
    return clave


class TestFirmaDeSubida:
    def test_admin_y_periodista_obtienen_url(self, r2, admin, periodista):
        for c in (admin, periodista):
            r = firmar(c)
            assert r.status_code == 200
            d = r.get_json()
            assert d["clave"].startswith(videos_r2.prefijo()) and d["clave"].endswith(".mp4")
            assert d["url"].startswith("https://acc.r2.test/")

    def test_poster_jpeg(self, r2, admin):
        d = firmar(admin, tipo_mime="image/jpeg", tamano=1000, poster=True).get_json()
        assert d["clave"].endswith(".jpg")

    @pytest.mark.parametrize("extra", [
        {"tipo_mime": "application/x-msdownload"}, {"tipo_mime": "text/html"},
        {"tipo_mime": "image/jpeg"},            # JPEG pero no como video
        {"tamano": 200 * 1024 * 1024 + 1}, {"tamano": 0}, {"tamano": -5}, {"tamano": "10"},
        {"tamano": True}, {"tamano": None},
    ])
    def test_rechaza_tipo_o_tamano_invalido(self, r2, admin, extra):
        assert firmar(admin, **extra).status_code == 400

    def test_poster_solo_jpeg_y_chico(self, r2, admin):
        assert firmar(admin, tipo_mime="video/mp4", poster=True).status_code == 400
        assert firmar(admin, tipo_mime="image/jpeg", poster=True, tamano=600 * 1024).status_code == 400

    def test_usuario_comun_y_anonimo_no(self, app, r2, cliente):
        assert cliente.post("/video/firmar", json={"tipo_mime": "video/mp4", "tamano": 10}).status_code in (302, 400, 401, 403)
        _crear_usuario(app, "u@test.local", "usuario")
        c = app.test_client()
        _login(c, "u@test.local")
        r = c.post("/video/firmar", json={"tipo_mime": "video/mp4", "tamano": 10},
                   headers={"X-CSRFToken": token_de(c)})
        assert r.status_code in (302, 401, 403)  # un rol 'usuario' ya no puede iniciar sesión

    def test_sin_csrf_no_firma(self, r2, admin):
        r = admin.post("/video/firmar", json={"tipo_mime": "video/mp4", "tamano": 10})
        assert r.status_code in (400, 403)

    def test_sin_credenciales_esta_deshabilitado(self, admin, monkeypatch):
        monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
        assert firmar(admin).status_code == 400
        assert "name=\"clave_archivo\"" in admin.get(RUTA).get_data(as_text=True)  # el form sigue, solo YouTube
        assert "Subir un video" not in admin.get(RUTA).get_data(as_text=True)


class TestAltaArchivo:
    def alta(self, c, **extra):
        d = {"csrf_token": token_de(c, RUTA), "tipo": "archivo", "titulo_video": "Nota",
             "jornada_jugada": "2"}
        d.update(extra)
        return c.post(RUTA, data=d)

    def test_alta_valida(self, app, r2, periodista):
        clave = clave_nueva(r2)
        poster = clave_nueva(r2, 500, "jpg").replace("ab" * 16, "cd" * 16)
        r2[poster] = 500
        assert self.alta(periodista, clave_archivo=clave, clave_poster=poster).status_code == 302
        v = videos(app)[0]
        assert (v.tipo, v.url, v.poster_url, v.tamano_bytes) == (
            "archivo", f"{BASE}/{clave}", f"{BASE}/{poster}", 1000)

    def test_poster_opcional(self, app, r2, admin):
        self.alta(admin, clave_archivo=clave_nueva(r2))
        assert videos(app)[0].poster_url is None

    @pytest.mark.parametrize("clave", [
        "", "videos/otra-liga/" + "ab" * 16 + ".mp4", "../../etc/passwd", "videos/lif/x.mp4",
        "videos/lif/" + "ab" * 16 + ".exe", "videos/lif/" + "ab" * 16 + ".jpg",
        "https://evil.com/a.mp4", "x" * 400,
    ])
    def test_clave_invalida(self, app, r2, admin, clave):
        assert self.alta(admin, clave_archivo=clave).status_code == 200 and videos(app) == []

    def test_objeto_inexistente(self, app, r2, admin):
        clave = f"{videos_r2.prefijo()}{'ef' * 16}.mp4"
        assert self.alta(admin, clave_archivo=clave).status_code == 200 and videos(app) == []

    def test_objeto_demasiado_grande_se_borra(self, app, r2, admin):
        clave = clave_nueva(r2, tamano=200 * 1024 * 1024 + 1)
        assert self.alta(admin, clave_archivo=clave).status_code == 200
        assert videos(app) == [] and clave in r2["borrados"]

    def test_mismo_archivo_dos_veces(self, app, r2, admin):
        clave = clave_nueva(r2)
        self.alta(admin, clave_archivo=clave)
        assert self.alta(admin, clave_archivo=clave).status_code == 200 and len(videos(app)) == 1

    def test_error_de_datos_limpia_lo_subido(self, app, r2, admin):
        clave = clave_nueva(r2)
        assert self.alta(admin, clave_archivo=clave, titulo_video="").status_code == 200
        assert videos(app) == [] and clave in r2["borrados"]

    def test_sin_r2_configurado(self, app, admin, monkeypatch):
        monkeypatch.delenv("R2_PUBLIC_URL", raising=False)
        assert self.alta(admin, clave_archivo=f"{videos_r2.prefijo()}{'ab' * 16}.mp4").status_code == 200
        assert videos(app) == []


class TestRenderArchivo:
    def _crear(self, app, r2, url=None, poster=None):
        _crear_usuario(app, "autor@test.local", "periodista")
        clave = clave_nueva(r2)
        with app.app_context():
            autor = Usuario.query.filter_by(email="autor@test.local").one()
            db.session.add(Video(titulo_video="Propio", url=url or f"{BASE}/{clave}", tipo="archivo",
                                 poster_url=poster, id_autor=autor.id_usuario))
            db.session.commit()
        return clave

    @pytest.mark.parametrize("pagina", ["/videos", "/"])
    def test_se_reproduce_con_video_tag(self, app, r2, cliente, pagina):
        clave = self._crear(app, r2)
        html = cliente.get(pagina).get_data(as_text=True)
        if pagina == "/videos":
            assert f'<video src="{BASE}/{clave}"' in html
        else:
            assert "Propio" in html

    def test_url_ajena_no_llega_al_html(self, app, r2, cliente):
        self._crear(app, r2, url="https://evil.example/x.mp4", poster="javascript:alert(1)")
        html = cliente.get("/videos").get_data(as_text=True)
        assert "evil.example" not in html and "javascript:alert" not in html and "<video" not in html

    def test_sin_r2_configurado_no_muestra_archivo(self, app, r2, cliente, monkeypatch):
        clave = self._crear(app, r2)
        monkeypatch.delenv("R2_PUBLIC_URL")
        assert clave not in cliente.get("/videos").get_data(as_text=True)


class TestEditarYEliminar:
    def _video(self, app, autor_email, tipo="youtube", url=CANON, poster=None):
        id_autor = _crear_usuario(app, autor_email, "periodista")
        with app.app_context():
            v = Video(titulo_video="Orig", url=url, tipo=tipo, poster_url=poster, id_autor=id_autor)
            db.session.add(v)
            db.session.commit()
            return v.id_video

    def test_autor_edita_su_video(self, app, periodista):
        with app.app_context():
            yo = Usuario.query.filter_by(email="per@test.local").one().id_usuario
        with app.app_context():
            v = Video(titulo_video="Orig", url=CANON, id_autor=yo)
            db.session.add(v)
            db.session.commit()
            vid = v.id_video
        r = periodista.post(f"/editar_video/{vid}", data={
            "csrf_token": token_de(periodista, f"/editar_video/{vid}"), "titulo_video": "Nuevo",
            "url": f"https://youtu.be/{ID}", "descripcion": "d", "jornada_jugada": "5"})
        assert r.status_code == 302
        v = videos(app)[0]
        assert (v.titulo_video, v.url, v.jornada_jugada) == ("Nuevo", CANON, 5)

    def test_periodista_no_toca_video_ajeno(self, app, periodista):
        vid = self._video(app, "otro@test.local")
        tok = token_de(periodista, RUTA)
        assert periodista.get(f"/editar_video/{vid}").status_code == 404
        assert periodista.post(f"/editar_video/{vid}", data={"csrf_token": tok, "titulo_video": "x", "url": CANON}).status_code == 404
        assert periodista.post(f"/eliminar_video/{vid}", data={"csrf_token": tok}).status_code == 404
        assert len(videos(app)) == 1 and videos(app)[0].titulo_video == "Orig"

    def test_admin_edita_y_elimina_cualquiera(self, app, admin):
        vid = self._video(app, "otro@test.local")
        tok = token_de(admin, RUTA)
        assert admin.post(f"/editar_video/{vid}", data={"csrf_token": tok, "titulo_video": "Admin", "url": CANON}).status_code == 302
        assert videos(app)[0].titulo_video == "Admin"
        assert admin.post(f"/eliminar_video/{vid}", data={"csrf_token": tok}).status_code == 302
        assert videos(app) == []

    def test_eliminar_borra_archivo_y_poster_de_r2(self, app, r2, admin):
        clave = clave_nueva(r2)
        poster = clave.replace("ab" * 16, "cd" * 16).replace(".mp4", ".jpg")
        vid = self._video(app, "otro@test.local", "archivo", f"{BASE}/{clave}", f"{BASE}/{poster}")
        admin.post(f"/eliminar_video/{vid}", data={"csrf_token": token_de(admin, RUTA)})
        assert videos(app) == [] and set(r2["borrados"]) == {clave, poster}

    def test_editar_archivo_no_cambia_la_url(self, app, r2, admin):
        clave = clave_nueva(r2)
        vid = self._video(app, "otro@test.local", "archivo", f"{BASE}/{clave}")
        admin.post(f"/editar_video/{vid}", data={"csrf_token": token_de(admin, RUTA), "titulo_video": "T",
                                                  "url": "https://evil.com/x.mp4"})
        assert videos(app)[0].url == f"{BASE}/{clave}"

    def test_editar_con_datos_invalidos(self, app, admin):
        vid = self._video(app, "otro@test.local")
        r = admin.post(f"/editar_video/{vid}", data={"csrf_token": token_de(admin, RUTA), "titulo_video": "",
                                                      "url": CANON})
        assert r.status_code == 200 and videos(app)[0].titulo_video == "Orig"

    def test_eliminar_exige_post_y_csrf(self, app, admin):
        vid = self._video(app, "otro@test.local")
        assert admin.get(f"/eliminar_video/{vid}").status_code == 405
        assert admin.post(f"/eliminar_video/{vid}").status_code in (400, 403)
        assert len(videos(app)) == 1

    def test_periodista_solo_ve_los_suyos_en_el_listado(self, app, periodista):
        self._video(app, "otro@test.local")
        assert ">Orig</td>" not in periodista.get(RUTA).get_data(as_text=True)
