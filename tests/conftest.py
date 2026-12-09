"""Fixtures de pytest: app con bases SQLite temporales (no toca instance/)."""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="lif-tests-")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_TMP, "test.db").replace("\\", "/")
os.environ["DEMO_DATABASE_URL"] = "sqlite:///" + os.path.join(_TMP, "demo.db").replace("\\", "/")
os.environ["SECRET_KEY"] = "test-secret"
os.environ["CACHE_PAGINAS_SEGUNDOS"] = "0"
os.environ.setdefault("LIGA", "lif")

import re  # noqa: E402

import pytest  # noqa: E402

from app import create_app  # noqa: E402
from app.database.db import db  # noqa: E402
from app.models.models import Club, Equipo, Temporada, Torneo, Usuario  # noqa: E402


@pytest.fixture(scope="session")
def app():
    app = create_app()
    app.config.update(TESTING=True)
    with app.app_context():
        db.create_all()
    return app


@pytest.fixture(autouse=True)
def limpiar_db(app):
    """Deja la base real vacía antes de cada test."""
    with app.app_context():
        db.session.remove()
        for tabla in reversed(db.metadata.sorted_tables):
            if tabla.info.get("bind_key"):
                continue
            db.session.execute(tabla.delete())
        db.session.commit()
    yield


@pytest.fixture
def cliente(app):
    return app.test_client()


def _crear_usuario(app, email, rol, activo=True):
    with app.app_context():
        u = Usuario(nombre_completo=email, email=email, rol=rol, activo=activo)
        u.set_password("clave-segura-123")
        db.session.add(u)
        db.session.commit()
        return u.id_usuario


_RE_TOKEN = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def token_de(c, ruta="/login"):
    """Token CSRF de la sesión del cliente, leído del primer formulario de `ruta`."""
    html = c.get(ruta).get_data(as_text=True)
    m = _RE_TOKEN.search(html)
    assert m, f"{ruta} no trae csrf_token"
    return m.group(1)


def _login(c, email):
    return c.post("/login", data={"email": email, "password": "clave-segura-123",
                                  "csrf_token": token_de(c, "/login")})


@pytest.fixture
def admin(app, cliente):
    _crear_usuario(app, "admin@test.local", "administrador")
    _login(cliente, "admin@test.local")
    return cliente


@pytest.fixture
def periodista(app):
    _crear_usuario(app, "per@test.local", "periodista")
    c = app.test_client()
    _login(c, "per@test.local")
    return c


@pytest.fixture
def token(admin):
    """Token CSRF de la sesión del admin (se lee de /cargar_clubes)."""
    return token_de(admin, "/cargar_clubes")


@pytest.fixture
def crear_club(app):
    def _crear(nombre="Club Uno", localidad="Rosario", activo=True):
        with app.app_context():
            c = Club(nombre=nombre, localidad=localidad, activo=activo)
            db.session.add(c)
            db.session.commit()
            return c.id
    return _crear


@pytest.fixture
def temporada_activa(app):
    with app.app_context():
        t = Temporada(nombre="2026", activa=True)
        db.session.add(t)
        db.session.flush()
        db.session.add(Torneo(nombre="Apertura", temporada_id=t.id, activo=True))
        db.session.commit()
