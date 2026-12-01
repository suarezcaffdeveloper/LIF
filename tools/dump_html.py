"""Vuelca el HTML de las rutas públicas a una carpeta (para comparar antes/después de optimizar)."""
import sys, os, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from app.ligas import LIGA
out = sys.argv[1]; os.makedirs(out, exist_ok=True)
rutas = ["/"] + [f"/tabla_posiciones/{c}" for c in LIGA.slugs_categorias]
rutas += [f"/fixture/{b}" for b in LIGA.bloques]
rutas += [f"/fixture/{b}/{c}" for b, cs in LIGA.bloques.items() for c in cs]
cl = app.test_client()
for r in rutas:
    html = cl.get(r).get_data(as_text=True)
    html = re.sub(r'csrf[^"]*"[^"]*"', '', html)
    open(os.path.join(out, r.strip("/").replace("/", "_") or "index") + ".html", "w", encoding="utf-8").write(html)
print(len(rutas), "rutas")
