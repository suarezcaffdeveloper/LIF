"""Estadísticas de equipos para la tabla de posiciones.

Todo se deriva de los partidos jugados de la fase regular: no se guarda nada,
así que se recalcula solo cada vez que se cierra un partido.
Una estadística sin equipo que la merezca (por ejemplo, nadie empató todavía)
simplemente no se devuelve, y la tarjeta no aparece.
"""

# Partidos mínimos (de local / de visitante) para que "mejor local" y "mejor visitante" tengan sentido.
MIN_PARTIDOS_LOCALIA = 2
# Racha mínima para destacar victorias seguidas o partidos sin perder.
MIN_RACHA_VICTORIAS = 2
MIN_RACHA_INVICTO = 3
MIN_EMPATES = 2
MIN_VALLA = 2


def _plural(n, singular, plural):
    return f"{n} {singular if n == 1 else plural}"


def _rendimiento(partidos, equipo_id, como_local):
    """Puntos, partidos y desempate (dif. de gol, goles a favor) de un equipo en una sola condición."""
    pts = pj = gf = gc = 0
    for local_id, visita_id, gl, gv in partidos:
        if como_local and local_id == equipo_id:
            a_favor, en_contra = gl, gv
        elif not como_local and visita_id == equipo_id:
            a_favor, en_contra = gv, gl
        else:
            continue
        pj += 1
        gf += a_favor
        gc += en_contra
        pts += 3 if a_favor > en_contra else 1 if a_favor == en_contra else 0
    return pts, pj, gf - gc, gf


def _mejor_en_condicion(tabla, partidos, como_local):
    mejor = None
    for e in tabla:
        pts, pj, dif, gf = _rendimiento(partidos, e['id_equipo'], como_local)
        if pj < MIN_PARTIDOS_LOCALIA:
            continue
        # Se compara por aprovechamiento, no por puntos brutos: un equipo puede haber jugado más de local.
        clave = (pts / (pj * 3), dif, gf, -len(e['nombre_equipo']))
        if mejor is None or clave > mejor[0]:
            mejor = (clave, e, pts, pj)
    if not mejor:
        return None
    _, e, pts, pj = mejor
    return e, f"{round(pts / (pj * 3) * 100)}%", f"{pts} de {pj * 3} puntos"


def _historiales(tabla, partidos):
    """Resultados de cada equipo en orden cronológico: [(G|E|P, goles a favor, goles en contra), ...]."""
    h = {e['id_equipo']: [] for e in tabla}
    for local_id, visita_id, gl, gv in partidos:
        for eq, gf, gc in ((local_id, gl, gv), (visita_id, gv, gl)):
            if eq in h:
                h[eq].append(("G" if gf > gc else "E" if gf == gc else "P", gf, gc))
    return h


def _racha_actual(resultados, validos):
    """Cuántos de los últimos partidos seguidos cumplen `validos` (por ejemplo {'G'} o {'G', 'E'})."""
    n = 0
    for r, _, _ in reversed(resultados):
        if r not in validos:
            break
        n += 1
    return n


def _maximo(tabla, puntaje, minimo):
    """Equipo con mayor `puntaje(equipo)`; desempata por puntos de la tabla (que ya viene ordenada)."""
    mejor = None
    for e in tabla:
        v = puntaje(e)
        if v >= minimo and (mejor is None or v > mejor[0]):
            mejor = (v, e)
    return mejor


def calcular_estadisticas(tabla, partidos):
    """`tabla`: filas de recalcular_tabla_posiciones (ya ordenadas).
    `partidos`: (local_id, visita_id, goles_local, goles_visita) en orden cronológico ascendente.
    Devuelve una lista de dicts: etiqueta, equipo, valor, detalle."""
    if not tabla or not partidos:
        return []

    hist = _historiales(tabla, partidos)
    por_id = {e['id_equipo']: e for e in tabla}
    out = []

    def agregar(etiqueta, equipo, valor, detalle):
        out.append({"etiqueta": etiqueta, "equipo": equipo, "valor": valor, "detalle": detalle})

    r = _mejor_en_condicion(tabla, partidos, como_local=True)
    if r:
        agregar("Mejor local", *r)

    r = _mejor_en_condicion(tabla, partidos, como_local=False)
    if r:
        agregar("Mejor visitante", *r)

    r = _maximo(tabla, lambda e: _racha_actual(hist[e['id_equipo']], {"G"}), MIN_RACHA_VICTORIAS)
    if r:
        agregar("Racha de victorias", r[1], str(r[0]), "victorias seguidas")
    else:
        r = _maximo(tabla, lambda e: _racha_actual(hist[e['id_equipo']], {"G", "E"}), MIN_RACHA_INVICTO)
        if r:
            agregar("Sin perder", r[1], str(r[0]), "partidos sin perder")

    r = _maximo(tabla, lambda e: e['partidos_empatados'], MIN_EMPATES)
    if r:
        agregar("Más empates", r[1], str(r[0]), _plural(r[0], "empate", "empates") + f" en {r[1]['partidos_jugados']} PJ")

    # Mejor ataque / defensa: promedio por partido, para no premiar a quien jugó más.
    con_pj = [e for e in tabla if e['partidos_jugados']]
    if con_pj:
        e = max(con_pj, key=lambda x: (x['goles_a_favor'] / x['partidos_jugados'], x['goles_a_favor']))
        agregar("Mejor ataque", e, str(e['goles_a_favor']),
                f"goles · {e['goles_a_favor'] / e['partidos_jugados']:.1f} por partido".replace('.', ','))
        e = min(con_pj, key=lambda x: (x['goles_en_contra'] / x['partidos_jugados'], x['goles_en_contra']))
        agregar("Mejor defensa", e, str(e['goles_en_contra']),
                f"goles en contra · {e['goles_en_contra'] / e['partidos_jugados']:.1f} por partido".replace('.', ','))

    # Valla invicta: más partidos con el arco en cero.
    r = _maximo(tabla, lambda e: sum(1 for _, _, gc in hist[e['id_equipo']] if gc == 0), MIN_VALLA)
    if r:
        agregar("Arco en cero", r[1], str(r[0]), _plural(r[0], "partido", "partidos") + " sin recibir goles")

    # Mayor goleada: mayor diferencia en un partido (en empate de diferencia, el de más goles).
    mejor = None
    for local_id, visita_id, gl, gv in partidos:
        if local_id not in por_id or visita_id not in por_id or gl == gv:
            continue
        clave = (abs(gl - gv), gl + gv)
        if mejor is None or clave > mejor[0]:
            ganador, perdedor = (local_id, visita_id) if gl > gv else (visita_id, local_id)
            mejor = (clave, por_id[ganador], por_id[perdedor], max(gl, gv), min(gl, gv))
    if mejor and mejor[0][0] >= 3:
        _, g, p, a, b = mejor
        agregar("Mayor goleada", g, f"{a}-{b}", f"vs {p['nombre_equipo']}")

    return out
