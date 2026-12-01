"""Mide tiempo y cantidad de queries de las rutas públicas (solo lectura).
Uso: python tools/medir_rutas.py [latencia_ms_por_query]
La latencia simula el viaje de red a Postgres (en sqlite local es ~0)."""
import sys, os, time, collections
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sqlalchemy import event
from sqlalchemy.engine import Engine
from app import app, db
from app.ligas import LIGA

LAT = float(sys.argv[1]) if len(sys.argv) > 1 else 2.0
cont = {"n": 0, "q": collections.Counter()}

@event.listens_for(Engine, "before_cursor_execute")
def _c(conn, cur, stmt, params, ctx, many):
    cont["n"] += 1
    cont["q"][" ".join(stmt.split())[:110]] += 1

cats = LIGA.slugs_categorias
rutas = ["/", "/noticias", "/club/1", "/health"]
rutas += [f"/tabla_posiciones/{cats[0]}", f"/goleadores/{cats[0]}"]
for b in LIGA.bloques:
    rutas.append(f"/fixture/{b}")
rutas.append(f"/tabla_posiciones/{cats[-1]}")

cl = app.test_client()
print(f"{'ruta':38}{'ms':>8}{'queries':>9}{'ms+red':>9}  status")
for r in rutas:
    cl.get(r)  # calentar
    cont["n"] = 0; cont["q"].clear()
    t = time.perf_counter()
    resp = cl.get(r)
    ms = (time.perf_counter() - t) * 1000
    print(f"{r:38}{ms:8.0f}{cont['n']:9}{ms + cont['n']*LAT:9.0f}  {resp.status_code}")
    if "-v" in sys.argv:
        for q, n in cont["q"].most_common(5):
            print(f"      {n:4}x {q}")
