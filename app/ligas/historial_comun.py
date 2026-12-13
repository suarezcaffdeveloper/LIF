"""
Lógica común del historial de campeones. Cada liga aporta solo sus datos en
`app/ligas/<slug>/historial.py` (CLUBES, CAMPEONATOS y NOTAS); este módulo los
ordena para mostrarlos. Una liga sin ese archivo simplemente no tiene la sección.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ClubHistorico:
    nombre: str
    localidad: str


@dataclass(frozen=True)
class Campeonato:
    anio: int
    # ((clave_de_club, torneo_o_None), ...). Vacío si no se disputó.
    campeones: tuple = ()
    disputado: bool = True
    nota: str = ""


def decadas(campeonatos, clubes):
    """Campeonatos agrupados por década, de la más reciente a la más antigua:
    [{"decada": 2020, "desde": 2020, "hasta": 2026,
      "filas": [{"anio", "disputado", "nota", "campeones": [(club, torneo)]}]}]
    Dentro de cada década, el año más reciente va primero."""
    grupos = {}
    for c in sorted(campeonatos, key=lambda c: c.anio, reverse=True):
        grupos.setdefault(c.anio // 10 * 10, []).append({
            "anio": c.anio,
            "disputado": c.disputado,
            "nota": c.nota,
            "campeones": [(clubes[clave], torneo) for clave, torneo in c.campeones],
        })
    return [
        {"decada": d, "desde": filas[-1]["anio"], "hasta": filas[0]["anio"], "filas": filas}
        for d, filas in sorted(grupos.items(), reverse=True)
    ]


def palmares(campeonatos, clubes):
    """Títulos por club, de más a menos. En empate, primero el que ganó más
    recientemente. [{"club", "titulos", "anios", "puesto"}] con los años ascendentes."""
    anios = {}
    for c in campeonatos:
        for clave, _torneo in c.campeones:
            anios.setdefault(clave, []).append(c.anio)
    filas = [
        {"club": clubes[clave], "titulos": len(lista), "anios": sorted(lista)}
        for clave, lista in anios.items()
    ]
    filas.sort(key=lambda f: (-f["titulos"], -f["anios"][-1]))
    # Puesto "de competición": los empatados en títulos comparten número (1, 2, 3, 4, 4, 6...).
    for f in filas:
        f["puesto"] = 1 + sum(1 for o in filas if o["titulos"] > f["titulos"])
    return filas
