from app.database.db import db
from app.models.models import Equipo


def _equipo(app, club_id, categoria="Quinta", activo=True):
    with app.app_context():
        e = Equipo(club_id=club_id, categoria=categoria, activo=activo)
        db.session.add(e)
        db.session.commit()
        return e.id


def _estado(app, id_):
    with app.app_context():
        return db.session.get(Equipo, id_).activo


class TestEquipos:
    def test_listado_muestra_club_y_categorias(self, app, admin, token, crear_club):
        cid = crear_club("Deportivo")
        _equipo(app, cid, "Quinta")
        html = admin.get("/cargar_equipos").get_data(as_text=True)
        assert "Deportivo" in html and "Quinta" in html

    def test_alta_requiere_csrf(self, admin, crear_club):
        cid = crear_club()
        r = admin.post("/cargar_equipos", data={"club_id": cid, "categoria": "Primera"})
        assert r.status_code == 403

    def test_alta_equipo(self, app, admin, token, crear_club):
        cid = crear_club()
        r = admin.post("/cargar_equipos", data={"csrf_token": token, "club_id": cid, "categoria": "Primera"})
        assert r.status_code == 302
        with app.app_context():
            assert Equipo.query.filter_by(club_id=cid, categoria="Primera", activo=True).count() == 1

    def test_categoria_invalida(self, app, admin, token, crear_club):
        cid = crear_club()
        admin.post("/cargar_equipos", data={"csrf_token": token, "club_id": cid, "categoria": "Otra"})
        with app.app_context():
            assert Equipo.query.count() == 0

    def test_baja_y_alta(self, app, admin, token, crear_club):
        eid = _equipo(app, crear_club())
        admin.post(f"/equipos/{eid}/baja", data={"csrf_token": token})
        assert _estado(app, eid) is False
        admin.post(f"/equipos/{eid}/alta", data={"csrf_token": token})
        assert _estado(app, eid) is True

    def test_baja_sin_csrf(self, app, admin, token, crear_club):
        eid = _equipo(app, crear_club())
        assert admin.post(f"/equipos/{eid}/baja", data={}).status_code == 403
        assert _estado(app, eid) is True

    def test_periodista_no_puede(self, app, periodista, crear_club):
        eid = _equipo(app, crear_club())
        r = periodista.post(f"/equipos/{eid}/baja", data={"csrf_token": "x"})
        assert r.status_code in (302, 401, 403)
        assert _estado(app, eid) is True

    def test_no_duplica_categoria_dada_de_baja(self, app, admin, token, crear_club):
        cid = crear_club()
        _equipo(app, cid, "Quinta", activo=False)
        admin.post("/cargar_equipos", data={"csrf_token": token, "club_id": cid, "categoria": "Quinta"})
        with app.app_context():
            assert Equipo.query.filter_by(club_id=cid).count() == 1
