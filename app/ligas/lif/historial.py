"""
Historial de campeones de la LIF (Primera División).

Los datos se contrastaron entre tres fuentes independientes y coinciden año por
año. Se cargan acá, versionados en git, y no en la base de datos: el palmarés se
calcula a partir de CAMPEONATOS, así nunca se contradice con el histórico.

Reglas del historial:
  - Hasta 2025 hay un solo campeón por año (el ganador de la finalísima entre
    los campeones de Apertura y Clausura).
  - 2020 no se disputó.
  - En 2026 cambió el formato: no hubo finalísima y los campeones de Apertura y
    Clausura suman un título cada uno.
"""
from app.ligas.historial_comun import Campeonato, ClubHistorico


CLUBES = {
    "independiente": ClubHistorico("Club Independiente", "Chañar Ladeado"),
    "chanarense": ClubHistorico("Club Chañarense", "Chañar Ladeado"),
    "centenario": ClubHistorico("Club Centenario", "San José"),
    "nueve": ClubHistorico("Club 9 de Julio", "Berabevu"),
    "deportivo": ClubHistorico("Club Deportivo", "Berabevu"),
    "arteaga": ClubHistorico("Club Arteaga", "Arteaga"),
    "alianza": ClubHistorico("Club Alianza", "Arteaga"),
    "newberton": ClubHistorico("Club Newberton", "Cruz Alta"),
    "everton": ClubHistorico("Club Everton", "Cruz Alta"),
    "sporting": ClubHistorico("Club Sporting", "Corral de Bustos"),
    "corralense": ClubHistorico("Club Corralense", "Corral de Bustos"),
    "juventud": ClubHistorico("Club Juventud Unida", "Camilo Aldao"),
    "federacion": ClubHistorico("Club Federación", "Los Quirquinchos"),
    "huracan": ClubHistorico("Club Huracán", "Los Quirquinchos"),
    "san_carlos": ClubHistorico("Club San Carlos", "Los Surgentes"),
    "argentino": ClubHistorico("Club Argentino", "Firmat"),
    "godeken": ClubHistorico("Club Godeken", "Godeken"),
}

# Aclaraciones que se muestran junto al historial.
NOTAS = (
    "En los años sin campeón no se realizó el torneo.",
    "Hasta 1971 integraban la liga también clubes de la provincia de Córdoba que "
    "conformaron la Liga Fútbol del Sur, con asiento en Corral de Bustos.",
    "En 1995, 2000, 2001 y 2002 ambas ligas jugaron un unificado con los campeones "
    "aquí nombrados, pues fueron todos de la Liga Interprovincial.",
    "Desde 2026 el formato cambió: no hay finalísima y tanto el campeón del Apertura "
    "como el del Clausura suman un título.",
)

# De más antiguo a más reciente.
CAMPEONATOS = (
    Campeonato(1932, (("nueve", None),)),
    Campeonato(1933, (("nueve", None),)),
    Campeonato(1934, (("chanarense", None),)),
    Campeonato(1935, (("nueve", None),)),
    Campeonato(1936, (("everton", None),)),
    Campeonato(1937, (("sporting", None),)),
    Campeonato(1938, (("everton", None),)),
    Campeonato(1939, (("sporting", None),)),
    Campeonato(1940, (("chanarense", None),)),
    Campeonato(1941, (("independiente", None),)),
    Campeonato(1942, (("independiente", None),)),
    Campeonato(1943, (("chanarense", None),)),
    Campeonato(1944, (("chanarense", None),)),
    Campeonato(1945, (("godeken", None),)),
    Campeonato(1946, (("corralense", None),)),
    Campeonato(1947, (("juventud", None),)),
    Campeonato(1948, (("sporting", None),)),
    Campeonato(1949, (("newberton", None),)),
    Campeonato(1950, (("corralense", None),)),
    Campeonato(1951, (("centenario", None),)),
    Campeonato(1952, (("centenario", None),)),
    Campeonato(1953, (("newberton", None),)),
    Campeonato(1954, (("newberton", None),)),
    Campeonato(1955, (("independiente", None),)),
    Campeonato(1956, (("newberton", None),)),
    Campeonato(1957, (("san_carlos", None),)),
    Campeonato(1958, (("independiente", None),)),
    Campeonato(1959, (("juventud", None),)),
    Campeonato(1960, (("san_carlos", None),)),
    Campeonato(1961, (("newberton", None),)),
    Campeonato(1962, (("newberton", None),)),
    Campeonato(1963, (("nueve", None),)),
    Campeonato(1964, (("sporting", None),)),
    Campeonato(1965, (("corralense", None),)),
    Campeonato(1966, (("argentino", None),)),
    Campeonato(1967, (("independiente", None),)),
    Campeonato(1968, (("sporting", None),)),
    Campeonato(1969, (("corralense", None),)),
    Campeonato(1970, (("juventud", None),)),
    Campeonato(1971, (("juventud", None),)),
    Campeonato(1972, (("centenario", None),)),
    Campeonato(1973, (("nueve", None),)),
    Campeonato(1974, (("nueve", None),)),
    Campeonato(1975, (("nueve", None),)),
    Campeonato(1976, (("independiente", None),)),
    Campeonato(1977, (("deportivo", None),)),
    Campeonato(1978, (("chanarense", None),)),
    Campeonato(1979, (("centenario", None),)),
    Campeonato(1980, (("centenario", None),)),
    Campeonato(1981, (("centenario", None),)),
    Campeonato(1982, (("centenario", None),)),
    Campeonato(1983, (("centenario", None),)),
    Campeonato(1984, (("nueve", None),)),
    Campeonato(1985, (("arteaga", None),)),
    Campeonato(1986, (("nueve", None),)),
    Campeonato(1987, (("federacion", None),)),
    Campeonato(1988, (("independiente", None),)),
    Campeonato(1989, (("federacion", None),)),
    Campeonato(1990, (("deportivo", None),)),
    Campeonato(1991, (("chanarense", None),)),
    Campeonato(1992, (("independiente", None),)),
    Campeonato(1993, (("independiente", None),)),
    Campeonato(1994, (("arteaga", None),)),
    Campeonato(1995, (("independiente", None),)),
    Campeonato(1996, (("alianza", None),)),
    Campeonato(1997, (("centenario", None),)),
    Campeonato(1998, (("independiente", None),)),
    Campeonato(1999, (("chanarense", None),)),
    Campeonato(2000, (("centenario", None),)),
    Campeonato(2001, (("independiente", None),)),
    Campeonato(2002, (("huracan", None),)),
    Campeonato(2003, (("centenario", None),)),
    Campeonato(2004, (("centenario", None),)),
    Campeonato(2005, (("arteaga", None),)),
    Campeonato(2006, (("alianza", None),)),
    Campeonato(2007, (("independiente", None),)),
    Campeonato(2008, (("independiente", None),)),
    Campeonato(2009, (("arteaga", None),)),
    Campeonato(2010, (("independiente", None),)),
    Campeonato(2011, (("nueve", None),)),
    Campeonato(2012, (("arteaga", None),)),
    Campeonato(2013, (("arteaga", None),)),
    Campeonato(2014, (("independiente", None),)),
    Campeonato(2015, (("independiente", None),)),
    Campeonato(2016, (("nueve", None),)),
    Campeonato(2017, (("arteaga", None),)),
    Campeonato(2018, (("nueve", None),)),
    Campeonato(2019, (("arteaga", None),)),
    Campeonato(2020, (), disputado=False),
    Campeonato(2021, (("independiente", None),)),
    Campeonato(2022, (("centenario", None),)),
    Campeonato(2023, (("nueve", None),)),
    Campeonato(2024, (("centenario", None),)),
    Campeonato(2025, (("independiente", None),)),
    Campeonato(2026, (("godeken", "Apertura"), ("chanarense", "Clausura")),
               nota="Nuevo formato: sin finalísima, dos campeones."),
)

