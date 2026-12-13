"""Historial de campeones: datos de la LIF coherentes y página pública."""
from app.ligas import HISTORIAL, historial_comun


def _palmares():
    return historial_comun.palmares(HISTORIAL.CAMPEONATOS, HISTORIAL.CLUBES)


def test_palmares_suma_los_titulos_del_historico():
    total = sum(f["titulos"] for f in _palmares())
    esperado = sum(len(c.campeones) for c in HISTORIAL.CAMPEONATOS)
    assert total == esperado == 95


def test_palmares_ordenado_y_con_empates():
    filas = _palmares()
    assert [f["titulos"] for f in filas] == sorted((f["titulos"] for f in filas), reverse=True)
    assert filas[0]["club"].nombre == "Club Independiente" and filas[0]["titulos"] == 19
    # Chañarense (2026) y Arteaga empatan en 8: comparten puesto y desempata el título más reciente.
    puestos = {f["club"].nombre: f["puesto"] for f in filas}
    assert puestos["Club Chañarense"] == puestos["Club Arteaga"] == 4
    assert [f["club"].nombre for f in filas][3:5] == ["Club Chañarense", "Club Arteaga"]


def test_cada_anio_una_sola_vez_y_2020_no_se_disputo():
    anios = [c.anio for c in HISTORIAL.CAMPEONATOS]
    assert len(anios) == len(set(anios))
    assert anios == sorted(anios) and anios[0] == 1932 and anios[-1] == 2026
    c2020 = next(c for c in HISTORIAL.CAMPEONATOS if c.anio == 2020)
    assert not c2020.disputado and not c2020.campeones


def test_todos_los_campeones_referencian_clubes_existentes():
    for c in HISTORIAL.CAMPEONATOS:
        for clave, _ in c.campeones:
            assert clave in HISTORIAL.CLUBES


def test_decadas_la_mas_reciente_primero():
    d = historial_comun.decadas(HISTORIAL.CAMPEONATOS, HISTORIAL.CLUBES)
    assert d[0]["decada"] == 2020 and d[0]["filas"][0]["anio"] == 2026
    assert d[-1]["decada"] == 1930 and d[-1]["desde"] == 1932
    assert all(len(x["filas"]) <= 10 for x in d)


def test_pagina_campeones(cliente):
    r = cliente.get("/campeones")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Club Independiente" in html and "No se disputó" in html and "Apertura" in html
    assert html.index(">Histórico de campeones<") < html.index(">Palmarés<")
