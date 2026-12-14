"""Menú "Más": secciones por liga y páginas sin contenido todavía."""
import pytest

from app.ligas import SECCIONES, SECCIONES_MENU


def test_catalogo_y_secciones_de_la_liga():
    assert [s.slug for s in SECCIONES_MENU] == ["boletines", "campeones", "parte_arbitral", "contacto"]
    assert all(s.slug in SECCIONES for s in SECCIONES_MENU)


@pytest.mark.parametrize("ruta,titulo", [
    ("/boletines", "Boletines oficiales"),
    ("/parte-arbitral", "Parte arbitral"),
])
def test_secciones_vacias_responden_con_aviso(cliente, ruta, titulo):
    r = cliente.get(ruta)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert titulo in html and "Próximamente" in html


def test_menu_mas_aparece_en_las_paginas(cliente):
    html = cliente.get("/campeones").get_data(as_text=True)
    assert 'id="more-btn"' in html and 'id="sheet-btn"' in html
    for etiqueta in ("Boletines oficiales", "Campeones y palmarés", "Parte arbitral", "Contacto"):
        assert etiqueta in html
    assert "Sanciones" not in html.split('id="more-btn"', 1)[1]


def test_sanciones_no_esta_en_la_lif(cliente):
    """Las sanciones se leen dentro de cada boletín; no hay sección aparte."""
    assert cliente.get("/sanciones").status_code == 404


def test_seccion_de_otra_liga_da_404(cliente, monkeypatch):
    import app.routes.views as vistas
    monkeypatch.setattr(vistas, "SECCIONES_MENU", tuple(s for s in SECCIONES_MENU if s.slug != "parte_arbitral"))
    assert cliente.get("/parte-arbitral").status_code == 404
    assert cliente.get("/boletines").status_code == 200
