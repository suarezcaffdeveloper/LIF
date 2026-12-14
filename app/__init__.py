from flask import Flask, g, has_request_context, jsonify, request, session
import re
import os
import time
from datetime import datetime
import sqlalchemy as sa
from dotenv import load_dotenv
from flask_migrate import Migrate
from flask_login import LoginManager, user_logged_in, user_logged_out
from flask_mail import Mail
from flask_compress import Compress
from flask_wtf.csrf import CSRFProtect, CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix
from app.commands import create_admin, reset_demo_db, seed_liga_demo, _seed_demo_data
import cloudinary
import cloudinary.uploader
import cloudinary.api

from .utils.sanitizar import sanear
from .utils.videos import video_embed, video_enlace, youtube_id_valido
from .utils.videos_r2 import video_player, video_href, video_miniatura
from .utils.boletines import url_descarga as url_descarga_pdf
from .database.db import db, DEMO_BIND_KEY, DEMO_ROLE, is_demo_mode, set_demo_mode
from .models.models import Usuario
from .ligas import LIGA, FORMATO, HISTORIAL, PRODUCTO, SECCIONES_MENU
from dataclasses import replace
from .temas import AppConTemas, cargar_tema, tema_actual, contexto_escaparate

mail = Mail()
csrf = CSRFProtect()

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL no está definida")

def youtube_id(url):
    """
    ID de un video de YouTube sin importar el formato de la URL ("" si no es una URL
    de YouTube válida, para que nunca se imprima una URL arbitraria en una plantilla).
    """
    return youtube_id_valido(url) or ""


def cdn(url, ancho=600):
    """Pide a Cloudinary la imagen en formato/calidad automáticos y con ancho acotado
    (f_auto,q_auto,w_N): mismo aspecto, una fracción del peso. Las URLs que no son de
    Cloudinary, o que ya traen transformaciones, se devuelven tal cual."""
    if not url or "res.cloudinary.com" not in url or "/image/upload/" not in url:
        return url
    antes, despues = url.split("/image/upload/", 1)
    if despues.startswith(("f_", "q_", "w_", "c_")):
        return url
    return f"{antes}/image/upload/f_auto,q_auto,w_{int(ancho)}/{despues}"


def _normalizar_db_url(nombre_var, valor):
    """Limpia errores comunes de copy/paste (comillas, espacios) al setear una
    URL de base de datos como variable de entorno, normaliza el esquema
    'postgres://' -> 'postgresql://', y valida que sea parseable ANTES de
    llegar a db.init_app(), para que un error de configuración se vea claro
    (qué variable y qué valor) en vez de un stack trace de SQLAlchemy.
    """
    valor = valor.strip()
    if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in ("'", '"'):
        valor = valor[1:-1].strip()

    if valor.startswith("postgres://"):
        valor = valor.replace("postgres://", "postgresql://", 1)

    # SQLAlchemy 2.1 usa psycopg (v3) por defecto para 'postgresql://'; acá
    # usamos psycopg2, así que lo pedimos explícito.
    if valor.startswith("postgresql://"):
        valor = valor.replace("postgresql://", "postgresql+psycopg2://", 1)

    try:
        sa.engine.make_url(valor)
    except sa.exc.ArgumentError as e:
        pistas = ""
        if " " in valor or "\n" in valor:
            pistas = " (parece tener espacios o saltos de línea de más)"
        elif valor.count("://") == 0:
            pistas = " (falta el esquema, ej. 'postgresql://...')"
        raise RuntimeError(
            f"{nombre_var} no es una URL de base de datos válida{pistas}: {valor!r}"
        ) from e

    return valor


def create_app():
    app = AppConTemas(__name__)
    app.cli.add_command(create_admin)
    app.cli.add_command(reset_demo_db)
    app.cli.add_command(seed_liga_demo)
    # -----------------------
    # CONFIG GENERAL
    # -----------------------
    app.jinja_env.filters["youtube_id"] = youtube_id
    app.jinja_env.filters["cdn"] = cdn
    app.jinja_env.filters["url_descarga"] = url_descarga_pdf
    app.jinja_env.filters["sanear"] = sanear
    app.jinja_env.filters["video_embed"] = video_embed
    app.jinja_env.filters["video_enlace"] = video_enlace
    app.jinja_env.filters["video_player"] = video_player
    app.jinja_env.filters["video_href"] = video_href
    app.jinja_env.filters["video_miniatura"] = video_miniatura

    # Tema visual: `TEMA` (variable de entorno) o el tema configurado en la liga.
    # Con DEMO_TEMAS=1 cada visita puede elegir tema y color (modo escaparate de la demo pública).
    escaparate = os.environ.get("DEMO_TEMAS", "").strip().lower() in ("1", "true", "si", "sí")
    tema = cargar_tema(app, os.environ.get("TEMA") or LIGA.tema, escaparate=escaparate)
    if not escaparate:  # en modo escaparate, cargar_tema ya dejó el tema por defecto (siempre uno visible)
        app.config["TEMA"] = tema

    # La clave firma las sesiones y los tokens CSRF: sin ella (o con un valor público
    # conocido) cualquiera podría falsificar una sesión de administrador.
    secret_key = os.environ.get("SECRET_KEY", "").strip()
    if not secret_key or secret_key == "dev-secret":
        raise RuntimeError("SECRET_KEY no está definida (o usa el valor inseguro 'dev-secret')")
    app.config["SECRET_KEY"] = secret_key

    # -----------------------
    # SEGURIDAD: cookies, tamaño de subidas, CSRF y cabeceras
    # -----------------------
    # Tope global del cuerpo de cualquier request (el Excel de jugadores y las imágenes
    # tienen sus propios límites más chicos; esto corta lo demás antes de leerlo en memoria).
    app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("MAX_CONTENT_MB", 8)) * 1024 * 1024

    en_produccion = os.environ.get("COOKIE_SECURE", "1" if os.environ.get("RENDER") else "0") == "1"
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["REMEMBER_COOKIE_HTTPONLY"] = True
    if not escaparate:  # el escaparate ya fijó SameSite=None; Secure para viajar dentro de un iframe
        app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
        app.config["SESSION_COOKIE_SECURE"] = en_produccion
        app.config["REMEMBER_COOKIE_SAMESITE"] = "Lax"
        app.config["REMEMBER_COOKIE_SECURE"] = en_produccion

    # Detrás del proxy de Render, request.remote_addr sería siempre la IP del proxy y el límite
    # de intentos de login bloquearía a todos a la vez. Se toma la IP real del cliente de
    # X-Forwarded-For (un solo salto de confianza: el que agrega Render).
    if os.environ.get("RENDER") or os.environ.get("TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    # CSRF global: todo POST/PUT/PATCH/DELETE necesita token (campo `csrf_token` o cabecera
    # X-CSRFToken / X-CSRF-Token). El token no vence con el tiempo, solo con la sesión.
    app.config["WTF_CSRF_TIME_LIMIT"] = None
    csrf.init_app(app)

    @app.errorhandler(CSRFError)
    def _csrf_invalido(e):
        if request.path.startswith("/api/") or request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"error": "Sesión vencida o token inválido. Recargá la página."}), 403
        return "Solicitud rechazada: falta o venció el token de seguridad. Volvé atrás y recargá la página.", 403

    @app.errorhandler(413)
    def _demasiado_grande(e):
        limite = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        if request.path.startswith("/api/") or request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"error": f"El archivo supera el máximo de {limite} MB."}), 413
        return f"El archivo supera el máximo de {limite} MB.", 413

    @app.after_request
    def _cabeceras_seguridad(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        # En modo escaparate la landing incrusta la demo en un iframe: no se bloquea el embebido.
        if not escaparate:
            resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
            resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        if en_produccion:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp

    # -----------------------
    # DATABASE
    # -----------------------
    DATABASE_URL = os.environ.get("DATABASE_URL")

    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL no está definida")

    DATABASE_URL = _normalizar_db_url("DATABASE_URL", DATABASE_URL)

    app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
    # - pool_pre_ping: verifica la conexión antes de usarla (evita errores si Postgres
    #   cortó una conexión ociosa mientras el servicio estaba inactivo).
    # - pool_size + max_overflow: tope de conexiones por worker. Debe cubrir los hilos de
    #   gunicorn (ver gunicorn.conf.py) sin pasarse del límite de conexiones de Postgres.
    # - pool_recycle: renueva conexiones viejas antes de que el servidor las corte.
    # - pool_timeout: si no hay conexión libre, falla en 10 s en vez de colgar la request.
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": True,
        "pool_size": int(os.environ.get("DB_POOL_SIZE", 5)),
        "max_overflow": int(os.environ.get("DB_MAX_OVERFLOW", 5)),
        "pool_recycle": 280,
        "pool_timeout": 10,
    }
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # -----------------------
    # RENDIMIENTO: compresión y caché de estáticos
    # -----------------------
    # Comprime HTML/CSS/JS/JSON (gzip, y brotli si está instalado).
    app.config.setdefault("COMPRESS_MIN_SIZE", 500)
    Compress(app)

    # Estáticos cacheados 1 año en el navegador. Es seguro porque cada URL estática lleva
    # ?v=<arranque>, que cambia con cada deploy y fuerza a bajar la versión nueva.
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = int(os.environ.get("STATIC_MAX_AGE", 31536000))
    _version_estaticos = str(int(time.time()))

    @app.url_defaults
    def _versionar_estaticos(endpoint, values):
        if endpoint == "static" or endpoint.endswith(".static"):
            values.setdefault("v", _version_estaticos)

    # -----------------------
    # DATABASE DEMO (para reclutadores)
    # -----------------------
    # Base de datos secundaria, aislada de la real, a la que se desvían todas
    # las consultas cuando inicia sesión un usuario con rol 'demo'. Si no se
    # define DEMO_DATABASE_URL (por ejemplo, un Postgres dedicado en producción),
    # se usa un sqlite local dentro de la carpeta instance/ para que funcione
    # sin configuración adicional en desarrollo.
    DEMO_DATABASE_URL = os.environ.get("DEMO_DATABASE_URL")
    if not DEMO_DATABASE_URL:
        os.makedirs(app.instance_path, exist_ok=True)
        DEMO_DATABASE_URL = "sqlite:///" + os.path.join(app.instance_path, "demo.db")
    else:
        DEMO_DATABASE_URL = _normalizar_db_url("DEMO_DATABASE_URL", DEMO_DATABASE_URL)

    app.config["SQLALCHEMY_BINDS"] = {DEMO_BIND_KEY: DEMO_DATABASE_URL}

    db.init_app(app)
    Migrate(app, db)

    # -----------------------
    # INICIALIZACIÓN DE LA BASE DEMO
    # -----------------------
    # `flask db upgrade` sólo migra la base real (ver migrations/env.py); la
    # base demo nunca pasa por Alembic, así que si nadie corrió a mano
    # `flask reset-demo-db` contra ella (ej. tras el primer deploy en Render)
    # la tabla 'usuario' no existe y cualquier login explota. Para no
    # depender de ese paso manual, nos aseguramos acá, en cada arranque, de
    # que el esquema exista y esté poblado (es barato e idempotente). Si la
    # base demo está inalcanzable, sólo lo logueamos: no debe tumbar el
    # arranque de la app ni el login de cuentas reales.
    with app.app_context():
        try:
            demo_engine = db.engines[DEMO_BIND_KEY]
            db.metadata.create_all(bind=demo_engine)

            set_demo_mode(True)
            try:
                ya_poblada = db.session.query(Usuario.id_usuario).filter_by(
                    email=LIGA.email_demo
                ).first()
                if not ya_poblada:
                    _seed_demo_data()
                    db.session.commit()
            finally:
                db.session.remove()
                set_demo_mode(False)
        except Exception:
            app.logger.exception("No se pudo inicializar la base de datos demo")

    # -----------------------
    # RUTEO A BASE DE DATOS DEMO
    # -----------------------
    # Un usuario con rol 'demo' debe quedar aislado en la base demo durante
    # toda su sesión, usando el mismo `db.session`/`Modelo.query` de siempre
    # en las rutas existentes (ver DemoRoutingSession en database/db.py).
    #
    # El desafío es el intento de login en sí: en ese momento todavía no hay
    # un current_user autenticado que nos diga "soy demo", así que la ruta
    # /login no sabría en qué base buscar el email. Para resolverlo sin tocar
    # el código de la ruta de login:
    #   1) Antes de cada request restauramos el modo demo desde un marcador
    #      firmado en la sesión de Flask (session['_demo_mode']), ANTES de que
    #      Flask-Login intente cargar al current_user (por eso este
    #      before_request se registra antes de login_manager.init_app).
    #   2) Si el request es justo un POST a /login, primero "espiamos" (sin
    #      loguear a nadie) si el email enviado corresponde a una cuenta con
    #      rol 'demo' en la base demo, y si es así activamos el modo demo
    #      para ese request: la consulta que ya hace login() por su cuenta
    #      queda automáticamente apuntando a la base demo.
    #   3) Cuando login_user()/logout_user() se ejecutan dentro de login()/
    #      logout() (código ya existente, sin tocar), las señales de
    #      Flask-Login nos avisan para grabar o borrar ese marcador.
    def _es_cuenta_demo(usuario):
        # rol == 'demo' cubre la cuenta pública de solo-lectura del sitio;
        # es_demo permite además sandboxes con otros roles (p. ej. un
        # 'administrador' de demo) sin perder los permisos de ese rol.
        return getattr(usuario, "rol", None) == DEMO_ROLE or bool(getattr(usuario, "es_demo", False))

    def _email_es_de_demo(email):
        if not email:
            return False
        estaba_en_demo = is_demo_mode()
        set_demo_mode(True)
        try:
            # Traemos sólo columnas (no la entidad completa) para no dejar un
            # Usuario de la base demo cacheado en el identity map de la sesión:
            # como real y demo comparten la misma clase/PKs, un objeto completo
            # ahí podría "filtrarse" y devolverse por error en una consulta
            # posterior contra la base real con el mismo id.
            fila = (
                db.session.query(Usuario.rol, Usuario.es_demo)
                .filter_by(email=email)
                .first()
            )
            return fila is not None and (fila.rol == DEMO_ROLE or bool(fila.es_demo))
        except Exception:
            # La base demo puede estar caída/sin migrar sin que eso deba
            # tumbar el login real: si no podemos confirmar que el email es
            # de demo, seguimos como si no lo fuera.
            app.logger.exception(
                "No se pudo consultar la base demo para %r; se continúa sin modo demo", email
            )
            db.session.rollback()
            return False
        finally:
            set_demo_mode(estaba_en_demo)

    @app.before_request
    def _sincronizar_modo_demo():
        if request.method == "POST" and request.endpoint == "views.login":
            set_demo_mode(_email_es_de_demo(request.form.get("email")))
        else:
            set_demo_mode(session.get("_demo_mode", False))

    @app.context_processor
    def _inject_demo_mode():
        return {"demo_mode": is_demo_mode()}

    @app.context_processor
    def _inject_liga():
        # `liga` es la marca y configuración de la liga de esta instancia;
        # `producto` es el nombre de la plataforma (ElTablón).
        liga = LIGA
        marca = getattr(g, "marca", None) if has_request_context() else None
        if marca:
            # Modo escaparate: el color elegido en la visita reemplaza los colores de la liga.
            liga = replace(LIGA, color_marca=marca, acento=marca, acento_dim=marca)
        return {
            "liga": liga, "producto": PRODUCTO, "anio": datetime.now().year, "tema": tema_actual(app),
            "clasificados": getattr(FORMATO, "CLASIFICADOS", 0),
            "secciones_menu": SECCIONES_MENU,
            "escaparate": contexto_escaparate(app),
        }

    @app.context_processor
    def _inject_tema_admin():
        # Modo del panel de administración (claro / oscuro / auto), guardado en una cookie del
        # navegador. Se escribe en <html data-tema> desde el servidor para que no haya parpadeo.
        elegido = request.cookies.get("admin_tema") if has_request_context() else None
        return {"tema_admin": elegido if elegido in ("claro", "oscuro") else "auto"}

    @user_logged_in.connect_via(app)
    def _marcar_sesion_demo(sender, user):
        session["_demo_mode"] = _es_cuenta_demo(user)

    @user_logged_out.connect_via(app)
    def _limpiar_sesion_demo(sender, user):
        session.pop("_demo_mode", None)

    # -----------------------
    # LOGIN
    # -----------------------
    login_manager = LoginManager()
    login_manager.login_view = "views.login"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        usuario = Usuario.query.get(int(user_id))
        # Una cuenta dada de baja pierde también las sesiones que ya tenía abiertas.
        if usuario is not None and not usuario.activo:
            return None
        return usuario

    # -----------------------
    # MAIL (usar variables de entorno)
    # -----------------------
    app.config["MAIL_SERVER"] = "smtp.gmail.com"
    app.config["MAIL_PORT"] = 587
    app.config["MAIL_USE_TLS"] = True
    app.config["MAIL_USE_SSL"] = False
    app.config["MAIL_USERNAME"] = os.environ.get("MAIL_USERNAME")
    app.config["MAIL_PASSWORD"] = os.environ.get("MAIL_PASSWORD")
    app.config["MAIL_DEFAULT_SENDER"] = os.environ.get(
        "MAIL_DEFAULT_SENDER", LIGA.email_remitente
    )

    # En una liga de demostración nunca sale un mail real.
    app.config["MAIL_SUPPRESS_SEND"] = bool(LIGA.demo)

    mail.init_app(app)

    # -----------------------
    # CLOUDINARY CONFIG
    # -----------------------
    app.config["CLOUDINARY_CLOUD_NAME"] = os.getenv("CLOUDINARY_CLOUD_NAME")
    app.config["CLOUDINARY_API_KEY"] = os.getenv("CLOUDINARY_API_KEY")
    app.config["CLOUDINARY_API_SECRET"] = os.getenv("CLOUDINARY_API_SECRET")
    
    cloudinary.config(
        cloud_name=app.config.get("CLOUDINARY_CLOUD_NAME"),
        api_key=app.config.get("CLOUDINARY_API_KEY"),
        api_secret=app.config.get("CLOUDINARY_API_SECRET"),
        secure=True
    )

    # -----------------------
    # BLUEPRINTS
    # -----------------------
    from .utils.cache_paginas import registrar as registrar_cache
    registrar_cache(app)

    from .routes.views import views
    app.register_blueprint(views)

    from .routes.delegado import delegado
    app.register_blueprint(delegado)

    from .routes.cuenta import cuenta
    app.register_blueprint(cuenta)

    from .routes.pwa import pwa
    app.register_blueprint(pwa)

    return app


# 👇 ESTO ES CLAVE PARA GUNICORN
app = create_app()

