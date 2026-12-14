"""Sección Contacto: datos de la liga, formulario, anti-spam."""
from dataclasses import replace

import pytest

import app.routes.views as vistas
from app.ligas import Contacto
from app.models.models import MensajeContacto
from tests.conftest import token_de


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    vistas._CONTACTO_POR_IP.reiniciar()
    enviados = []
    monkeypatch.setattr(vistas, "enviar_mail_contacto", enviados.append)
    return enviados


@pytest.fixture
def enviados(_limpio):
    return _limpio


@pytest.fixture
def liga_completa(monkeypatch):
    monkeypatch.setattr(vistas, "LIGA", replace(vistas.LIGA, contacto=Contacto(
        email="liga@test.local", whatsapp="+54 9 341 000-0000", telefono="0341 000-0000",
        canal_whatsapp_url="https://whatsapp.com/channel/abc", direccion="Calle Falsa 123",
        maps_url="https://maps.example/x", horario="Lunes a viernes de 18 a 21 hs",
        redes=(("Instagram", "https://instagram.com/liga"),),
        areas=(("Tesorería", "Ana", "tesoreria@test.local"),),
    )))


def _datos(c, **extra):
    d = {"nombre": "Juan", "email": "juan@test.local", "motivo": "prensa",
         "mensaje": "Hola, consulta.", "csrf_token": token_de(c, "/contacto")}
    d.update(extra)
    return d


def test_get_muestra_los_datos_de_la_liga(cliente, liga_completa):
    r = cliente.get("/contacto")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "https://wa.me/549341000000" in html
    assert "tel:03410000000" in html and "mailto:liga@test.local" in html
    assert "Calle Falsa 123" in html and "https://maps.example/x" in html
    assert "whatsapp.com/channel/abc" in html and "instagram.com/liga" in html
    assert "Tesorería" in html and "Lunes a viernes" in html


def test_mapa_incrustado_con_la_direccion(cliente, liga_completa):
    html = cliente.get("/contacto").get_data(as_text=True)
    assert "<iframe" in html and "google.com/maps?output=embed&amp;q=Calle%20Falsa%20123" in html


def test_get_sin_datos_opcionales_no_los_muestra(cliente, monkeypatch):
    monkeypatch.setattr(vistas, "LIGA", replace(vistas.LIGA, contacto=Contacto(email="liga@test.local")))
    html = cliente.get("/contacto").get_data(as_text=True)
    assert "wa.me" not in html and "tel:" not in html and "Cómo llegar" not in html
    assert "<iframe" not in html and "Escribinos" in html


def test_contacto_es_la_ultima_del_menu(cliente):
    html = cliente.get("/campeones").get_data(as_text=True)
    panel = html.split('id="more-panel"', 1)[1].split("</div>", 1)[0]
    assert panel.rfind("Contacto") > panel.rfind("Parte arbitral")


def test_motivo_por_enlace_queda_preseleccionado(cliente):
    html = cliente.get("/contacto?motivo=error").get_data(as_text=True)
    assert 'value="error" selected' in html


def test_liga_sin_contacto_da_404(cliente, monkeypatch):
    monkeypatch.setattr(vistas, "LIGA", replace(vistas.LIGA, contacto=None))
    assert cliente.get("/contacto").status_code == 404


def test_post_valido_guarda_y_manda_mail(app, cliente, enviados):
    r = cliente.post("/contacto", data=_datos(cliente))
    assert r.status_code == 302 and r.headers["Location"].endswith("/contacto?ok=1")
    with app.app_context():
        m = MensajeContacto.query.one()
        assert (m.nombre, m.email, m.motivo) == ("Juan", "juan@test.local", "Prensa")
        assert m.ip_hash and "127.0.0.1" not in m.ip_hash
        assert enviados == [m.id]
    assert "Recibimos tu mensaje" in cliente.get("/contacto?ok=1").get_data(as_text=True)


def test_post_sin_csrf_se_rechaza(app, cliente, enviados):
    d = _datos(cliente)
    d.pop("csrf_token")
    assert cliente.post("/contacto", data=d).status_code in (400, 403)
    with app.app_context():
        assert MensajeContacto.query.count() == 0


@pytest.mark.parametrize("cambio", [{"nombre": ""}, {"email": "no-es-email"}, {"mensaje": "  "},
                                    {"mensaje": "x" * 2001}])
def test_post_invalido_vuelve_con_error_y_no_guarda(app, cliente, enviados, cambio):
    r = cliente.post("/contacto", data=_datos(cliente, **cambio))
    assert r.status_code == 400 and 'role="alert"' in r.get_data(as_text=True)
    with app.app_context():
        assert MensajeContacto.query.count() == 0
    assert enviados == []


def test_honeypot_simula_exito_sin_guardar(app, cliente, enviados):
    r = cliente.post("/contacto", data=_datos(cliente, sitio_web="http://spam"))
    assert r.status_code == 302
    with app.app_context():
        assert MensajeContacto.query.count() == 0
    assert enviados == []


def test_limite_de_tres_mensajes_por_hora(app, cliente, enviados):
    for _ in range(3):
        assert cliente.post("/contacto", data=_datos(cliente)).status_code == 302
    r = cliente.post("/contacto", data=_datos(cliente))
    assert r.status_code == 429 and "Retry-After" in r.headers
    with app.app_context():
        assert MensajeContacto.query.count() == 3
