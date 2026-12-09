"""Los errores internos no filtran detalles y las rutas de mantenimiento exigen POST + token."""
import pytest

from app.ligas import LIGA
from app.routes import views as v
from conftest import token_de

SECRETO = "SECRETO-INTERNO-123"


@pytest.fixture
def romper(monkeypatch):
    """Hace fallar la consulta que usan las rutas de lectura con try/except."""
    def _romper(*a, **k):
        raise RuntimeError(SECRETO)
    monkeypatch.setattr(v.db.session, "query", _romper)
    monkeypatch.setattr(v, "Partido", type("P", (), {"query": property(_romper)}))


@pytest.mark.parametrize("ruta", [
    "/api/info_cruce/1", "/api/info_cruce_playoff/1/primera/1",
    "/playoff/chequeo_resultados", "/playoff/chequeo_resultados_inferiores",
])
def test_errores_internos_no_filtran_detalles(admin, romper, ruta):
    r = admin.get(ruta)  # sin seguir redirecciones: el parche también rompe la página de inicio
    assert SECRETO not in r.get_data(as_text=True), ruta
    with admin.session_transaction() as sesion:
        assert SECRETO not in str(sesion.get("_flashes", [])), ruta


class TestRecalculoManual:
    def ruta(self):
        return f"/recalcular_tabla/{LIGA.slugs_categorias[0]}"

    def test_get_ya_no_esta_permitido(self, admin):
        assert admin.get(self.ruta()).status_code == 405

    def test_post_sin_token_es_rechazado(self, admin):
        assert admin.post(self.ruta()).status_code == 403

    def test_post_con_token_recalcula(self, admin, temporada_activa):
        r = admin.post(self.ruta(), data={"csrf_token": token_de(admin, "/adminview")})
        assert r.status_code == 200 and r.mimetype == "text/plain"

    def test_categoria_invalida_no_se_refleja(self, admin):
        r = admin.post("/recalcular_tabla/<script>alert(1)</script>",
                       data={"csrf_token": token_de(admin, "/adminview")})
        assert r.status_code in (400, 404)
        assert "<script>" not in r.get_data(as_text=True)

    def test_periodista_no_puede(self, periodista):
        r = periodista.post(self.ruta(), data={"csrf_token": token_de(periodista)})
        assert r.status_code in (302, 403)
