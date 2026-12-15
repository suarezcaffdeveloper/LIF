from app.utils.estadisticas import calcular_estadisticas


def _eq(i, nombre, pj=0, g=0, e=0, gf=0, gc=0):
    return {'id_equipo': i, 'nombre_equipo': nombre, 'escudo_url': None, 'partidos_jugados': pj,
            'partidos_ganados': g, 'partidos_empatados': e, 'goles_a_favor': gf, 'goles_en_contra': gc}


def _por_etiqueta(res):
    return {s['etiqueta']: s for s in res}


def test_sin_partidos_no_hay_estadisticas():
    assert calcular_estadisticas([_eq(1, 'A')], []) == []


def test_estadisticas_basicas():
    # A: local gana 4-0 y 1-0; B: local empata 1-1 con C, visita a A y pierde; C: empata y pierde 0-3 de local con A
    partidos = [(1, 2, 4, 0), (2, 3, 1, 1), (1, 3, 1, 0), (3, 1, 0, 3), (2, 1, 0, 1)]
    tabla = [
        _eq(1, 'A', pj=4, g=4, gf=9, gc=0),
        _eq(2, 'B', pj=3, e=1, gf=2, gc=6),
        _eq(3, 'C', pj=3, e=1, gf=1, gc=5),
    ]
    r = _por_etiqueta(calcular_estadisticas(tabla, partidos))
    assert r['Mejor local']['equipo']['nombre_equipo'] == 'A'
    assert r['Mejor local']['valor'] == '100%'
    assert r['Mejor visitante']['equipo']['nombre_equipo'] == 'A'
    assert r['Racha de victorias']['valor'] == '4'
    assert r['Mayor goleada']['valor'] == '4-0'
    assert r['Arco en cero']['equipo']['nombre_equipo'] == 'A'
    assert r['Mejor defensa']['equipo']['nombre_equipo'] == 'A'
    assert 'Más empates' not in r  # nadie llega al mínimo de empates


def test_localia_exige_minimo_de_partidos():
    tabla = [_eq(1, 'A', pj=1), _eq(2, 'B', pj=1)]
    r = _por_etiqueta(calcular_estadisticas(tabla, [(1, 2, 1, 0)]))
    assert 'Mejor local' not in r and 'Mejor visitante' not in r


def test_pagina_de_posiciones_muestra_la_seccion(app, cliente, crear_club, temporada_activa):
    import datetime
    from app import db
    from app.models.models import Equipo, Partido, Torneo
    ids = [crear_club(f"Club {n}") for n in "ABC"]
    with app.app_context():
        eq = []
        for cid in ids:
            e = Equipo(club_id=cid, categoria="primera")
            db.session.add(e)
            eq.append(e)
        db.session.flush()
        t = Torneo.query.filter_by(activo=True).first()
        a, b, c = (e.id for e in eq)
        for j, (l, v, gl, gv) in enumerate([(a, b, 4, 0), (a, c, 2, 0), (b, a, 0, 1), (c, a, 0, 3)], 1):
            db.session.add(Partido(jornada=j, categoria="primera", torneo_id=t.id, equipo_local_id=l,
                                   equipo_visitante_id=v, goles_local=gl, goles_visitante=gv, jugado=True,
                                   fecha_partido=datetime.date(2026, 3, j)))
        db.session.commit()
    r = cliente.get("/tabla_posiciones/primera")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert 'class="est-t"' in html and "Mejor local" in html and "Mayor goleada" in html
