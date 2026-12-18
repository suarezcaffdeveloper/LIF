from flask import Response, session, Blueprint, current_app, g, has_request_context, render_template, jsonify, json, request, redirect, url_for, flash, abort
from ..models.models import (
    Equipo, Partido, Jugador, Club, Video, Noticia, Usuario, JugadorEquipo, TablaPosiciones,
     EstadoJugadorPartido, Temporada, Torneo, Fase, CapturaJornada, Boletin, BoletinSancion, Designacion,
    MensajeContacto
)
import hashlib
from sqlalchemy.exc import IntegrityError
from collections import defaultdict
from ..database.db import db, DEMO_ROLE
from sqlalchemy import func, or_, and_, literal
from sqlalchemy.orm import joinedload, selectinload
from app.utils.estadisticas import calcular_estadisticas as calcular_estadisticas_equipos
from app.utils.email_utils import jornada_completa, enviar_mail_contacto
from app.utils.capturas_redes import generar_capturas_jornada, BLOQUES_CATEGORIAS
from app.ligas import LIGA, FORMATO, HISTORIAL, SECCIONES, SECCIONES_MENU
from app.ligas import historial_comun
from app.temas import tema_actual
from app.utils.cache_paginas import cache_publico, invalidar as invalidar_cache
from app.utils import boletines as bol
from datetime import datetime
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from werkzeug.utils import secure_filename
import cloudinary
import cloudinary.uploader
import io
import unicodedata
from flask import send_file
import os
import datetime as dt
import string
import secrets
import re
import pandas as pd
import requests
import zipfile
from slugify import slugify
from werkzeug.security import check_password_hash, generate_password_hash
from app.utils.rate_limit import LimitadorIntentos
from app.utils.sanitizar import sanear_html
from app.utils.videos import url_canonica
from app.utils import videos_r2

views = Blueprint('views', __name__)


def admin_required(f):
    """Exige sesión iniciada y rol administrador (mismo criterio que adminview).

    Las rutas de /api/ responden JSON (401 sin sesión, 403 sin permiso) en vez
    de redirigir, porque las consume JavaScript y no una persona.
    """
    from functools import wraps

    @wraps(f)
    def wrapper(*args, **kwargs):
        es_api = request.path.startswith('/api/')
        if not current_user.is_authenticated:
            if es_api:
                return jsonify({"error": "Iniciá sesión para continuar."}), 401
            return current_app.login_manager.unauthorized()
        if (current_user.rol or '').lower().strip() != 'administrador':
            if es_api:
                return jsonify({"error": "Solo los administradores pueden hacer esto."}), 403
            flash('Acceso denegado. Solo administradores pueden acceder a esta sección.', 'danger')
            return redirect(url_for('views.index'))
        return f(*args, **kwargs)
    return wrapper

def _torneo_activo():
    """Torneo activo, consultado una sola vez por request (antes se repetía 4-6 veces).
    Dura solo el request: no hay riesgo de datos viejos entre workers ni entre bases (demo)."""
    if not has_request_context():
        return Torneo.query.filter_by(activo=True).first()
    if not hasattr(g, "_torneo_activo"):
        g._torneo_activo = Torneo.query.filter_by(activo=True).first()
    return g._torneo_activo


def _temporada_activa():
    """Temporada activa, consultada una sola vez por request."""
    if not has_request_context():
        return Temporada.query.filter_by(activa=True).first()
    if not hasattr(g, "_temporada_activa"):
        g._temporada_activa = Temporada.query.filter_by(activa=True).first()
    return g._temporada_activa



@views.route('/health')
def health():
    """Ping liviano para un monitor externo (UptimeRobot, etc.): mantiene despierto
    el servicio en Render free y toca la base para que tampoco quede fría."""
    try:
        db.session.execute(db.text("SELECT 1"))
    except Exception:
        current_app.logger.exception("Health check: la base no respondió")
        db.session.rollback()
        return "db error", 503
    return "ok", 200


@views.route('/')
@cache_publico
def index():
    clubes = Club.query.filter(Club.activo.is_(True)).all()

    # Últimas 6 noticias ordenadas por fecha
    noticias = Noticia.query.order_by(Noticia.fecha_publicacion.desc()).limit(3).all()

    # Últimos 6 videos
    videos = Video.query.order_by(Video.fecha_subida.desc()).limit(3).all()

    # Resumen de fixture, tabla y goleadores: solo lo piden los temas que lo
    # muestran en el inicio (theme.json -> "portada": true).
    portada = _datos_portada() if tema_actual(current_app).get("portada") else None

    return render_template(
        'index.html',
        clubes=clubes,
        noticias=noticias,
        videos=videos,
        portada=portada
    )


def _datos_portada():
    """Resumen para el inicio de los temas que lo muestran.

    Devuelve {"categorias": [...], "proximo": Partido | None, "totales": {"partidos", "goles"}}.
    Cada categoría
    trae la fecha en juego (la última con resultados o, si no hay, la primera),
    sus partidos de fase regular, la tabla y los máximos goleadores.
    `proximo` es el partido pendiente más cercano de toda la liga.
    """
    torneo = _torneo_activo()
    hoy = dt.date.today()
    categorias = []
    proximo = None

    for cat in LIGA.categorias:
        jornada, partidos, fase_label = None, [], None
        proximos = []
        if torneo:
            regular = (
                Partido.query
                .outerjoin(Partido.fase)
                .filter(
                    Partido.torneo_id == torneo.id,
                    func.lower(Partido.categoria) == cat.slug,
                    or_(Partido.fase_id == None, ~Fase.nombre.in_(FORMATO.FASES_PLAYOFF)),
                )
            )
            # Playoffs: si ya se jugó algún partido de playoff, el hero muestra la fase más avanzada
            # con resultados (los playoffs vienen después de la fase regular).
            ultimo = (
                Partido.query.join(Partido.fase)
                .filter(Partido.torneo_id == torneo.id, func.lower(Partido.categoria) == cat.slug,
                        Partido.jugado == True, Fase.nombre.in_(FORMATO.FASES_PLAYOFF))
                .order_by(Fase.orden.desc(), Partido.fecha_partido.desc(), Partido.id.desc())
                .first()
            )
            opciones = (joinedload(Partido.equipo_local), joinedload(Partido.equipo_visitante))
            if ultimo is not None:
                base_fase = Partido.query.filter(
                    Partido.torneo_id == torneo.id, func.lower(Partido.categoria) == cat.slug,
                    Partido.fase_id == ultimo.fase_id,
                )
                # Ronda más reciente con resultados: 1 = ida, 2 = vuelta
                ronda = base_fase.filter(Partido.jugado == True).with_entities(func.max(Partido.jornada)).scalar()
                partidos = (
                    base_fase.filter(Partido.jornada == ronda)
                    .options(*opciones)
                    .order_by(Partido.fecha_partido, Partido.hora_partido, Partido.id)
                    .all()
                )
                fase_label = ultimo.fase.nombre
                if ultimo.fase.ida_vuelta:
                    fase_label += " · Vuelta" if ronda == 2 else " · Ida"
                jornada = fase_label
            else:
                jornada = regular.filter(Partido.jugado == True).with_entities(func.max(Partido.jornada)).scalar()
                if jornada is None:
                    jornada = regular.with_entities(func.min(Partido.jornada)).scalar()
                if jornada is not None:
                    partidos = (
                        regular.filter(Partido.jornada == jornada)
                        .options(*opciones)
                        .order_by(Partido.fecha_partido, Partido.hora_partido, Partido.id)
                        .all()
                    )
                    fase_label = f"Fecha {jornada}"

            # Próximos partidos de la categoría (alimentan la cinta del hero)
            proximos = (
                Partido.query.filter(Partido.torneo_id == torneo.id, func.lower(Partido.categoria) == cat.slug,
                                     Partido.jugado == False, Partido.estado != 'en_juego', Partido.fecha_partido >= hoy)
                .options(joinedload(Partido.equipo_local), joinedload(Partido.equipo_visitante))
                .order_by(Partido.fecha_partido, Partido.hora_partido)
                .limit(6)
                .all()
            )
            pendiente = proximos[0] if proximos else None
            if pendiente:
                def _cuando(p):
                    return (p.fecha_partido, p.hora_partido or dt.time(0))
                if proximo is None or _cuando(pendiente) < _cuando(proximo):
                    proximo = pendiente

        goleadores = [
            g for g in consulta_estadistica(EstadoJugadorPartido.cant_goles, cat.slug, limite=6)
            if g.total
        ]
        categorias.append({
            "categoria": cat,
            "jornada": jornada,
            "fecha_label": fase_label,
            "partidos": partidos,
            "proximos": proximos,
            "tabla": recalcular_tabla_posiciones(cat.slug),
            "goleadores": goleadores,
        })

    totales = {"partidos": 0, "goles": 0}
    if torneo:
        partidos_jugados, goles = (
            db.session.query(
                func.count(Partido.id),
                func.coalesce(func.sum(Partido.goles_local + Partido.goles_visitante), 0),
            )
            .filter(Partido.torneo_id == torneo.id, Partido.jugado == True)
            .one()
        )
        totales = {"partidos": partidos_jugados, "goles": int(goles)}

    return {"categorias": categorias, "proximo": proximo, "totales": totales}
  
@views.route('/club/<int:club_id>')
@cache_publico
def club_plantel(club_id):
    club = Club.query.filter_by(id=club_id, activo=True).first_or_404()

    CATEGORIAS = LIGA.slugs_categorias
    LABELS = {c.slug: c.etiqueta_larga for c in LIGA.categorias}

    planteles = {}
    for cat in CATEGORIAS:
        equipo = Equipo.query.filter(
            Equipo.club_id == club_id,
            Equipo.activo.is_(True),
            func.lower(Equipo.categoria) == cat
        ).first()
        if equipo:
            jugadores = (
                db.session.query(Jugador)
                .join(JugadorEquipo, JugadorEquipo.numero_carnet == Jugador.numero_carnet)
                .filter(JugadorEquipo.equipo_id == equipo.id)
                .order_by(Jugador.apellido, Jugador.nombre)
                .all()
            )
        else:
            jugadores = []
        planteles[cat] = {
            'label': LABELS[cat],
            'jugadores': jugadores,
        }

    return render_template('club_plantel.html', club=club, planteles=planteles, categorias=CATEGORIAS)


@views.route('/noticias')
@cache_publico
def todas_noticias():
    noticias = Noticia.query.order_by(Noticia.fecha_publicacion.desc()).all()
    return render_template('noticias.html', noticias=noticias)


@views.route('/campeones')
@cache_publico
def campeones():
    """Histórico de campeones (por décadas) y palmarés. Solo si la liga cargó su historial."""
    if HISTORIAL is None or SECCIONES["campeones"] not in SECCIONES_MENU:
        abort(404)
    return render_template(
        'campeones.html',
        decadas=historial_comun.decadas(HISTORIAL.CAMPEONATOS, HISTORIAL.CLUBES),
        palmares=historial_comun.palmares(HISTORIAL.CAMPEONATOS, HISTORIAL.CLUBES),
        notas=HISTORIAL.NOTAS,
    )


def _seccion_vacia(slug):
    """Secciones del menú "Más" que todavía no tienen contenido: página con aviso."""
    seccion = SECCIONES[slug]
    if seccion not in SECCIONES_MENU:
        abort(404)
    return render_template('seccion_vacia.html', seccion=seccion)


@views.route('/boletines')
@cache_publico
def boletines():
    """Boletines oficiales, del más nuevo al más viejo. El filtro Mayores/Inferiores va en el
    navegador porque el caché de páginas distingue solo por ruta, no por ?query."""
    seccion = SECCIONES['boletines']
    if seccion not in SECCIONES_MENU:
        abort(404)
    lista = (Boletin.query.options(selectinload(Boletin.sanciones))
             .order_by(Boletin.fecha.desc(), Boletin.id_boletin.desc()).all())
    if not lista:
        return render_template('seccion_vacia.html', seccion=seccion)
    return render_template('boletines.html', seccion=seccion, grupos=bol.agrupar_por_mes(lista),
                           reciente=lista[0].id_boletin, bloques=bol.BLOQUES)


@views.route('/designaciones')
@cache_publico
def designaciones():
    """Designaciones arbitrales (PDF por jornada), de la más nueva a la más vieja."""
    seccion = SECCIONES['designaciones']
    if seccion not in SECCIONES_MENU:
        abort(404)
    lista = Designacion.query.order_by(Designacion.fecha.desc(), Designacion.id_designacion.desc()).all()
    if not lista:
        return render_template('seccion_vacia.html', seccion=seccion)
    return render_template('boletines.html', seccion=seccion, grupos=bol.agrupar_por_mes(lista),
                           reciente=lista[0].id_designacion, bloques=bol.BLOQUES,
                           lista_parcial='_designaciones_lista.html',
                           bajada='Quién dirige cada partido, fecha por fecha.',
                           eyebrow='Información oficial')


@views.route('/parte-arbitral')
def parte_arbitral_viejo():
    """La sección se llamaba "Parte arbitral": se conserva el enlace."""
    return redirect(url_for('views.designaciones'), code=301)


@views.route('/sanciones')
@cache_publico
def sanciones():
    return _seccion_vacia('sanciones')


# ---------------- CONTACTO ----------------
# Motivo del mensaje: la clave viaja en el formulario/enlace, la etiqueta va al mail y a la base.
MOTIVOS_CONTACTO = {
    "consulta": "Consulta general",
    "club": "Club / inscripción",
    "arbitros": "Árbitros",
    "prensa": "Prensa",
    "error": "Error en la web",
}
MENSAJE_CONTACTO_MAX = 2000
_CONTACTO_POR_IP = LimitadorIntentos(3, 60 * 60)  # 3 mensajes por hora y por IP


def _render_contacto(seccion, estado=200, **datos):
    datos.setdefault("valores", {})
    datos.setdefault("error", None)
    datos.setdefault("enviado", False)
    html = render_template('contacto.html', seccion=seccion, contacto=LIGA.contacto,
                           motivos=MOTIVOS_CONTACTO, mensaje_max=MENSAJE_CONTACTO_MAX, **datos)
    return current_app.make_response((html, estado))


@views.route('/contacto', methods=['GET', 'POST'])
def contacto():
    """Datos de la liga (ubicación, redes, WhatsApp) y formulario que le llega por mail.
    Sin @cache_publico: lleva el token CSRF de cada visitante."""
    seccion = SECCIONES['contacto']
    if seccion not in SECCIONES_MENU or LIGA.contacto is None:
        abort(404)

    if request.method == 'GET':
        motivo = request.args.get('motivo', '')
        return _render_contacto(
            seccion,
            valores={"motivo": motivo if motivo in MOTIVOS_CONTACTO else "consulta"},
            enviado=request.args.get('ok') == '1',
        )

    form = request.form
    # Trampa para bots: el campo está oculto, una persona nunca lo completa. Se simula éxito.
    if (form.get('sitio_web') or '').strip():
        return redirect(url_for('views.contacto', ok=1))

    valores = {
        "nombre": (form.get('nombre') or '').strip(),
        "email": (form.get('email') or '').strip(),
        "motivo": form.get('motivo') if form.get('motivo') in MOTIVOS_CONTACTO else "consulta",
        "mensaje": (form.get('mensaje') or '').strip(),
    }
    error = _validar_nombre_email(valores["nombre"], valores["email"])
    if not error and not valores["mensaje"]:
        error = "Escribí tu mensaje."
    elif not error and len(valores["mensaje"]) > MENSAJE_CONTACTO_MAX:
        error = f"El mensaje admite hasta {MENSAJE_CONTACTO_MAX} caracteres."
    if error:
        return _render_contacto(seccion, 400, valores=valores, error=error)

    ip = _ip_cliente()
    espera = _CONTACTO_POR_IP.segundos_de_espera(ip)
    if espera:
        minutos = max(1, -(-espera // 60))
        resp = _render_contacto(
            seccion, 429, valores=valores,
            error=f"Enviaste varios mensajes seguidos. Probá de nuevo en {minutos} min.")
        resp.headers["Retry-After"] = str(espera)
        return resp
    _CONTACTO_POR_IP.registrar_fallo(ip)

    m = MensajeContacto(
        nombre=valores["nombre"], email=valores["email"], mensaje=valores["mensaje"],
        motivo=MOTIVOS_CONTACTO[valores["motivo"]],
        ip_hash=hashlib.sha256(f"{current_app.secret_key}|{ip}".encode()).hexdigest(),
    )
    db.session.add(m)
    db.session.commit()
    enviar_mail_contacto(m.id)
    return redirect(url_for('views.contacto', ok=1))


@views.route('/videos')
@cache_publico
def todos_videos():
    videos = Video.query.order_by(Video.fecha_subida.desc()).all()
    return render_template('videos.html', videos=videos)


# ============================
# VISTA PANEL CARGA TORNEOS, FASES Y TEMPORADAS
# ============================
@views.route('/cargar_parametros', methods=['GET'])
@admin_required
def cargar_parametros_view():
    torneos = Torneo.query.order_by(Torneo.nombre).all()
    fases = Fase.query.order_by(Fase.nombre).all()
    temporadas = Temporada.query.order_by(Temporada.nombre).all()
    
    return render_template(
        'plantillasAdmin/cargar_parametros.html',
        torneos=torneos,
        fases=fases,
        temporadas=temporadas
    )

@views.route('/admin/temporadas', methods=['GET'])
@admin_required
def administrar_temporadas_view():

    temporadas = Temporada.query.order_by(Temporada.nombre.desc()).all()

    temporada_activa = Temporada.query.filter_by(activa=True).first()

    torneos = []
    if temporada_activa:
        torneos = Torneo.query.filter_by(
            temporada_id=temporada_activa.id
        ).all()

    return render_template(
        "plantillasAdmin/administrar_temporadas.html",
        temporadas=temporadas,
        torneos=torneos
    )

TEMPORADA_MIN, TEMPORADA_MAX = 2000, 2100


@views.route('/admin/temporadas', methods=['POST'])
@admin_required
def crear_temporada():
    nombre = (request.form.get("nombre") or "").strip()

    # Solo un año de 4 dígitos ASCII en un rango razonable (isdigit() también acepta
    # caracteres como "²" o "٣", que luego rompen int()).
    if not (nombre.isascii() and nombre.isdigit() and len(nombre) == 4
            and TEMPORADA_MIN <= int(nombre) <= TEMPORADA_MAX):
        flash(f"Ingresá un año válido entre {TEMPORADA_MIN} y {TEMPORADA_MAX}.", "danger")
        return redirect(url_for("views.administrar_temporadas_view"))

    if Temporada.query.filter_by(nombre=nombre).first():
        flash("Ya existe una temporada con ese nombre.", "danger")
        return redirect(url_for("views.administrar_temporadas_view"))

    nombre_int = int(nombre)

    # Desactivar TODAS las temporadas y torneos anteriores (garantía global)
    Temporada.query.filter_by(activa=True).update({"activa": False})
    Torneo.query.filter_by(activo=True).update({"activo": False})

    # Crear la nueva temporada y activarla
    nueva_temporada = Temporada(nombre=str(nombre_int), activa=True)
    db.session.add(nueva_temporada)
    db.session.commit()  # Necesitamos commit para obtener el ID de la temporada

    # Crear torneos automáticamente
    torneos = []
    for torneo_nombre in FORMATO.TORNEOS:
        torneo = Torneo(
            nombre=torneo_nombre,
            temporada_id=nueva_temporada.id,
            activo=(torneo_nombre == FORMATO.TORNEO_INICIAL)  # 👈 el torneo inicial queda activo
        )
        db.session.add(torneo)
        torneos.append(torneo)

    db.session.commit()  # Commit para obtener IDs de torneos

    # Crear fases automáticamente para cada torneo
    for torneo in torneos:
        for orden, (fase_nombre, ida_vuelta) in enumerate(FORMATO.FASES, start=1):
            fase = Fase(
                nombre=fase_nombre,
                torneo_id=torneo.id,
                orden=orden,
                ida_vuelta=ida_vuelta
            )
            db.session.add(fase)

    db.session.commit()

    flash(f"Temporada {nombre} creada y activada correctamente.", "success")
    return redirect(url_for("views.administrar_temporadas_view"))

@views.route("/admin/activar_temporada/<int:temporada_id>", methods=["POST"])
@admin_required
def activar_temporada(temporada_id):

    temporada = Temporada.query.get_or_404(temporada_id)

    # Desactivar TODAS las temporadas y torneos (misma garantía que crear_temporada)
    Temporada.query.filter_by(activa=True).update({"activa": False})
    Torneo.query.filter_by(activo=True).update({"activo": False})

    temporada.activa = True
    db.session.commit()

    flash(f"Temporada {temporada.nombre} activada. Elegí el torneo correspondiente abajo.", "success")
    return redirect(url_for("views.administrar_temporadas_view"))

@views.route("/admin/activar_torneo/<int:torneo_id>", methods=["POST"])
@admin_required
def activar_torneo(torneo_id):

    torneo = Torneo.query.get_or_404(torneo_id)

    # Solo se puede activar un torneo de la temporada activa (si no, quedarían activos
    # una temporada y un torneo de otra).
    if not torneo.temporada.activa:
        flash("Ese torneo no pertenece a la temporada activa. Activá primero su temporada.", "danger")
        return redirect(url_for("views.administrar_temporadas_view"))

    # Desactivar TODOS los torneos de cualquier temporada
    Torneo.query.filter_by(activo=True).update({"activo": False})

    # activar solo el seleccionado
    torneo.activo = True

    db.session.commit()

    flash(f"Torneo {torneo.nombre} activado correctamente.", "success")

    return redirect(url_for("views.administrar_temporadas_view"))

# ============================
@views.route('/fixture/<bloque>')
@views.route('/fixture/<bloque>/<categoria>')
@cache_publico
def fixture(bloque, categoria=None):

    # ✅ Obtener temporada activa primero
    temporada_activa = Temporada.query.filter_by(activa=True).first()
    if not temporada_activa:
        flash("No hay una temporada activa", "danger")
        return redirect(url_for("views.index"))

    # ✅ Traer Apertura de la temporada activa
    torneo_apertura = Torneo.query.filter_by(
        activo = True,
        temporada_id=temporada_activa.id
    ).first()

    if not torneo_apertura:
        flash("No existe el torneo Apertura en la temporada activa", "danger")
        return redirect(url_for("views.index"))

    bloques = LIGA.bloques

    if bloque not in bloques:
        flash("Bloque inválido", "danger")
        return redirect(url_for("views.index"))

    categorias_bloque = [c.strip().lower() for c in bloques[bloque]]

    if categoria:
        categoria_db = categoria.strip().lower()
        if categoria_db not in categorias_bloque:
            flash("Categoría inválida", "danger")
            return redirect(url_for("views.index"))
        categorias_filtradas = [categoria_db]
        titulo = f"Fixture {categoria.capitalize()}"
    else:
        categorias_filtradas = categorias_bloque
        titulo = f"Fixture {bloque.capitalize()}"

    fechas_partidos = {}

    fases_playoff = list(FORMATO.FASES_PLAYOFF)

    # ====================================================
    # 1️⃣ FASE REGULAR
    # ====================================================
    partidos_fase_regular = (
        Partido.query
        .outerjoin(Partido.fase)
        .filter(
            Partido.torneo_id == torneo_apertura.id,
            func.lower(Partido.categoria).in_(categorias_filtradas),
            or_(
                Partido.fase_id == None,
                ~Fase.nombre.in_(fases_playoff)
            )
        )
        .order_by(Partido.jornada, Partido.fecha_partido, Partido.id)
        .options(
            joinedload(Partido.equipo_local),
            joinedload(Partido.equipo_visitante),
            joinedload(Partido.fase),
            selectinload(Partido.estadisticas_jugadores),
        )
        .all()
    )

    def agregar_goleadores(partido):
        partido.goleadores_local = []
        partido.goleadores_visitante = []

        for est in partido.estadisticas_jugadores:
            if est.cant_goles > 0:
                nombre = f"{est.jugador.nombre} {est.jugador.apellido}"

                if est.jugador.club_id == partido.equipo_local.club_id:
                    partido.goleadores_local.append({
                        "nombre": nombre,
                        "goles": est.cant_goles
                    })

                elif est.jugador.club_id == partido.equipo_visitante.club_id:
                    partido.goleadores_visitante.append({
                        "nombre": nombre,
                        "goles": est.cant_goles
                    })

    for partido in partidos_fase_regular:
        agregar_goleadores(partido)
        partido.es_ida_vuelta = False
        key = f"Jornada {partido.jornada}"
        fechas_partidos.setdefault(key, []).append(partido)

    # ====================================================
    # 2️⃣ PLAYOFFS
    # ====================================================
    partidos_playoff = (
        Partido.query
        .join(Partido.fase)
        .filter(
            Partido.torneo_id == torneo_apertura.id,
            func.lower(Partido.categoria).in_(categorias_filtradas),
            Fase.nombre.in_(fases_playoff)
        )
        .order_by(Fase.orden, Partido.jornada, Partido.id)
        .options(
            joinedload(Partido.equipo_local),
            joinedload(Partido.equipo_visitante),
            selectinload(Partido.estadisticas_jugadores),
        )
        .all()
    )

    for partido in partidos_playoff:
        agregar_goleadores(partido)
        partido.es_ida_vuelta = partido.fase.ida_vuelta
        key = partido.fase.nombre
        fechas_partidos.setdefault(key, []).append(partido)

    return render_template(
        "fixture_general.html",
        fechas_partidos=fechas_partidos,
        titulo=titulo,
        mostrar_resultados=True
    )

#----------------------------------
# CONSULTA DE ESTADISTICAS (GOLES Y TARJETAS)
#----------------------------------    
def consulta_estadistica(columna, categoria, limite=15):

    resultados = (
        db.session.query(
            Jugador.numero_carnet,
            Jugador.nombre,
            Jugador.apellido,
            Club.nombre.label("club_nombre"),
            func.coalesce(func.sum(columna), 0).label("total")
        )
        .join(Club, and_(Club.id == Jugador.club_id, Club.activo.is_(True)))
        .outerjoin(EstadoJugadorPartido, EstadoJugadorPartido.id_jugador == Jugador.numero_carnet)
        .outerjoin(Partido, Partido.id == EstadoJugadorPartido.id_partido)
        .outerjoin(Torneo, Partido.torneo_id == Torneo.id)
        .outerjoin(Temporada, Torneo.temporada_id == Temporada.id)
        .filter(
            func.lower(Partido.categoria) == categoria.lower(),
            Partido.jugado == True,
            Temporada.activa == True
        )
        .group_by(
            Jugador.numero_carnet,
            Jugador.nombre,
            Jugador.apellido,
            Club.nombre
        )
        .order_by(func.coalesce(func.sum(columna), 0).desc())
        .limit(limite)
        .all()
    )

    # 🔥 Fallback si no hay datos en temporada activa
    if not resultados:
        resultados = (
            db.session.query(
                Jugador.numero_carnet,
                Jugador.nombre,
                Jugador.apellido,
                Club.nombre.label("club_nombre"),
                literal(0).label("total")   # ✅ CORRECTO
            )
            .join(Club, and_(Club.id == Jugador.club_id, Club.activo.is_(True)))
            .order_by(func.random())
            .limit(limite)
            .all()
        )

    return resultados


# ========================== NUEVA FUNCIÓN ===============================
#   Calcula automáticamente:
#   - equipo con más goles (solo en la tabla mostrada)
#   - equipo con más amarillas (solo tabla mostrada)
#   - equipo con más rojas (solo tabla mostrada)
# ======================================================================

def calcular_estadisticas(goles, amarillas, rojas):
    goles_por_equipo = defaultdict(int)
    amarillas_por_equipo = defaultdict(int)
    rojas_por_equipo = defaultdict(int)

    # Sumatoria de GOLES (solo los que APARECEN en la tabla)
    for _, _, _, club, total in goles:
        goles_por_equipo[club] += total

    # Sumatoria de AMARILLAS
    for _, _, _, club, total in amarillas:
        amarillas_por_equipo[club] += total

    # Sumatoria de ROJAS
    for _, _, _, club, total in rojas:
        rojas_por_equipo[club] += total

    # Equipo con mejor goleadores
    mejor_goleo_equipo = max(goles_por_equipo, key=goles_por_equipo.get) if goles_por_equipo else "—"
    mejor_goleo_total = goles_por_equipo.get(mejor_goleo_equipo, 0)

    # Equipo más amonestado
    mas_amonestados_equipo = max(amarillas_por_equipo, key=amarillas_por_equipo.get) if amarillas_por_equipo else "—"
    mas_amonestados_total = amarillas_por_equipo.get(mas_amonestados_equipo, 0)

    # Equipo más expulsado
    mas_expulsados_equipo = max(rojas_por_equipo, key=rojas_por_equipo.get) if rojas_por_equipo else "—"
    mas_expulsados_total = rojas_por_equipo.get(mas_expulsados_equipo, 0)

    # 📌 Devolvemos TODO dentro de "stats"
    return {
        "stats": {
            "goles": {
                "titulo": "Equipo con más goles",
                "equipo": mejor_goleo_equipo,
                "valor": mejor_goleo_total,
                "icon": "⚽",
                "descripcion": "(Solo jugadores listados arriba)"
            },
            "amarillas": {
                "titulo": "Equipo con más amonestaciones",
                "equipo": mas_amonestados_equipo,
                "valor": mas_amonestados_total,
                "icon": "🟨",
                "descripcion": "(Solo jugadores listados arriba)"
            },
            "rojas": {
                "titulo": "Equipo con más expulsiones",
                "equipo": mas_expulsados_equipo,
                "valor": mas_expulsados_total,
                "icon": "🟥",
                "descripcion": "(Solo jugadores listados arriba)"
            }
        }
    }


# ========================== RUTA PRINCIPAL ==============================

@views.route('/goleadores/<categoria>')
@cache_publico
def mostrar_estadisticas(categoria):

    goles = consulta_estadistica(EstadoJugadorPartido.cant_goles, categoria, limite=15)
    amarillas = consulta_estadistica(EstadoJugadorPartido.tarjetas_amarillas, categoria, limite=10)
    rojas = consulta_estadistica(EstadoJugadorPartido.tarjetas_rojas, categoria, limite=10)

    # Calculamos estadísticas basadas SOLO en lo que se muestra
    estad = calcular_estadisticas(goles, amarillas, rojas)

    return render_template(
        'goleadores.html',
        categoria=categoria,
        goles=goles,
        amarillas=amarillas,
        rojas=rojas,
        stats=estad["stats"]   # 👈 AHORA SÍ EXISTE Y FUNCIONA
    )

# -----------------------------------------# TABLA DE POSICIONES
# ===========================================
# RECALCULAR TABLA DE POSICIONES EN MEMORIA
# ===========================================
def recalcular_tabla_posiciones(categoria):
    """
    Recalcula la tabla de posiciones de la categoría indicada
    SOLO para la temporada activa.
    """

    categoria = categoria.lower()

    # 1️⃣ Obtener temporada activa
    temporada_activa = _temporada_activa()
    torneo_activo = _torneo_activo()
    if not temporada_activa or not torneo_activo:
        return []

    # 2️⃣ Traer equipos de la categoría (podrías filtrarlos por torneo si querés ser más estricto)
    equipos = (
        db.session.query(Equipo)
        .join(Club, Equipo.club_id == Club.id)
        .filter(func.lower(Equipo.categoria) == categoria, Club.activo.is_(True), Equipo.activo.is_(True))
        .all()
    )

    if not equipos:
        return []

    tabla = []
    for e in equipos:
        tabla.append({
            'id_equipo': e.id,
            'nombre_equipo': e.club.nombre if e.club else "Sin Club",
            'escudo_url': e.club.escudo_url if e.club else None,
            'categoria': e.categoria,
            'partidos_jugados': 0,
            'partidos_ganados': 0,
            'partidos_empatados': 0,
            'partidos_perdidos': 0,
            'goles_a_favor': 0,
            'goles_en_contra': 0,
            'cantidad_puntos': 0,
            'diferencia_gol': 0
        })

    equipos_map = {e['id_equipo']: e for e in tabla}

    # 3️⃣ Traer partidos SOLO de la temporada activa
    partidos = (
        db.session.query(Partido)
        .join(Torneo, Partido.torneo_id == Torneo.id)
        .outerjoin(Fase, Partido.fase_id == Fase.id)
        .filter(
            func.lower(Partido.categoria) == categoria,
            Partido.jugado == True,
            Partido.torneo_id == torneo_activo.id,   # 🔥 FILTRO CLAVE
            or_(
                Partido.fase_id == None,
                Fase.nombre == "Regular"
            )
        )
        .all()
    )

    # 4️⃣ Calcular estadísticas
    for p in partidos:
        local = equipos_map.get(p.equipo_local_id)
        visita = equipos_map.get(p.equipo_visitante_id)

        if not local or not visita:
            continue

        local['partidos_jugados'] += 1
        visita['partidos_jugados'] += 1

        local['goles_a_favor'] += p.goles_local
        local['goles_en_contra'] += p.goles_visitante
        visita['goles_a_favor'] += p.goles_visitante
        visita['goles_en_contra'] += p.goles_local

        if p.goles_local > p.goles_visitante:
            local['partidos_ganados'] += 1
            visita['partidos_perdidos'] += 1
            local['cantidad_puntos'] += 3

        elif p.goles_local < p.goles_visitante:
            visita['partidos_ganados'] += 1
            local['partidos_perdidos'] += 1
            visita['cantidad_puntos'] += 3

        else:
            local['partidos_empatados'] += 1
            visita['partidos_empatados'] += 1
            local['cantidad_puntos'] += 1
            visita['cantidad_puntos'] += 1

        local['diferencia_gol'] = local['goles_a_favor'] - local['goles_en_contra']
        visita['diferencia_gol'] = visita['goles_a_favor'] - visita['goles_en_contra']

    # 5️⃣ Ordenar tabla
    tabla.sort(
        key=lambda x: (
            -x['cantidad_puntos'],
            -x['diferencia_gol'],
            -x['goles_a_favor'],
            x['nombre_equipo']
        )
    )

    return tabla
# =========================
# CALCULAR RACHAS
# =========================
def calcular_rachas(tabla, categoria, torneo_activo=None):
    """
    Devuelve un diccionario con rachas de los últimos 5 partidos
    de cada equipo SOLO de la temporada activa.
    Una sola consulta para toda la categoría (antes eran 2 por equipo).
    """
    if torneo_activo is None:
        torneo_activo = _torneo_activo()

    if not torneo_activo:
        return {}

    ids = [e['id_equipo'] for e in tabla]
    partidos = (
        db.session.query(
            Partido.equipo_local_id, Partido.equipo_visitante_id,
            Partido.goles_local, Partido.goles_visitante,
        )
        .outerjoin(Fase, Partido.fase_id == Fase.id)
        .filter(
            func.lower(Partido.categoria) == categoria.lower(),
            Partido.jugado == True,
            Partido.torneo_id == torneo_activo.id,
            or_(Partido.fase_id == None, Fase.nombre == "Regular"),
        )
        .order_by(Partido.fecha_partido.desc(), Partido.id.desc())
        .all()
    )

    ultimos = {i: [] for i in ids}
    for local_id, visita_id, gl, gv in partidos:
        for eq_id, gf, gc in ((local_id, gl, gv), (visita_id, gv, gl)):
            lista = ultimos.get(eq_id)
            if lista is not None and len(lista) < 5:
                lista.append("G" if gf > gc else "E" if gf == gc else "P")

    return {e['nombre_equipo']: ultimos[e['id_equipo']] for e in tabla}
def partidos_regulares_cronologicos(categoria, torneo_activo=None):
    """Partidos jugados de la fase regular, del más viejo al más nuevo, como
    (local_id, visita_id, goles_local, goles_visita). Base de las estadísticas de equipos."""
    if torneo_activo is None:
        torneo_activo = _torneo_activo()
    if not torneo_activo:
        return []
    filas = (
        db.session.query(
            Partido.equipo_local_id, Partido.equipo_visitante_id,
            Partido.goles_local, Partido.goles_visitante,
        )
        .outerjoin(Fase, Partido.fase_id == Fase.id)
        .filter(
            func.lower(Partido.categoria) == categoria.lower(),
            Partido.jugado == True,
            Partido.torneo_id == torneo_activo.id,
            or_(Partido.fase_id == None, Fase.nombre == "Regular"),
        )
        .order_by(Partido.fecha_partido.asc(), Partido.id.asc())
        .all()
    )
    return [tuple(f) for f in filas]
# ===========================================
# RUTA DE RECALCULO MANUAL (DEBUG)
# ===========================================
@views.route('/recalcular_tabla/<categoria>', methods=['POST'])
@admin_required
def recalcular_tabla_manual(categoria):
    # Solo POST (con token CSRF): modifica la tabla, así que no puede dispararse con un enlace.
    categoria = categoria.lower()
    if categoria not in LIGA.slugs_categorias:
        return Response("Categoría inválida.", status=400, mimetype="text/plain")

    recalcular_tabla_posiciones(categoria)
    return Response("Tabla recalculada.", mimetype="text/plain")


# ===========================================
# TABLA DE POSICIONES
# ===========================================
@views.route('/tabla_posiciones/<categoria>')
@cache_publico
def tabla_posiciones(categoria):
    categoria = categoria.lower()
    categorias_validas = LIGA.slugs_categorias

    if categoria not in categorias_validas:
        flash("La categoría solicitada no existe.", "danger")
        return redirect(url_for('views.index'))

    tabla = recalcular_tabla_posiciones(categoria)

    if not tabla:
        flash(f"No hay datos cargados para {categoria}.", "warning")
        return render_template(
            'tabla_posiciones.html',
            tabla=[],
            categoria=categoria,
            stats=None,
            estadisticas=[],
            rachas={},
            cruces=[]
        )

    # Estadísticas destacadas
    stats = {
        "mas_goleador": max(tabla, key=lambda e: e['goles_a_favor']),
        "menos_goleado": min(tabla, key=lambda e: e['goles_en_contra']),
        "mejor_diferencia": max(tabla, key=lambda e: e['diferencia_gol']),
    }

    # Rachas
    rachas = calcular_rachas(tabla, categoria)

    # Tarjetas de estadísticas (mejor local, racha, goleada...)
    estadisticas = calcular_estadisticas_equipos(tabla, partidos_regulares_cronologicos(categoria))

    # Cruces
    cruces = FORMATO.cruces_clasificados(tabla)

    return render_template(
        'tabla_posiciones.html',
        tabla=tabla,
        categoria=categoria,
        stats=stats,
        estadisticas=estadisticas,
        rachas=rachas,
        cruces=cruces
    )

# -----------------------------------------
#LOGIN
# ---------------- AUTENTICACIÓN: validaciones y límites ----------------
NOMBRE_MAX = 120
EMAIL_MAX = 200  # columna Usuario.email
_RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MENSAJE_LOGIN = "Email o contraseña incorrectos."
# El login es solo para el equipo de la liga; el público ve el sitio sin cuenta.
# 'demo' se mantiene para la cuenta de solo-lectura del modo escaparate.
ROLES_CON_LOGIN = {"administrador", "periodista", "delegado", DEMO_ROLE}

_VENTANA_LOGIN = 15 * 60
_LOGIN_POR_PAR = LimitadorIntentos(5, _VENTANA_LOGIN)       # misma IP + mismo email
_LOGIN_POR_IP = LimitadorIntentos(20, _VENTANA_LOGIN)       # una IP probando muchos emails
_LOGIN_POR_EMAIL = LimitadorIntentos(30, _VENTANA_LOGIN)    # ataque distribuido a un email
_HASH_FALSO = generate_password_hash("contrasena-inexistente")  # iguala el tiempo si el email no existe


def _ip_cliente():
    return request.remote_addr or "?"


def _validar_nombre_email(nombre, email):
    """Mensaje de error si el nombre o el email no son válidos, o None."""
    if not nombre or len(nombre) > NOMBRE_MAX:
        return f"El nombre es obligatorio y admite hasta {NOMBRE_MAX} caracteres."
    if len(email) > EMAIL_MAX or not _RE_EMAIL.match(email):
        return "Ingresá un email válido."
    return None


def _respuesta_429(plantilla, espera, motivo):
    minutos = max(1, -(-espera // 60))
    flash(f"{motivo} Probá de nuevo en {minutos} min.", "danger")
    resp = current_app.make_response((render_template(plantilla), 429))
    resp.headers["Retry-After"] = str(espera)
    return resp


# ---------------- LOGIN ----------------
@views.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = (request.form.get('email') or '').strip()
        password = request.form.get('password') or ''

        ip = _ip_cliente()
        clave_email = email.lower()[:EMAIL_MAX]
        claves = ((_LOGIN_POR_PAR, (ip, clave_email)), (_LOGIN_POR_IP, ip), (_LOGIN_POR_EMAIL, clave_email))
        espera = max(lim.segundos_de_espera(k) for lim, k in claves)
        if espera:
            return _respuesta_429('login.html', espera, "Demasiados intentos fallidos.")

        try:
            usuario = Usuario.query.filter_by(email=email).first()

            # Mismo mensaje y mismo costo de CPU exista o no el email (no revela cuentas).
            if usuario:
                # Cuenta dada de baja: mismo rechazo que una clave incorrecta.
                rol_usuario = (usuario.rol or "").lower().strip()
                valida = (usuario.check_password(password) and bool(usuario.activo)
                          and rol_usuario in ROLES_CON_LOGIN)
            else:
                check_password_hash(_HASH_FALSO, password)
                valida = False

            if not valida:
                for lim, k in claves:
                    lim.registrar_fallo(k)
                flash(MENSAJE_LOGIN, "danger")
                return redirect(url_for('views.login'))

            _LOGIN_POR_PAR.olvidar((ip, clave_email))

            # Sesión nueva al autenticar (evita fijación de sesión); se conserva solo
            # la elección de tema/color del modo escaparate.
            conservar = {k: session[k] for k in ("tema", "marca") if k in session}
            session.clear()
            session.update(conservar)
            login_user(usuario)

            # Redirigir según el rol
            rol = usuario.rol.lower().strip()  # Normalizamos capitalización y espacios

            if rol == "administrador":
                return redirect(url_for('views.adminview'))

            if rol == "periodista":
                return redirect(url_for('views.panel_periodista'))

            if rol == "delegado":
                return redirect(url_for('delegado.panel'))

            # Rol 'demo' (cuenta de solo lectura) → página principal
            return redirect(url_for('views.index'))

        except Exception:
            db.session.rollback()
            current_app.logger.exception("Error al iniciar sesión")
            flash("Ocurrió un error al iniciar sesión. Probá de nuevo en unos segundos.", "danger")
            return redirect(url_for('views.login'))

    return render_template('login.html')


# ---------------- LOGOUT ----------------
@views.route('/logout', methods=['GET', 'POST'])
@login_required
def logout():
    # Solo POST cierra sesión (un GET desde otro sitio no puede desloguear a nadie);
    # los enlaces "Salir" de las plantillas envían el formulario oculto de _logout_form.html.
    if request.method == 'GET':
        return redirect(url_for('views.index'))
    logout_user()
    flash("Sesión cerrada correctamente.", "success")
    return redirect(url_for('views.login'))

def _estado_liga():
    """Resumen para el inicio del panel: temporada y torneo activos, partidos y clubes."""
    temporada = Temporada.query.filter_by(activa=True).first()
    torneo = Torneo.query.filter_by(activo=True).first()
    estado = {"temporada": temporada, "torneo": torneo, "clubes": Club.query.filter(Club.activo.is_(True)).count(),
              "jugados": 0, "pendientes": 0}
    if torneo:
        estado["jugados"] = Partido.query.filter_by(torneo_id=torneo.id, jugado=True).count()
        estado["pendientes"] = Partido.query.filter_by(torneo_id=torneo.id, jugado=False).count()
    return estado


# ---------------- DASHBOARD ----------------
@views.route('/dashboard')
@login_required
def dashboard():
    role = current_user.rol

    if role == 'administrador':
        return render_template('adminview.html', usuario=current_user, estado=_estado_liga())

    if role == 'periodista':
        return render_template('panelperiodista.html', usuario=current_user)

    if role == 'delegado':
        return redirect(url_for('delegado.panel'))

    # usuario común
    return render_template('index.html', usuario=current_user)
    
#-------------------------PERIODISTA VIEW-----------------------
from functools import wraps

def role_required(*roles):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if current_user.rol not in roles:
                return abort(403)  # acceso denegado
            return f(*args, **kwargs)
        return wrapper
    return decorator

@views.route('/panel_periodista')
@login_required
@role_required('periodista')
def panel_periodista():
    return render_template('panelperiodista.html')
from app.utils.email_utils import enviar_mail_periodista


import secrets
import string

def generar_password(longitud=10):
    """Genera una contraseña aleatoria segura."""
    caracteres = string.ascii_letters + string.digits
    return ''.join(secrets.choice(caracteres) for _ in range(longitud))

def _render_periodistas(nombre, email):
    periodistas = (
        Usuario.query
        .filter(Usuario.rol == 'periodista', Usuario.es_demo.is_(False))
        .order_by(func.lower(Usuario.nombre_completo), Usuario.id_usuario)
        .all()
    )
    return render_template(
        "plantillasAdmin/crear_periodista.html",
        nombre=nombre, email=email, periodistas=periodistas,
    )


@views.route('/crear_periodista', methods=['GET', 'POST'])
@admin_required
def crear_periodista():
    from app.utils.email_utils import enviar_mail_periodista

    if request.method == 'POST':
        nombre = " ".join((request.form.get('nombre_completo') or '').split())
        email = (request.form.get('email') or '').strip()
        email_confirm = (request.form.get('email_confirm') or '').strip()

        error = _validar_nombre_email(nombre, email)
        if error:
            flash(error, "danger")
            return _render_periodistas(nombre, email)

        # Verificar que los emails coincidan
        if email != email_confirm:
            flash("Los correos electrónicos no coinciden.", "danger")
            # Renderizamos el template con los valores ingresados
            return _render_periodistas(nombre, email)

        # Verificar si ya existe (sin distinguir mayúsculas)
        if Usuario.query.filter(func.lower(Usuario.email) == email.lower()).first():
            flash("El email ya está registrado.", "danger")
            return _render_periodistas(nombre, email)

        # Generar contraseña automáticamente
        import secrets, string
        caracteres = string.ascii_letters + string.digits
        password = ''.join(secrets.choice(caracteres) for _ in range(12))

        periodista = Usuario(
            nombre_completo=nombre,
            email=email,
            rol='periodista',
            debe_cambiar_password=True,  # la clave del mail es temporal
        )
        periodista.set_password(password)
        try:
            db.session.add(periodista)
            db.session.commit()
        except IntegrityError:  # alta simultánea del mismo email
            db.session.rollback()
            flash("El email ya está registrado.", "danger")
            return _render_periodistas(nombre, email)

        # Enviar mail con contraseña generada
        enviar_mail_periodista(email, nombre, password)

        flash("Periodista creado y credenciales enviadas por email.", "success")
        return redirect(url_for('views.crear_periodista'))

    # GET: simplemente renderizamos template vacío
    return _render_periodistas("", "")


# ---------------- LISTADO / EDICIÓN / BAJA DE PERIODISTAS ----------------
def _periodista_o_404(id_usuario):
    """Periodista real (no admin, usuario común ni cuenta demo) o 404."""
    p = db.session.get(Usuario, id_usuario)
    if p is None or (p.rol or "").lower().strip() != "periodista" or p.es_demo:
        abort(404)
    return p


@views.route('/periodistas/<int:id_usuario>/email', methods=['POST'])
@admin_required
def editar_email_periodista(id_usuario):
    periodista = _periodista_o_404(id_usuario)
    email = (request.form.get('email') or '').strip()

    error = _validar_nombre_email(periodista.nombre_completo or "-", email)
    if error:
        flash(error, "danger")
        return redirect(url_for('views.crear_periodista'))

    repetido = Usuario.query.filter(
        func.lower(Usuario.email) == email.lower(),
        Usuario.id_usuario != periodista.id_usuario,
    ).first()
    if repetido:
        flash("Ese email ya está registrado.", "danger")
        return redirect(url_for('views.crear_periodista'))

    try:
        periodista.email = email
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Ese email ya está registrado.", "danger")
        return redirect(url_for('views.crear_periodista'))
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al editar el email del periodista")
        flash("No se pudo guardar el email. Probá de nuevo.", "danger")
        return redirect(url_for('views.crear_periodista'))

    flash("Email actualizado.", "success")
    return redirect(url_for('views.crear_periodista'))


def _cambiar_estado_periodista(id_usuario, activo):
    periodista = _periodista_o_404(id_usuario)
    try:
        periodista.activo = activo
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al cambiar el estado del periodista")
        flash("No se pudo cambiar el estado. Probá de nuevo.", "danger")
        return redirect(url_for('views.crear_periodista'))
    nombre = periodista.nombre_completo or periodista.email
    if activo:
        flash(f"«{nombre}» fue dado de alta y puede volver a publicar.", "success")
    else:
        flash(f"«{nombre}» fue dado de baja y ya no puede publicar. Su contenido se conserva.", "success")
    return redirect(url_for('views.crear_periodista'))


@views.route('/periodistas/<int:id_usuario>/baja', methods=['POST'])
@admin_required
def baja_periodista(id_usuario):
    return _cambiar_estado_periodista(id_usuario, False)


@views.route('/periodistas/<int:id_usuario>/alta', methods=['POST'])
@admin_required
def alta_periodista(id_usuario):
    return _cambiar_estado_periodista(id_usuario, True)


# ---------------- DELEGADOS (carga de goles en vivo) ----------------
def _render_delegados(nombre="", email="", club_id=None, credencial=None):
    """Alta y listado de delegados. `credencial` = (nombre, email, clave) se muestra UNA vez, sin
    pasar por la cookie de sesión (por eso no se manda con flash())."""
    delegados = (
        Usuario.query
        .filter(Usuario.rol == 'delegado', Usuario.es_demo.is_(False))
        .order_by(func.lower(Usuario.nombre_completo), Usuario.id_usuario)
        .all()
    )
    clubes = Club.query.filter(Club.activo.is_(True)).order_by(func.lower(Club.nombre)).all()
    return render_template(
        "plantillasAdmin/crear_delegado.html",
        nombre=nombre, email=email, club_id=club_id, delegados=delegados, clubes=clubes, credencial=credencial,
    )


def _club_activo_o_none(valor):
    try:
        club = db.session.get(Club, int(valor))
    except (TypeError, ValueError):
        return None
    return club if club is not None and club.activo else None


@views.route('/crear_delegado', methods=['GET', 'POST'])
@admin_required
def crear_delegado():
    if request.method == 'GET':
        return _render_delegados()

    nombre = " ".join((request.form.get('nombre_completo') or '').split())
    email = (request.form.get('email') or '').strip()
    club = _club_activo_o_none(request.form.get('club_id'))
    club_id = club.id if club else None

    error = _validar_nombre_email(nombre, email)
    if error:
        flash(error, "danger")
        return _render_delegados(nombre, email, club_id)
    if club is None:
        flash("Elegí el club del delegado.", "danger")
        return _render_delegados(nombre, email, club_id)
    if Usuario.query.filter(func.lower(Usuario.email) == email.lower()).first():
        flash("El email ya está registrado.", "danger")
        return _render_delegados(nombre, email, club_id)

    clave = generar_password(10)
    delegado = Usuario(nombre_completo=nombre, email=email, rol='delegado', club_id=club.id,
                       debe_cambiar_password=True)  # la clave que ve el admin es temporal
    delegado.set_password(clave)
    try:
        db.session.add(delegado)
        db.session.commit()
    except IntegrityError:  # alta simultánea del mismo email
        db.session.rollback()
        flash("El email ya está registrado.", "danger")
        return _render_delegados(nombre, email, club_id)

    flash("Delegado creado. Pasale estos datos: la contraseña no se vuelve a mostrar.", "success")
    return _render_delegados(credencial=(nombre, email, clave))


def _delegado_o_404(id_usuario):
    d = db.session.get(Usuario, id_usuario)
    if d is None or (d.rol or "").lower().strip() != "delegado" or d.es_demo:
        abort(404)
    return d


@views.route('/delegados/<int:id_usuario>/baja', methods=['POST'])
@admin_required
def baja_delegado(id_usuario):
    return _cambiar_estado_delegado(id_usuario, False)


@views.route('/delegados/<int:id_usuario>/alta', methods=['POST'])
@admin_required
def alta_delegado(id_usuario):
    return _cambiar_estado_delegado(id_usuario, True)


def _cambiar_estado_delegado(id_usuario, activo):
    d = _delegado_o_404(id_usuario)
    try:
        d.activo = activo
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al cambiar el estado del delegado")
        flash("No se pudo cambiar el estado. Probá de nuevo.", "danger")
        return redirect(url_for('views.crear_delegado'))
    nombre = d.nombre_completo or d.email
    flash(f"«{nombre}» fue dado de alta." if activo else f"«{nombre}» fue dado de baja y ya no puede cargar resultados.", "success")
    return redirect(url_for('views.crear_delegado'))


@views.route('/delegados/<int:id_usuario>/clave', methods=['POST'])
@admin_required
def nueva_clave_delegado(id_usuario):
    """Genera otra contraseña temporal (se olvidó la suya). Se muestra una sola vez."""
    d = _delegado_o_404(id_usuario)
    clave = generar_password(10)
    try:
        d.set_password(clave)
        d.debe_cambiar_password = True
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al regenerar la clave del delegado")
        flash("No se pudo generar la contraseña. Probá de nuevo.", "danger")
        return redirect(url_for('views.crear_delegado'))
    flash("Contraseña nueva generada: la anterior ya no sirve.", "success")
    return _render_delegados(credencial=(d.nombre_completo or d.email, d.email, clave))


# ---------------- ADMIN VIEW ----------------
@views.route('/adminview')
@admin_required
def adminview():
    return render_template('adminview.html', usuario=current_user, estado=_estado_liga())


# ---------------- CAPTURAS PARA REDES SOCIALES ----------------
TIPOS_CAPTURA_LABEL = {
    "tabla_posiciones": "Tabla de posiciones",
    "resultados": "Resultados de la fecha",
    "proxima_fecha": "Próxima fecha",
}


@views.route('/admin/capturas')
@admin_required
def admin_capturas():
    temporada_activa = Temporada.query.filter_by(activa=True).first()

    capturas = []
    if temporada_activa:
        capturas = (
            CapturaJornada.query
            .filter_by(temporada_id=temporada_activa.id)
            .order_by(CapturaJornada.jornada.desc(), CapturaJornada.bloque, CapturaJornada.categoria, CapturaJornada.tipo)
            .all()
        )

    grupos = defaultdict(lambda: defaultdict(dict))
    for c in capturas:
        grupos[(c.bloque, c.jornada)][c.categoria][c.tipo] = c

    grupos_ordenados = sorted(grupos.items(), key=lambda kv: (-kv[0][1], kv[0][0]))

    return render_template(
        'plantillasAdmin/capturas_redes.html',
        temporada=temporada_activa,
        grupos=grupos_ordenados,
        tipos_label=TIPOS_CAPTURA_LABEL,
        bloques=list(BLOQUES_CATEGORIAS.keys()),
    )


def _slug_archivo(texto):
    """Nombre de archivo seguro: sin tildes, espacios ni caracteres raros."""
    base = unicodedata.normalize('NFKD', str(texto)).encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^A-Za-z0-9]+', '-', base).strip('-') or 'captura'


def _bajar_captura(captura):
    """Descarga los bytes de la imagen guardada en Cloudinary (URL de nuestra base)."""
    resp = requests.get(captura.cloudinary_url, timeout=15)
    resp.raise_for_status()
    return resp.content


def _capturas_temporada_activa(**filtros):
    temporada = Temporada.query.filter_by(activa=True).first()
    if not temporada:
        return []
    return (
        CapturaJornada.query
        .filter_by(temporada_id=temporada.id, **filtros)
        .order_by(CapturaJornada.categoria, CapturaJornada.tipo)
        .all()
    )


@views.route('/admin/capturas/<int:captura_id>/descargar')
@admin_required
def descargar_captura(captura_id):
    temporada = Temporada.query.filter_by(activa=True).first()
    captura = (
        CapturaJornada.query.filter_by(id=captura_id, temporada_id=temporada.id).first()
        if temporada else None
    )
    if not captura:
        abort(404)
    try:
        contenido = _bajar_captura(captura)
    except requests.RequestException:
        current_app.logger.exception("No se pudo bajar la captura %s", captura_id)
        abort(502)
    nombre = f"Jornada{captura.jornada}_{_slug_archivo(captura.categoria)}_{captura.tipo}.png"
    return send_file(io.BytesIO(contenido), mimetype='image/png', as_attachment=True, download_name=nombre)


@views.route('/admin/capturas/descargar')
@admin_required
def descargar_capturas_zip():
    bloque = (request.args.get('bloque') or '').strip().lower()
    categoria = (request.args.get('categoria') or '').strip()
    if bloque not in BLOQUES_CATEGORIAS:
        abort(400)
    try:
        jornada = _entero_positivo(request.args.get('jornada') or '', JORNADA_MAX)
    except ValueError:
        abort(400)

    filtros = {'bloque': bloque, 'jornada': jornada}
    if categoria:
        filtros['categoria'] = categoria
    capturas = _capturas_temporada_activa(**filtros)
    if not capturas:
        abort(404)

    buffer = io.BytesIO()
    try:
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_STORED) as zf:
            for c in capturas:
                ruta = f"{c.tipo}.png" if categoria else f"{_slug_archivo(c.categoria)}/{c.tipo}.png"
                zf.writestr(ruta, _bajar_captura(c))
    except requests.RequestException:
        current_app.logger.exception("No se pudo armar el ZIP de capturas")
        abort(502)
    buffer.seek(0)

    nombre = f"Jornada{jornada}_{_slug_archivo(categoria) if categoria else bloque.capitalize()}.zip"
    return send_file(buffer, mimetype='application/zip', as_attachment=True, download_name=nombre)


@views.route('/admin/capturas/generar', methods=['POST'])
@admin_required
def generar_capturas_manual():
    bloque = (request.form.get('bloque') or '').strip().lower()
    jornada_raw = (request.form.get('jornada') or '').strip()

    if bloque not in BLOQUES_CATEGORIAS:
        flash('Bloque inválido.', 'danger')
        return redirect(url_for('views.admin_capturas'))

    try:
        jornada = _entero_positivo(jornada_raw, JORNADA_MAX)
    except ValueError:
        flash(f'La jornada debe ser un número entre 1 y {JORNADA_MAX}.', 'danger')
        return redirect(url_for('views.admin_capturas'))

    try:
        generadas = generar_capturas_jornada(bloque=bloque, jornada=jornada)
    except Exception:
        current_app.logger.exception("Error generando capturas manuales")
        flash('No se pudieron generar las capturas. Intentá de nuevo.', 'danger')
        return redirect(url_for('views.admin_capturas'))
    if generadas:
        flash(f'Se generaron {len(generadas)} capturas para {bloque.capitalize()} - Jornada {jornada}.', 'success')
    elif LIGA.demo:
        flash('En la demo no se generan capturas: en una liga real se crean solas al completarse la jornada.', 'info')
    else:
        flash('No se generó ninguna captura. Revisá que existan partidos cargados para esa jornada.', 'danger')

    return redirect(url_for('views.admin_capturas'))



# ------------------------- CLUBES (alta, edición, baja/alta) -------------------------#
# Los clubes no se eliminan: se dan de baja (activo=False) cuando no participan de una
# temporada y se vuelven a dar de alta después, conservando todo su historial.
# CSRF: lo valida CSRFProtect (Flask-WTF) de forma global, ver app/__init__.py.
CLUB_NOMBRE_MAX = 150
CLUB_LOCALIDAD_MAX = 120
ESCUDO_MAX_BYTES = 2 * 1024 * 1024  # 2 MB


def _validar_escudo(archivo, que="escudo", max_bytes=None):
    """Devuelve un mensaje de error si el archivo no es una imagen válida, o None.

    Comprueba extensión, firma real del archivo (PNG/JPEG/WEBP) y tamaño máximo.
    """
    max_bytes = max_bytes or ESCUDO_MAX_BYTES
    if not archivo or not archivo.filename:
        return None
    femenino = que in ("foto", "imagen")
    art = "La" if femenino else "El"
    if not allowed_file(archivo.filename):
        return f"{art} {que} debe ser una imagen JPG, PNG o WEBP."
    cabecera = archivo.stream.read(16)
    archivo.stream.seek(0, os.SEEK_END)
    tamano = archivo.stream.tell()
    archivo.stream.seek(0)
    es_imagen = (
        cabecera.startswith(b"\x89PNG\r\n\x1a\n")
        or cabecera.startswith(b"\xff\xd8\xff")
        or (cabecera[:4] == b"RIFF" and cabecera[8:12] == b"WEBP")
    )
    if not es_imagen:
        return f"El archivo {'de la ' + que if femenino else 'del ' + que} no es una imagen válida."
    if tamano > max_bytes:
        return f"{art} {que} supera el máximo de {max_bytes // (1024 * 1024)} MB."
    return None


def _subir_escudo(archivo, carpeta="escudosclubes"):
    """Sube una imagen a Cloudinary y devuelve su URL (None en demo, False si falla)."""
    if LIGA.demo:
        flash("En la demo no se guardan imágenes.", "info")
        return None
    try:
        resultado = cloudinary.uploader.upload(archivo, folder=carpeta)
        return resultado.get("secure_url")
    except Exception:
        current_app.logger.exception("Falló la subida del escudo a Cloudinary")
        return False


def _datos_club_form():
    """Lee y normaliza nombre/localidad. Devuelve (nombre, localidad, error)."""
    nombre = " ".join((request.form.get("nombre") or "").split())
    localidad = " ".join((request.form.get("localidad") or "").split())
    if not nombre:
        return nombre, localidad, "El nombre del club es obligatorio."
    if len(nombre) > CLUB_NOMBRE_MAX:
        return nombre, localidad, f"El nombre no puede superar {CLUB_NOMBRE_MAX} caracteres."
    if len(localidad) > CLUB_LOCALIDAD_MAX:
        return nombre, localidad, f"La localidad no puede superar {CLUB_LOCALIDAD_MAX} caracteres."
    return nombre, localidad, None


def _club_duplicado(nombre, excluir_id=None):
    q = Club.query.filter(func.lower(Club.nombre) == nombre.lower())
    if excluir_id is not None:
        q = q.filter(Club.id != excluir_id)
    return q.first() is not None


@views.route("/cargar_clubes", methods=["GET", "POST"])
@admin_required
def cargar_clubes():
    if request.method == "POST":
        return _alta_club()

    clubes = Club.query.order_by(Club.activo.desc(), func.lower(Club.nombre)).all()
    return render_template(
        "plantillasAdmin/cargar_clubes.html",
        clubes=clubes,
    )


def _alta_club():
    nombre, localidad, error = _datos_club_form()
    archivo = request.files.get("escudo")

    if not error:
        if _club_duplicado(nombre):
            error = "El club ya existe en la base de datos."
        else:
            error = _validar_escudo(archivo)
    if error:
        flash(error, "danger")
        return redirect(url_for("views.cargar_clubes"))

    escudo_url = None
    if archivo and archivo.filename:
        escudo_url = _subir_escudo(archivo)
        if escudo_url is False:
            flash("No se pudo subir el escudo. Intentá de nuevo.", "danger")
            return redirect(url_for("views.cargar_clubes"))

    db.session.add(Club(nombre=nombre, localidad=localidad or None, escudo_url=escudo_url))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("El club ya existe en la base de datos.", "danger")
        return redirect(url_for("views.cargar_clubes"))

    flash("Club cargado correctamente.", "success")
    return redirect(url_for("views.cargar_clubes"))


@views.route("/clubes/<int:club_id>/editar", methods=["POST"])
@admin_required
def editar_club(club_id):
    club = Club.query.get_or_404(club_id)
    nombre, localidad, error = _datos_club_form()
    archivo = request.files.get("escudo")

    if not error and _club_duplicado(nombre, excluir_id=club.id):
        error = "Ya existe otro club con ese nombre."
    if not error:
        error = _validar_escudo(archivo)
    if error:
        flash(error, "danger")
        return redirect(url_for("views.cargar_clubes"))

    if archivo and archivo.filename:
        nueva_url = _subir_escudo(archivo)
        if nueva_url is False:
            flash("No se pudo subir el escudo. Intentá de nuevo.", "danger")
            return redirect(url_for("views.cargar_clubes"))
        if nueva_url:
            club.escudo_url = nueva_url

    club.nombre = nombre
    club.localidad = localidad or None
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Ya existe otro club con ese nombre.", "danger")
        return redirect(url_for("views.cargar_clubes"))

    flash(f"Club «{club.nombre}» actualizado.", "success")
    return redirect(url_for("views.cargar_clubes"))


@views.route("/clubes/<int:club_id>/baja", methods=["POST"])
@admin_required
def baja_club(club_id):
    club = Club.query.get_or_404(club_id)
    club.activo = False
    db.session.commit()
    flash(f"«{club.nombre}» fue dado de baja. Su historial se conserva.", "success")
    return redirect(url_for("views.cargar_clubes"))


@views.route("/clubes/<int:club_id>/alta", methods=["POST"])
@admin_required
def alta_club(club_id):
    club = Club.query.get_or_404(club_id)
    club.activo = True
    db.session.commit()
    flash(f"«{club.nombre}» fue dado de alta nuevamente.", "success")
    return redirect(url_for("views.cargar_clubes"))


#-------------------------EQUIPOS (alta, baja/alta por categoría)-----------------------#
# Los equipos no se eliminan: se dan de baja (activo=False) cuando el club no presenta esa
# categoría en la temporada, y se reactivan después conservando jugadores e historial.
CATEGORIAS_EQUIPO = ["Primera", "Reserva", "Quinta", "Sexta", "Septima"]
CATEGORIAS_EQUIPO_LABEL = {"Septima": "Séptima"}


def _clubes_con_equipos():
    clubes = (
        Club.query.filter(Club.activo.is_(True))
        .order_by(func.lower(Club.nombre))
        .all()
    )
    orden = {c: i for i, c in enumerate(CATEGORIAS_EQUIPO)}
    return [
        (club, sorted(club.equipos, key=lambda e: orden.get(e.categoria, 99)))
        for club in clubes
    ]


@views.route("/cargar_equipos", methods=["GET", "POST"])
@admin_required
def cargar_equipos():
    if request.method == "POST":
        return _alta_equipo()

    clubes = Club.query.filter(Club.activo.is_(True)).order_by(func.lower(Club.nombre)).all()
    return render_template(
        "plantillasAdmin/cargar_equipos.html",
        clubes=clubes,
        clubes_equipos=_clubes_con_equipos(),
        categorias=CATEGORIAS_EQUIPO,
        labels=CATEGORIAS_EQUIPO_LABEL,
        club_seleccionado=request.args.get("club", type=int),
    )


def _alta_equipo():
    try:
        club_id = int(request.form.get("club_id"))
    except (TypeError, ValueError):
        flash("Club inválido.", "danger")
        return redirect(url_for("views.cargar_equipos"))

    categoria = request.form.get("categoria")
    if categoria not in CATEGORIAS_EQUIPO:
        flash("Debe seleccionar una categoría válida.", "danger")
        return redirect(url_for("views.cargar_equipos", club=club_id))

    club = Club.query.get(club_id)
    if not club or not club.activo:
        flash("El club seleccionado no existe o está dado de baja.", "danger")
        return redirect(url_for("views.cargar_equipos"))

    existe = Equipo.query.filter_by(club_id=club_id, categoria=categoria).first()
    if existe:
        if not existe.activo:
            flash(f"{club.nombre} ya tiene {categoria}, pero está dada de baja. Reactivala desde la tabla.", "warning")
        else:
            flash(f"La categoría {categoria} ya está cargada para este club.", "warning")
        return redirect(url_for("views.cargar_equipos", club=club_id))

    db.session.add(Equipo(club_id=club_id, categoria=categoria))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"La categoría {categoria} ya está cargada para este club.", "warning")
        return redirect(url_for("views.cargar_equipos", club=club_id))

    flash("Equipo cargado correctamente.", "success")
    return redirect(url_for("views.cargar_equipos", club=club_id))


def _cambiar_estado_equipo(equipo_id, activo):
    equipo = Equipo.query.get_or_404(equipo_id)
    equipo.activo = activo
    db.session.commit()
    if activo:
        flash(f"{equipo.club.nombre} · {equipo.categoria} fue dado de alta nuevamente.", "success")
    else:
        flash(f"{equipo.club.nombre} · {equipo.categoria} fue dado de baja. Su historial se conserva.", "success")
    return redirect(url_for("views.cargar_equipos"))


@views.route("/equipos/<int:equipo_id>/baja", methods=["POST"])
@admin_required
def baja_equipo(equipo_id):
    return _cambiar_estado_equipo(equipo_id, False)


@views.route("/equipos/<int:equipo_id>/alta", methods=["POST"])
@admin_required
def alta_equipo(equipo_id):
    return _cambiar_estado_equipo(equipo_id, True)


@views.route("/categorias_cargadas/<int:club_id>")
@admin_required
def categorias_cargadas(club_id):
    equipos = Equipo.query.filter_by(club_id=club_id).all()
    categorias = [e.categoria for e in equipos]
    return jsonify(categorias)


#-------------------------CARGAR JUGADORES-----------------------#
JUGADOR_CARNET_MAX = 99_999_999
JUGADOR_TEXTO_MAX = 100
IMPORT_MAX_BYTES = 2 * 1024 * 1024   # 2 MB de archivo
IMPORT_MAX_DESCOMPRIMIDO = 20 * 1024 * 1024  # tope al abrir un .xlsx (anti "zip bomb")
IMPORT_MAX_FILAS = 2000
IMPORT_TIMEOUT = 10  # segundos para bajar un Google Sheet


def _texto_limpio(valor):
    """Texto con espacios normalizados; '' si es None/NaN."""
    if valor is None:
        return ""
    try:
        if pd.isna(valor):
            return ""
    except (TypeError, ValueError):
        pass
    return " ".join(str(valor).split())


def _carnet_valido(valor):
    """int del carnet (1..JUGADOR_CARNET_MAX) o None. Acepta '123', 123 y 123.0 (Excel)."""
    if isinstance(valor, float):
        if not valor.is_integer():
            return None
        valor = int(valor)
    texto = str(valor).strip() if valor is not None else ""
    if not (texto.isascii() and texto.isdigit()):
        return None
    numero = int(texto)
    return numero if 1 <= numero <= JUGADOR_CARNET_MAX else None


def _fecha_nacimiento_valida(fecha):
    return fecha is not None and datetime(1900, 1, 1).date() <= fecha <= datetime.now().date()


def _error_datos_jugador(carnet_raw, nombre, apellido):
    """Mensaje de error si carnet/nombre/apellido no son válidos, o None."""
    if _carnet_valido(carnet_raw) is None:
        return f"El carnet debe ser un número entero entre 1 y {JUGADOR_CARNET_MAX}."
    for etiqueta, valor in (("El nombre", nombre), ("El apellido", apellido)):
        if not valor:
            return f"{etiqueta} es obligatorio."
        if len(valor) > JUGADOR_TEXTO_MAX:
            return f"{etiqueta} admite hasta {JUGADOR_TEXTO_MAX} caracteres."
    return None


@views.route('/cargar_jugadores', methods=['GET', 'POST'])
@admin_required
def cargar_jugadores():

    clubes = Club.query.filter(Club.activo.is_(True)).order_by(Club.nombre).all()

    def _volver(mensaje, datos=None):
        flash(mensaje, "danger")
        return render_template(
            "plantillasAdmin/cargar_jugadores.html",
            clubes=clubes,
            form_data=datos if datos is not None else request.form,
        )

    if request.method == 'POST':
        numero_carnet_raw = (request.form.get('numeroCarnet') or '').strip()
        nombre = _texto_limpio(request.form.get('nombre'))
        apellido = _texto_limpio(request.form.get('apellido'))
        fecha_nacimiento = (request.form.get('fechaNacimiento') or '').strip()
        club_id_raw = (request.form.get('club_id') or '').strip()

        if not numero_carnet_raw or not nombre or not apellido or not club_id_raw:
            return _volver("Todos los campos obligatorios deben estar completos.")

        error = _error_datos_jugador(numero_carnet_raw, nombre, apellido)
        if error:
            return _volver(error)
        numero_carnet = int(numero_carnet_raw)

        # El club debe existir y estar activo (no se confía en el id que llega del formulario).
        club = (Club.query.get(int(club_id_raw))
                if club_id_raw.isascii() and club_id_raw.isdigit() and len(club_id_raw) < 10 else None)
        if not club or not club.activo:
            return _volver("Elegí un club válido.")

        # 🔴 VALIDACIÓN CARNET DUPLICADO
        if Jugador.query.filter_by(numero_carnet=numero_carnet).first():
            datos = request.form.to_dict()
            datos["numeroCarnet"] = ""  # limpiamos SOLO el carnet
            return _volver("Ya existe un jugador con ese número de carnet.", datos)

        # 🔴 VALIDACIÓN DUPLICADO POR NOMBRE EN MISMO CLUB
        if Jugador.query.filter_by(nombre=nombre, apellido=apellido, club_id=club.id).first():
            return _volver("Ese jugador ya está registrado en este club.")

        fecha_nac = None
        if fecha_nacimiento:
            try:
                fecha_nac = datetime.strptime(fecha_nacimiento, '%Y-%m-%d').date()
            except ValueError:
                return _volver("La fecha de nacimiento no es válida.")
            if not _fecha_nacimiento_valida(fecha_nac):
                return _volver("La fecha de nacimiento está fuera de rango.")

        # Foto opcional: sin foto, el plantel muestra un avatar por defecto.
        foto = request.files.get("foto")
        foto_url = None
        error_foto = _validar_escudo(foto, "foto")
        if not error_foto and foto and foto.filename:
            foto_url = _subir_escudo(foto, carpeta="fotosjugadores")
            if foto_url is False:
                error_foto = "No se pudo subir la foto. Intentá de nuevo."
        if error_foto:
            return _volver(error_foto)

        try:
            db.session.add(Jugador(
                numero_carnet=numero_carnet,
                nombre=nombre,
                apellido=apellido,
                fecha_nacimiento=fecha_nac,
                club_id=club.id,
                foto_url=foto_url,
            ))
            db.session.commit()
        except IntegrityError:  # carrera con otra carga simultánea
            db.session.rollback()
            return _volver("Ya existe un jugador con ese carnet o con ese nombre en el club.")

        flash("Jugador cargado correctamente.", "success")
        return redirect(url_for('views.cargar_jugadores'))

    return render_template(
        "plantillasAdmin/cargar_jugadores.html",
        clubes=clubes,
        form_data={}
    )


# ============================================================
#   IMPORTAR JUGADORES DESDE EXCEL / GOOGLE SHEETS
# ============================================================
class ImportacionInvalida(Exception):
    """Archivo o fuente rechazados; el mensaje es apto para mostrar al administrador."""


def _leer_sheet(url):
    """Baja un Google Sheet como CSV (con timeout y tope de tamaño) y devuelve sus bytes."""
    match_id = re.search(r'/spreadsheets/d/([a-zA-Z0-9-_]+)', url)
    match_gid = re.search(r'gid=(\d+)', url)
    if not match_id:
        raise ImportacionInvalida("URL de Google Sheets inválida.")
    csv_url = (f"https://docs.google.com/spreadsheets/d/{match_id.group(1)}"
               f"/export?format=csv&gid={match_gid.group(1) if match_gid else '0'}")
    try:
        resp = requests.get(csv_url, timeout=IMPORT_TIMEOUT, stream=True)
        resp.raise_for_status()
        contenido = b""
        for trozo in resp.iter_content(64 * 1024):
            contenido += trozo
            if len(contenido) > IMPORT_MAX_BYTES:
                raise ImportacionInvalida("La hoja supera el máximo de 2 MB.")
    except requests.RequestException:
        raise ImportacionInvalida(
            "No se pudo leer la hoja de Google Sheets. Verificá que sea pública (cualquiera con el enlace)."
        )
    return contenido


def _dataframe_desde_archivo(archivo):
    """Valida (extensión, tamaño, firma) y lee un .csv/.xlsx subido. Devuelve un DataFrame."""
    nombre_archivo = secure_filename(archivo.filename or "").lower()
    contenido = archivo.read(IMPORT_MAX_BYTES + 1)
    if len(contenido) > IMPORT_MAX_BYTES:
        raise ImportacionInvalida("El archivo supera el máximo de 2 MB.")
    if not contenido:
        raise ImportacionInvalida("El archivo está vacío.")

    if nombre_archivo.endswith('.xlsx'):
        if not contenido.startswith(b"PK\x03\x04"):
            raise ImportacionInvalida("El archivo no es un Excel .xlsx válido.")
        try:
            with zipfile.ZipFile(io.BytesIO(contenido)) as z:
                if sum(i.file_size for i in z.infolist()) > IMPORT_MAX_DESCOMPRIMIDO:
                    raise ImportacionInvalida("El Excel es demasiado grande al descomprimirlo.")
        except zipfile.BadZipFile:
            raise ImportacionInvalida("El archivo no es un Excel .xlsx válido.")
        lector = lambda: pd.read_excel(io.BytesIO(contenido), nrows=IMPORT_MAX_FILAS + 1)
    elif nombre_archivo.endswith('.csv'):
        return _leer_csv(contenido)
    else:
        raise ImportacionInvalida("Formato no soportado. Use .xlsx o .csv")

    try:
        return lector()
    except ImportacionInvalida:
        raise
    except Exception:
        current_app.logger.exception("No se pudo leer el Excel de jugadores")
        raise ImportacionInvalida("No se pudo leer el Excel. Verificá que no esté dañado.")


def _leer_csv(contenido):
    if b"\x00" in contenido[:4096]:
        raise ImportacionInvalida("El archivo no es un CSV de texto válido.")
    try:
        return pd.read_csv(io.BytesIO(contenido), nrows=IMPORT_MAX_FILAS + 1)
    except Exception:
        current_app.logger.exception("No se pudo leer el CSV de jugadores")
        raise ImportacionInvalida("No se pudo leer el CSV. Verificá el formato y la codificación (UTF-8).")


def _parsear_fecha_import(valor):
    """date o None si no se puede interpretar."""
    if valor is None or pd.isna(valor) or valor == "":
        return None
    if isinstance(valor, str):
        for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
            try:
                return datetime.strptime(valor.strip(), fmt).date()
            except ValueError:
                pass
        return None
    try:
        return pd.Timestamp(valor).date()
    except Exception:
        return None


@views.route('/importar_jugadores_excel', methods=['GET', 'POST'])
@admin_required
def importar_jugadores_excel():

    if request.method == 'POST':
        resultados = {'creados': 0, 'omitidos': 0, 'errores': []}

        try:
            fuente = request.form.get('fuente')  # 'archivo' o 'sheets'

            if fuente == 'sheets':
                contenido = _leer_sheet((request.form.get('sheets_url') or '').strip())
                df = _leer_csv(contenido)
            else:
                archivo = request.files.get('archivo')
                if not archivo or archivo.filename == '':
                    raise ImportacionInvalida("Debe seleccionar un archivo.")
                df = _dataframe_desde_archivo(archivo)

            if len(df) > IMPORT_MAX_FILAS:
                raise ImportacionInvalida(f"El archivo supera el máximo de {IMPORT_MAX_FILAS} filas.")

            # Normalizar nombres de columnas
            df.columns = [str(c).strip().lower() for c in df.columns]

            columnas_requeridas = {'numero_carnet', 'nombre', 'apellido', 'club'}
            faltantes = columnas_requeridas - set(df.columns)
            if faltantes:
                raise ImportacionInvalida(f"El archivo no tiene las columnas: {', '.join(sorted(faltantes))}")

            for idx, row in df.iterrows():
                fila = idx + 2
                # Savepoint por fila: un error en una fila no afecta las demás
                sp = db.session.begin_nested()
                try:
                    nombre = _texto_limpio(row.get('nombre'))
                    apellido = _texto_limpio(row.get('apellido'))
                    club_nombre = _texto_limpio(row.get('club'))
                    categoria = _texto_limpio(row.get('categoria')).lower() or None

                    # Validar campos obligatorios
                    if pd.isna(row.get('numero_carnet')) or not nombre or not apellido or not club_nombre:
                        resultados['errores'].append(f"Fila {fila}: datos incompletos, se omite.")
                        sp.rollback()
                        continue

                    error = _error_datos_jugador(row.get('numero_carnet'), nombre, apellido)
                    if error:
                        resultados['errores'].append(f"Fila {fila}: {error}")
                        sp.rollback()
                        continue
                    numero_carnet = _carnet_valido(row.get('numero_carnet'))

                    # Buscar club por nombre (insensible a mayúsculas)
                    club = Club.query.filter(
                        func.lower(Club.nombre) == club_nombre.lower(),
                        Club.activo.is_(True)
                    ).first()
                    if not club:
                        resultados['errores'].append(
                            f"Fila {fila}: Club '{club_nombre[:60]}' no encontrado en la base de datos."
                        )
                        sp.rollback()
                        continue

                    jugador = Jugador.query.filter_by(numero_carnet=numero_carnet).first()

                    if jugador:
                        # El jugador ya existe: solo contabilizar como omitido
                        resultados['omitidos'] += 1
                    else:
                        fecha_raw = row.get('fecha_nacimiento')
                        fecha_nac = _parsear_fecha_import(fecha_raw)
                        if fecha_nac is not None and not _fecha_nacimiento_valida(fecha_nac):
                            fecha_nac = None
                            resultados['errores'].append(
                                f"Fila {fila}: fecha de nacimiento fuera de rango, se carga sin fecha."
                            )
                        elif fecha_nac is None and _texto_limpio(fecha_raw):
                            resultados['errores'].append(
                                f"Fila {fila}: fecha de nacimiento no reconocida, se carga sin fecha."
                            )

                        db.session.add(Jugador(
                            numero_carnet=numero_carnet,
                            nombre=nombre,
                            apellido=apellido,
                            fecha_nacimiento=fecha_nac,
                            club_id=club.id
                        ))
                        db.session.flush()  # detecta duplicados (nombre+club) dentro del savepoint
                        resultados['creados'] += 1

                    # Asignar al equipo siempre (tanto jugadores nuevos como ya existentes)
                    if categoria:
                        equipo = Equipo.query.filter(
                            Equipo.club_id == club.id,
                            func.lower(Equipo.categoria) == categoria
                        ).first()

                        if equipo:
                            ya_asignado = JugadorEquipo.query.filter_by(
                                numero_carnet=numero_carnet,
                                equipo_id=equipo.id
                            ).first()
                            if not ya_asignado:
                                db.session.add(JugadorEquipo(
                                    numero_carnet=numero_carnet,
                                    equipo_id=equipo.id
                                ))
                        else:
                            resultados['errores'].append(
                                f"Fila {fila}: Jugador {apellido}, {nombre}: "
                                f"el equipo '{categoria[:30]}' de '{club_nombre[:60]}' no existe en la BD."
                            )

                    sp.commit()

                except IntegrityError:
                    sp.rollback()
                    resultados['errores'].append(
                        f"Fila {fila}: ya existe un jugador con ese nombre en el club, se omite."
                    )
                except Exception:
                    sp.rollback()
                    current_app.logger.exception("Error importando la fila %s", fila)
                    resultados['errores'].append(f"Fila {fila}: no se pudo procesar, se omite.")

            db.session.commit()

            msg = (
                f"Importación completada: {resultados['creados']} jugadores creados, "
                f"{resultados['omitidos']} omitidos (ya existían)."
            )
            if resultados['errores']:
                msg += f" {len(resultados['errores'])} advertencias."
            flash(msg, "success" if not resultados['errores'] else "warning")

        except ImportacionInvalida as e:
            db.session.rollback()
            flash(str(e), "danger")
            return redirect(url_for('views.importar_jugadores_excel'))
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Error inesperado en importar_jugadores_excel")
            flash("Ocurrió un error al procesar el archivo. Revisá el formato e intentá de nuevo.", "danger")
            resultados = {'creados': 0, 'omitidos': 0, 'errores': []}

        return render_template(
            'plantillasAdmin/importar_jugadores_excel.html',
            resultados=resultados
        )

    return render_template('plantillasAdmin/importar_jugadores_excel.html', resultados=None)


@views.route('/obtener_datos_club/<int:club_id>')
@admin_required
def obtener_datos_club(club_id):

    jugadores = Jugador.query.filter_by(club_id=club_id).order_by(Jugador.apellido).all()
    equipos = Equipo.query.filter_by(club_id=club_id, activo=True).order_by(Equipo.categoria).all()

    return jsonify({
        "jugadores": [
            {
                "numero_carnet": j.numero_carnet,
                "nombre": j.nombre,
                "apellido": j.apellido
            }
            for j in jugadores
        ],
        "equipos": [
            {
                "id": e.id,
                "categoria": e.categoria
            }
            for e in equipos
        ]
    })

# ============================================================
#   ASIGNAR JUGADOR A CATEGORÍA
# ============================================================
@views.route('/asignar_jugador_categoria', methods=['GET', 'POST'])
@admin_required
def asignar_jugador_categoria():
    clubes = Club.query.filter(Club.activo.is_(True)).order_by(Club.nombre).all()

    if request.method == 'POST':

        es_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

        def _responder(mensaje, categoria="danger", codigo=400):
            if es_ajax:
                return jsonify({"ok": False, "msg": mensaje}), codigo
            flash(mensaje, categoria)
            return redirect(url_for('views.asignar_jugador_categoria'))

        carnet_raw = (request.form.get('numero_carnet') or '').strip()
        equipo_raw = (request.form.get('equipo_id') or '').strip()

        if not carnet_raw or not equipo_raw:
            return _responder("Debe seleccionar un jugador y una categoría.")

        numero_carnet = _carnet_valido(carnet_raw)
        equipo_ok = equipo_raw.isascii() and equipo_raw.isdigit() and len(equipo_raw) < 10
        if numero_carnet is None or not equipo_ok:
            return _responder("Jugador o categoría inválidos.")

        jugador = Jugador.query.get(numero_carnet)
        equipo = Equipo.query.get(int(equipo_raw))
        if not jugador:
            return _responder("El jugador no existe.", codigo=404)
        if not equipo or not equipo.activo:
            return _responder("La categoría no existe o está dada de baja.", codigo=404)

        if JugadorEquipo.query.filter_by(numero_carnet=numero_carnet, equipo_id=equipo.id).first():
            return _responder("Este jugador ya está asignado a esa categoría.", "warning")

        try:
            db.session.add(JugadorEquipo(numero_carnet=numero_carnet, equipo_id=equipo.id))
            db.session.commit()
        except IntegrityError:  # asignación simultánea
            db.session.rollback()
            return _responder("Este jugador ya está asignado a esa categoría.", "warning")

        if es_ajax:
            return jsonify({"ok": True, "nombre": f"{jugador.apellido}, {jugador.nombre}"})

        flash("Jugador asignado correctamente.", "success")
        return redirect(url_for('views.asignar_jugador_categoria'))

    return render_template("plantillasAdmin/cargar_jugador_equipo.html", clubes=clubes)


#-------------------------JUGADORES POR EQUIPO-----------------------#
@views.route("/api/jugadores_por_equipo/<int:equipo_id>")
@admin_required
def jugadores_por_equipo(equipo_id):
    try:
        jug_eq = (
            JugadorEquipo.query
            .filter_by(equipo_id=equipo_id)
            .join(Jugador)
            .order_by(Jugador.apellido.asc(), Jugador.nombre.asc())
            .all()
        )

        jugadores = [
            {
                "id": je.jugador.numero_carnet,
                "nombre": f"{je.jugador.apellido}, {je.jugador.nombre}",
                "club": je.jugador.club.nombre if je.jugador.club else None
            }
            for je in jug_eq
        ]

        return jsonify(jugadores)

    except Exception:
        current_app.logger.exception("Error en jugadores_por_equipo")
        return jsonify({"error": "No se pudieron cargar los jugadores."}), 500

@views.route('/info_jugador/<int:carnet>')
@admin_required
def info_jugador(carnet):

    j = Jugador.query.get(carnet)

    if not j:
        return jsonify({"error": "Jugador no encontrado"}), 404

    return jsonify({
        "numero_carnet": j.numero_carnet,
        "nombre": j.nombre,
        "apellido": j.apellido,
        "fecha_nacimiento": j.fecha_nacimiento.strftime("%d/%m/%Y") if j.fecha_nacimiento else "-",
        "club": j.club.nombre
    })


#-------------------------CARGAR FIXTURE MAYORES-----------------------#
# ============================
# PANEL DE CARGA DE PARTIDOS
# ============================
@views.route('/cargar_fixture_mayores', methods=['GET'])
@admin_required
def cargar_fixture_mayores_view():
    temporada_activa = Temporada.query.filter_by(activa=True).first()
    if not temporada_activa:
        flash("No hay temporada activa. Primero cree una temporada.", "danger")
        return redirect(url_for("views.administrar_temporadas_view"))

    clubes = Club.query.filter(Club.activo.is_(True)).order_by(Club.nombre).all()

    # Traer equipos de mayores normalizando la categoría (trim + lower)
    equipos = (
        Equipo.query.join(Club, Equipo.club_id == Club.id)
        .filter(
            func.lower(func.trim(Equipo.categoria)).in_(["primera", "reserva"]),
            Club.activo.is_(True),
            Equipo.activo.is_(True),
        )
        .all()
    )

    equipos_por_club = {}
    for e in equipos:
        categoria_key = e.categoria.strip().lower() if e.categoria else ""
        equipos_por_club.setdefault(e.club_id, {})[categoria_key] = e.id

    # =========================
    # JORNADAS MAYORES
    # =========================
    total_equipos = (
        Equipo.query.join(Club, Equipo.club_id == Club.id)
        .filter(func.lower(func.trim(Equipo.categoria)) == "primera", Club.activo.is_(True), Equipo.activo.is_(True))
        .count()
    )
    jornadas_disponibles = []

    if total_equipos >= 2:
        if total_equipos % 2 == 0:
            total_jornadas = total_equipos - 1
        else:
            total_jornadas = total_equipos

        partidos_por_jornada = total_equipos // 2

        # Tomar torneo activo de la temporada activa
        torneo_activo = Torneo.query.filter_by(
            activo=True,
            temporada_id=temporada_activa.id
        ).first()
        if not torneo_activo:
            flash("No hay torneo activo en la temporada activa.", "danger")
            return redirect(url_for("views.administrar_temporadas_view"))

        # Contar partidos cargados solo en el torneo activo
        for j in range(1, total_jornadas + 1):
            partidos_cargados = Partido.query.filter(
                Partido.torneo_id == torneo_activo.id,
                func.lower(func.trim(Partido.categoria)) == "primera",
                Partido.jornada == j
            ).count()

            if partidos_cargados < partidos_por_jornada:
                jornadas_disponibles.append(j)

    return render_template(
        "plantillasAdmin/cargar_fixture_mayores.html",
        clubes=clubes,
        equipos_por_club=equipos_por_club,
        jornadas=jornadas_disponibles,
        temporada_activa=temporada_activa
    )


# =========================
# GUARDAR PARTIDO MAYORES
# =========================
JORNADA_MAX = 99


def _entero_positivo(valor, maximo=2_000_000_000):
    """int estricto (solo dígitos ASCII, 1..maximo) o ValueError."""
    texto = str(valor).strip() if valor is not None else ""
    if not (texto.isascii() and texto.isdigit()) or not 1 <= int(texto) <= maximo:
        raise ValueError("entero inválido")
    return int(texto)


def _datos_partido_fixture(data, local_key, visitante_key, alt_local=None, alt_visitante=None):
    """Valida y normaliza los campos del formulario de fixture.

    Devuelve (jornada, local_id, visitante_id, fecha, hora, error); `error` es un mensaje
    para el usuario o None. Comprueba que ambos clubes existan y estén activos.
    """
    try:
        jornada = _entero_positivo(data.get("jornada"), JORNADA_MAX)
        local_id = _entero_positivo(data.get(local_key) or (alt_local and data.get(alt_local)))
        visitante_id = _entero_positivo(data.get(visitante_key) or (alt_visitante and data.get(alt_visitante)))
    except ValueError:
        return None, None, None, None, None, "Jornada o clubes inválidos."

    if local_id == visitante_id:
        return None, None, None, None, None, "El club local y visitante no pueden ser el mismo."

    try:
        fecha = datetime.strptime(data.get("fecha"), "%Y-%m-%d").date() if data.get("fecha") else None
        hora = datetime.strptime(data.get("hora"), "%H:%M").time() if data.get("hora") else None
    except (ValueError, TypeError):
        return None, None, None, None, None, "Fecha u hora inválidas."

    clubes = {c.id for c in Club.query.filter(Club.id.in_([local_id, visitante_id]), Club.activo.is_(True))}
    if clubes != {local_id, visitante_id}:
        return None, None, None, None, None, "Alguno de los clubes no existe o está dado de baja."

    return jornada, local_id, visitante_id, fecha, hora, None


@views.route('/guardar_partido_mayores', methods=['POST'])
@admin_required
def guardar_partido_mayores():
    data = request.form
    if not data:
        return jsonify({"error": "No se enviaron datos"}), 400

    jornada, local_id, visitante_id, fecha, hora, error = _datos_partido_fixture(
        data, "club_local", "club_visitante")
    if error:
        return jsonify({"error": error}), 400

    try:

        # =========================
        # TORNEO ACTIVO
        # =========================
        torneo_activo = Torneo.query.join(Temporada)\
            .filter(Temporada.activa == True, Torneo.activo == True)\
            .first()
        print(torneo_activo)
        if not torneo_activo:
            return jsonify({"error": "No hay torneo activo en la temporada activa."}), 400


        if torneo_activo.nombre == "Clausura":
            torneo_invertido = Torneo.query.join(Temporada)\
                .filter(Temporada.activa == True, Torneo.nombre == "Apertura")\
                .first()
            print("Torneo invertido para carga:", torneo_invertido)
        else:
            torneo_invertido = Torneo.query.join(Temporada)\
                .filter(Temporada.activa == True, Torneo.nombre == "Clausura")\
                .first()
            print("Torneo invertido para carga:", torneo_invertido)
        categorias = ["primera", "reserva"]
        generados = []

        for cat in categorias:
            # Traer equipos de cada club para la categoría
            eq_local = Equipo.query.filter(
                Equipo.club_id == local_id,
                Equipo.activo.is_(True),
                func.lower(func.trim(Equipo.categoria)) == cat
            ).first()
            eq_visit = Equipo.query.filter(
                Equipo.club_id == visitante_id,
                Equipo.activo.is_(True),
                func.lower(func.trim(Equipo.categoria)) == cat
            ).first()

            if not eq_local or not eq_visit:
                return jsonify({"error": f"Faltan equipos de {cat} para uno de los clubes."}), 400

            # Evitar duplicados
            ya_enfrentados = Partido.query.filter(
                Partido.torneo_id.in_([torneo_activo.id, torneo_invertido.id if torneo_invertido else -1]),
                func.lower(func.trim(Partido.categoria)) == cat,
                ((Partido.equipo_local_id == eq_local.id) & (Partido.equipo_visitante_id == eq_visit.id)) |
                ((Partido.equipo_local_id == eq_visit.id) & (Partido.equipo_visitante_id == eq_local.id))
            ).first()
            if ya_enfrentados:
                continue

            # =========================
            # CREAR PARTIDO TORNEO ACTIVO
            # =========================
            p_activo = Partido(
                jornada=jornada,
                fecha_partido=fecha,
                hora_partido=hora,
                categoria=cat,
                equipo_local_id=eq_local.id,
                equipo_visitante_id=eq_visit.id,
                torneo_id=torneo_activo.id,
                jugado=False
            )
            db.session.add(p_activo)
            generados.append({
                "categoria": cat,
                "local": eq_local.club.nombre,
                "visitante": eq_visit.club.nombre,
                "torneo": torneo_activo.nombre
            })

            # =========================
            # CREAR PARTIDO INVERTIDO
            # =========================
            if torneo_invertido:
                p_cl = Partido(
                    jornada=jornada,
                    fecha_partido=fecha,
                    hora_partido=hora,
                    categoria=cat,
                    equipo_local_id=eq_visit.id,
                    equipo_visitante_id=eq_local.id,
                    torneo_id=torneo_invertido.id,
                    jugado=False
                )
                db.session.add(p_cl)
                generados.append({
                    "categoria": cat,
                    "local": eq_visit.club.nombre,
                    "visitante": eq_local.club.nombre,
                    "torneo": torneo_invertido.nombre
                })

        if not generados:
            return jsonify({"error": "No se generaron partidos nuevos."}), 400

        db.session.commit()
        return jsonify({"success": True, "msg": f"Se generaron {len(generados)} partidos.", "partidos": generados})

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error en guardar_partido_mayores")
        return jsonify({"error": "Error interno del servidor"}), 500


# =========================
# FIXTURE OCUPADOS MAYORES
# =========================
@views.route('/fixture/ocupados/<int:jornada>', methods=['GET'])
@admin_required
def fixture_ocupados(jornada):

    # 🔹 Obtener torneo activo de la temporada activa
    torneo_activo = Torneo.query.join(Temporada)\
        .filter(Temporada.activa == True, Torneo.activo == True)\
        .first()

    if not torneo_activo:
        return jsonify({"ocupados": [], "partidos": [], "msg": "No hay torneo activo"}), 400

    partidos = (
        Partido.query
        .join(Partido.torneo)              # Partido → Torneo
        .join(Torneo.temporada)            # Torneo → Temporada
        .outerjoin(Partido.fase)           # Partido → Fase (puede ser null)
        .filter(
            Partido.jornada == jornada,
            Partido.torneo_id == torneo_activo.id,    # 🔥 filtro por torneo activo
            func.lower(func.trim(Partido.categoria)).in_(["primera", "reserva"])
        )
        .all()
    )

    ocupados_club_ids = set()
    cruces = {}

    for p in partidos:

        # Ya podrías optimizar esto con joinedload si querés,
        # pero mantengo tu lógica original.
        eq_local = Equipo.query.get(p.equipo_local_id)
        eq_visita = Equipo.query.get(p.equipo_visitante_id)

        if not eq_local or not eq_visita or not eq_local.club or not eq_visita.club:
            continue

        # IDs ordenados para evitar duplicados
        local_id, visita_id = sorted([eq_local.club.id, eq_visita.club.id])
        ocupados_club_ids.update([local_id, visita_id])
        clave = (local_id, visita_id)

        if clave not in cruces:
            cruces[clave] = {
                "local_club_id": eq_local.club.id,
                "local_club_nombre": eq_local.club.nombre,
                "visitante_club_id": eq_visita.club.id,
                "visitante_club_nombre": eq_visita.club.nombre,
                "fecha": p.fecha_partido.isoformat() if p.fecha_partido else None,
                "hora": p.hora_partido.strftime("%H:%M") if p.hora_partido else None,
                "categorias": set(),
                "jugado": p.jugado,
                "torneo": p.torneo.nombre if p.torneo else "",
                "fase": p.fase.nombre if p.fase else ""
            }

        cruces[clave]["categorias"].add(p.categoria.strip().lower())

        if p.jugado:
            cruces[clave]["jugado"] = True

    resultados = []
    for c in cruces.values():
        c["categorias"] = list(c["categorias"])
        c["local"] = c["local_club_nombre"]
        c["visitante"] = c["visitante_club_nombre"]
        resultados.append(c)

    return jsonify({
        "ocupados": list(ocupados_club_ids),
        "partidos": resultados
    })


# ====================================================
# GENERADOR AUTOMÁTICO DE FIXTURE MAYORES
# ====================================================

def _round_robin(club_ids):
    """
    Algoritmo del círculo para round-robin.
    Retorna lista de jornadas; cada jornada es lista de (local_id, visitante_id).
    """
    import random as _rnd
    equipos = list(club_ids)
    _rnd.shuffle(equipos)

    n = len(equipos)
    if n % 2 == 1:
        equipos.append(None)   # bye
        n += 1

    rounds = []
    for _ in range(n - 1):
        round_matches = []
        for i in range(n // 2):
            home = equipos[i]
            away = equipos[n - 1 - i]
            if home is not None and away is not None:
                round_matches.append((home, away))
        rounds.append(round_matches)
        # Rotar: fijo el elemento en posición 0, el resto rota
        equipos = [equipos[0]] + [equipos[-1]] + equipos[1:-1]

    return rounds


@views.route('/generar_fixture_automatico_mayores', methods=['POST'])
@admin_required
def generar_fixture_automatico_mayores():
    import random as _rnd
    from datetime import date as _date, timedelta as _td

    try:
        # ── Temporada / torneo activo ──────────────────────────────────────
        temporada_activa = Temporada.query.filter_by(activa=True).first()
        if not temporada_activa:
            return jsonify({"error": "No hay temporada activa."}), 400

        torneo_activo = Torneo.query.filter_by(
            activo=True, temporada_id=temporada_activa.id
        ).first()
        if not torneo_activo:
            return jsonify({"error": "No hay torneo activo."}), 400

        # ── Verificar que no existan partidos ya cargados ─────────────────
        existentes = Partido.query.filter(
            Partido.torneo_id == torneo_activo.id,
            func.lower(func.trim(Partido.categoria)) == 'primera'
        ).count()
        if existentes > 0:
            return jsonify({
                "error": (
                    f"Ya existen {existentes} partido(s) de Primera en este torneo. "
                    "Borrelos antes de generar el fixture automático."
                )
            }), 400

        # ── Clubes con equipo de Primera Y Reserva ────────────────────────
        ids_primera = {
            e.club_id for e in
            Equipo.query.join(Club, Equipo.club_id == Club.id)
            .filter(func.lower(func.trim(Equipo.categoria)) == 'primera', Club.activo.is_(True), Equipo.activo.is_(True)).all()
        }
        ids_reserva = {
            e.club_id for e in
            Equipo.query.join(Club, Equipo.club_id == Club.id)
            .filter(func.lower(func.trim(Equipo.categoria)) == 'reserva', Club.activo.is_(True), Equipo.activo.is_(True)).all()
        }
        club_ids_validos = list(ids_primera & ids_reserva)

        if len(club_ids_validos) < 2:
            return jsonify({
                "error": "Se necesitan al menos 2 clubes con equipos de Primera y Reserva."
            }), 400

        clubes_map = {c.id: c for c in Club.query.filter(Club.id.in_(club_ids_validos)).all()}

        # ── Identificar clásicos (misma localidad) ─────────────────────────
        clasico_pares = set()
        for id_a in club_ids_validos:
            for id_b in club_ids_validos:
                if id_a < id_b:
                    loc_a = (clubes_map[id_a].localidad or '').strip().lower()
                    loc_b = (clubes_map[id_b].localidad or '').strip().lower()
                    if loc_a and loc_b and loc_a == loc_b:
                        clasico_pares.add((id_a, id_b))

        # ── Fecha del clásico: sábado aleatorio entre 8 y 20 semanas ──────
        hoy = _date.today()
        semanas = _rnd.randint(8, 20)
        fecha_base = hoy + _td(weeks=semanas)
        dias_a_sabado = (5 - fecha_base.weekday()) % 7
        fecha_clasico = fecha_base + _td(days=dias_a_sabado)

        # ── Torneo invertido (Apertura ↔ Clausura) ─────────────────────────
        nombre_invertido = FORMATO.torneo_opuesto(torneo_activo.nombre)
        torneo_invertido = Torneo.query.filter_by(
            temporada_id=temporada_activa.id, nombre=nombre_invertido
        ).first()

        # ── Generar schedule ───────────────────────────────────────────────
        rounds = _round_robin(club_ids_validos)
        categorias = ['primera', 'reserva']

        for jornada_num, matches in enumerate(rounds, start=1):
            for local_club_id, visita_club_id in matches:
                par = (min(local_club_id, visita_club_id), max(local_club_id, visita_club_id))
                fecha = fecha_clasico if par in clasico_pares else None

                for cat in categorias:
                    eq_local = Equipo.query.filter(
                        Equipo.club_id == local_club_id,
                        Equipo.activo.is_(True),
                        func.lower(func.trim(Equipo.categoria)) == cat
                    ).first()
                    eq_visit = Equipo.query.filter(
                        Equipo.club_id == visita_club_id,
                        Equipo.activo.is_(True),
                        func.lower(func.trim(Equipo.categoria)) == cat
                    ).first()

                    if not eq_local or not eq_visit:
                        continue

                    # Partido torneo activo
                    db.session.add(Partido(
                        jornada=jornada_num,
                        fecha_partido=fecha,
                        hora_partido=None,
                        categoria=cat,
                        equipo_local_id=eq_local.id,
                        equipo_visitante_id=eq_visit.id,
                        torneo_id=torneo_activo.id,
                        jugado=False
                    ))

                    # Partido torneo invertido (local ↔ visitante)
                    if torneo_invertido:
                        db.session.add(Partido(
                            jornada=jornada_num,
                            fecha_partido=fecha,
                            hora_partido=None,
                            categoria=cat,
                            equipo_local_id=eq_visit.id,
                            equipo_visitante_id=eq_local.id,
                            torneo_id=torneo_invertido.id,
                            jugado=False
                        ))

        db.session.commit()

        return jsonify({
            "ok": True,
            "redirect": url_for("views.vista_fixture_generado_mayores"),
            "clasico_fecha": fecha_clasico.strftime("%d/%m/%Y"),
            "total_jornadas": len(rounds),
            "total_clubes": len(club_ids_validos),
            "clasicos": len(clasico_pares)
        })

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error en generar_fixture_automatico_mayores")
        return jsonify({"error": "Error interno al generar el fixture."}), 500


@views.route('/vista_fixture_generado_mayores')
@admin_required
def vista_fixture_generado_mayores():
    temporada_activa = Temporada.query.filter_by(activa=True).first()
    torneo_activo = (
        Torneo.query.filter_by(activo=True, temporada_id=temporada_activa.id).first()
        if temporada_activa else None
    )

    if not torneo_activo:
        flash("No hay torneo activo.", "danger")
        return redirect(url_for("views.cargar_fixture_mayores_view"))

    partidos = (
        Partido.query
        .filter(
            Partido.torneo_id == torneo_activo.id,
            func.lower(func.trim(Partido.categoria)) == 'primera'
        )
        .order_by(Partido.jornada)
        .all()
    )

    jornadas = {}
    fechas_clasico = {}
    for p in partidos:
        jornadas.setdefault(p.jornada, []).append(p)
        if p.fecha_partido:
            fechas_clasico[p.jornada] = p.fecha_partido

    # Detectar clásicos: partidos con misma localidad entre los clubes
    clubes_map = {c.id: c for c in Club.query.all()}

    def es_clasico(partido):
        eq_l = partido.equipo_local
        eq_v = partido.equipo_visitante
        if not eq_l or not eq_v:
            return False
        loc_l = (clubes_map.get(eq_l.club_id, Club()).localidad or '').strip().lower()
        loc_v = (clubes_map.get(eq_v.club_id, Club()).localidad or '').strip().lower()
        return bool(loc_l and loc_v and loc_l == loc_v)

    return render_template(
        'plantillasAdmin/vista_fixture_generado_mayores.html',
        jornadas=jornadas,
        torneo=torneo_activo,
        temporada=temporada_activa,
        es_clasico=es_clasico,
        fechas_clasico=fechas_clasico
    )


# ====================================================
# FECHAS Y HORARIOS DEL FIXTURE (mayores e inferiores)
# ====================================================
# Orden de las categorías dentro de un cruce: la que juega primero va arriba.
_HORARIOS_GRUPOS = {
    'mayores': {
        'titulo': 'Mayores',
        'categorias': ['reserva', 'primera'],
        'nombres': {'reserva': 'Reserva', 'primera': 'Primera'},
        'volver': 'views.cargar_fixture_mayores_view',
        'guardar': 'views.guardar_horarios_mayores',
        'endpoint': 'views.fixture_horarios_mayores',
        'horas_rapidas': ['13:00', '14:00', '15:30', '16:00', '17:30', '18:00'],
    },
    'inferiores': {
        'titulo': 'Inferiores',
        'categorias': ['septima', 'sexta', 'quinta'],
        'nombres': {'septima': 'Séptima', 'sexta': 'Sexta', 'quinta': 'Quinta'},
        'volver': 'views.cargar_fixture_inferiores',
        'guardar': 'views.guardar_horarios_inferiores',
        'endpoint': 'views.fixture_horarios_inferiores',
        'horas_rapidas': ['09:00', '10:30', '12:00', '13:00'],
    },
}


def _torneo_activo_actual():
    temporada = Temporada.query.filter_by(activa=True).first()
    torneo = (
        Torneo.query.filter_by(activo=True, temporada_id=temporada.id).first()
        if temporada else None
    )
    return temporada, torneo


def _partidos_del_grupo(torneo, categorias):
    return (
        Partido.query
        .filter(
            Partido.torneo_id == torneo.id,
            func.lower(func.trim(Partido.categoria)).in_(categorias),
        )
        .order_by(Partido.jornada, Partido.id)
        .all()
    )


def _vista_horarios(grupo):
    cfg = _HORARIOS_GRUPOS[grupo]
    temporada, torneo = _torneo_activo_actual()
    if not torneo:
        flash("No hay torneo activo.", "danger")
        return redirect(url_for(cfg['volver']))

    categorias = cfg['categorias']
    partidos = _partidos_del_grupo(torneo, categorias)
    clubes = {c.id: c for c in Club.query.all()}

    # {jornada: {(club_local, club_visitante): {categoria: Partido}}}
    por_jornada = {}
    for p in partidos:
        if not p.equipo_local or not p.equipo_visitante:
            continue
        cat = (p.categoria or '').strip().lower()
        clave = (p.equipo_local.club_id, p.equipo_visitante.club_id)
        por_jornada.setdefault(p.jornada, {}).setdefault(clave, {})[cat] = p

    def estado_cruce(cats):
        pendientes = [p for p in cats.values() if not p.jugado]
        if not pendientes:
            return 'jugado'
        if all(p.fecha_partido and p.hora_partido for p in pendientes):
            return 'completo'
        return 'faltan'

    def estado_jornada(j):
        estados = [estado_cruce(c) for c in por_jornada[j].values()]
        if 'faltan' in estados:
            return 'pendiente'
        return 'jugada' if all(e == 'jugado' for e in estados) else 'completa'

    todas = sorted(por_jornada)
    cinta = [{'n': j, 'estado': estado_jornada(j)} for j in todas]
    pendientes = [c['n'] for c in cinta if c['estado'] == 'pendiente']

    pedida = request.args.get('jornada', '')
    pedida = int(pedida) if pedida.isascii() and pedida.isdigit() else None
    if pedida in por_jornada:
        actual = pedida
    elif pendientes:
        actual = pendientes[0]
    else:
        actual = todas[-1] if todas else None

    cruces = []
    resumen = {'total': 0, 'listos': 0}
    anterior = siguiente = None
    if actual is not None:
        i = todas.index(actual)
        anterior = todas[i - 1] if i > 0 else None
        siguiente = todas[i + 1] if i + 1 < len(todas) else None

        ordenados = sorted(por_jornada[actual].items(), key=lambda kv: min(p.id for p in kv[1].values()))
        for (loc, vis), cats in ordenados:
            lc, vc = clubes.get(loc), clubes.get(vis)
            loc_l = (lc.localidad or '').strip().lower() if lc else ''
            loc_v = (vc.localidad or '').strip().lower() if vc else ''
            filas = [
                {'cat': c, 'nombre': cfg['nombres'][c], 'p': cats[c]}
                for c in categorias if c in cats
            ]
            fechas = [f['p'].fecha_partido for f in filas if not f['p'].jugado and f['p'].fecha_partido]
            fecha_cruce = max(set(fechas), key=fechas.count) if fechas else None
            # "Mismo día" mientras ningún partido pendiente tenga una fecha distinta a la del cruce.
            mismo_dia = all(
                f['p'].jugado or f['p'].fecha_partido in (None, fecha_cruce) for f in filas
            )
            estado = estado_cruce(cats)
            resumen['total'] += 1
            resumen['listos'] += estado in ('completo', 'jugado')
            cruces.append({
                'local': lc.nombre if lc else '?',
                'visitante': vc.nombre if vc else '?',
                'clasico': bool(loc_l and loc_v and loc_l == loc_v),
                'fecha': fecha_cruce,
                'mismo_dia': mismo_dia,
                'estado': estado,
                'filas': filas,
            })

    return render_template(
        'plantillasAdmin/fixture_horarios.html',
        grupo=grupo, cfg=cfg, torneo=torneo, temporada=temporada,
        cruces=cruces, cinta=cinta, actual=actual, resumen=resumen,
        anterior=anterior, siguiente=siguiente,
        url_guardar=url_for(cfg['guardar']),
    )


def _guardar_horarios(grupo):
    cfg = _HORARIOS_GRUPOS[grupo]
    data = request.get_json(silent=True) or {}
    _, torneo = _torneo_activo_actual()
    if not torneo:
        return jsonify({"error": "No hay torneo activo."}), 400

    try:
        jornada = _entero_positivo(data.get("jornada"), JORNADA_MAX)
        items = data.get("partidos")
        if not isinstance(items, list) or not items or len(items) > 200:
            raise ValueError("lista inválida")
        cambios = {}
        for it in items:
            pid = _entero_positivo(it.get("id"), 2**31 - 1)
            fecha = datetime.strptime(it["fecha"], "%Y-%m-%d").date() if it.get("fecha") else None
            hora = datetime.strptime(it["hora"], "%H:%M").time() if it.get("hora") else None
            cambios[pid] = (fecha, hora)
    except (ValueError, TypeError, KeyError, AttributeError):
        return jsonify({"error": "Datos inválidos: revisá fechas y horas."}), 400

    partidos = Partido.query.filter(Partido.id.in_(list(cambios))).all()
    if len(partidos) != len(cambios):
        return jsonify({"error": "Algún partido ya no existe. Recargá la página."}), 400

    for p in partidos:
        cat = (p.categoria or '').strip().lower()
        if p.torneo_id != torneo.id or p.jornada != jornada or cat not in cfg['categorias']:
            return jsonify({"error": "Algún partido no pertenece a esta jornada."}), 400
        if p.jugado:
            return jsonify({"error": "Un partido ya jugado no se puede modificar."}), 400

    try:
        for p in partidos:
            p.fecha_partido, p.hora_partido = cambios[p.id]
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error en guardar_horarios_%s", grupo)
        return jsonify({"error": "Error interno al guardar."}), 500
    return jsonify({"ok": True, "guardados": len(partidos)})


@views.route('/fixture_horarios_mayores')
@admin_required
def fixture_horarios_mayores():
    return _vista_horarios('mayores')


@views.route('/fixture_horarios_inferiores')
@admin_required
def fixture_horarios_inferiores():
    return _vista_horarios('inferiores')


@views.route('/guardar_horarios_mayores', methods=['POST'])
@admin_required
def guardar_horarios_mayores():
    return _guardar_horarios('mayores')


@views.route('/guardar_horarios_inferiores', methods=['POST'])
@admin_required
def guardar_horarios_inferiores():
    return _guardar_horarios('inferiores')


# ====================================================
# CARGAR FIXTURE INFERIORES
# ====================================================
@views.route('/cargar_fixture_inferiores', methods=['GET'])
@admin_required
def cargar_fixture_inferiores():
    clubes = Club.query.filter(Club.activo.is_(True)).order_by(Club.nombre).all()
    total_jornadas = len(clubes) - 1

    return render_template(
        'plantillasAdmin/cargar_fixture_inferiores.html',
        clubes=clubes,
        total_jornadas=total_jornadas
    )


# =========================
# FIXTURE OCUPADOS INFERIORES
# =========================
CATEGORIAS_INFERIORES = ["quinta", "sexta", "septima"]
@views.route("/fixture_ocupados_inferiores/<int:jornada>")
@admin_required
def fixture_ocupados_inferiores(jornada):
    """
    Retorna clubes ocupados y partidos cargados de la jornada
    SOLO para la temporada activa.
    """
    try:
        temporada_activa = Temporada.query.filter_by(activa=True).first()
        if not temporada_activa:
            return jsonify({"ok": False, "ocupados": [], "partidos": [], "msg": "No hay temporada activa"}), 400

        categorias_validas = {c.lower() for c in CATEGORIAS_INFERIORES}

        # 🔥 Traer torneo activo
        torneo_activo = Torneo.query.filter_by(activo=True).first()
        if not torneo_activo:
            return jsonify({"ok": False, "ocupados": [], "partidos": [], "msg": "No hay torneo activo"}), 400

        partidos = (
            Partido.query
            .filter(
                Partido.torneo_id == torneo_activo.id,  # <- filtro por torneo activo
                Partido.jornada == jornada,
                func.lower(Partido.categoria).in_(categorias_validas)
            )
            .all()
        )

        cruces = {}
        ocupados_club_ids = set()

        for p in partidos:
            eq_local = p.equipo_local
            eq_visit = p.equipo_visitante
            if not eq_local or not eq_visit or not eq_local.club or not eq_visit.club:
                continue

            local_id = eq_local.club.id
            visitante_id = eq_visit.club.id
            ocupados_club_ids.update([local_id, visitante_id])

            clave = tuple(sorted([local_id, visitante_id]))

            if clave not in cruces:
                cruces[clave] = {
                    "local_club_id": local_id,
                    "local_club_nombre": eq_local.club.nombre,
                    "visitante_club_id": visitante_id,
                    "visitante_club_nombre": eq_visit.club.nombre,
                    "fecha": p.fecha_partido.isoformat() if p.fecha_partido else None,
                    "hora": p.hora_partido.strftime("%H:%M") if p.hora_partido else None,
                    "categorias": [],
                    "jugado": p.jugado
                }

            cat = p.categoria.lower()
            if cat not in cruces[clave]["categorias"]:
                cruces[clave]["categorias"].append(cat)

            if p.jugado:
                cruces[clave]["jugado"] = True

        return jsonify({
            "ok": True,
            "ocupados": list(ocupados_club_ids),
            "partidos": list(cruces.values())
        })

    except Exception as e:
        print("❌ ERROR fixture_ocupados_inferiores:", e)
        return jsonify({"ok": False, "ocupados": [], "partidos": [], "msg": "Error interno del servidor"}), 500


# ====================================================
# GUARDAR PARTIDO INFERIORES
# ====================================================
@views.route('/guardar_partido_inferiores', methods=['POST'])
@admin_required
def guardar_partido_inferiores():

    data = request.form or request.get_json(silent=True)
    if not data or not hasattr(data, "get"):
        return jsonify({"error": "No se enviaron datos"}), 400

    jornada, local_id, visitante_id, fecha, hora, error = _datos_partido_fixture(
        data, "club_local", "club_visitante", "local_id", "visitante_id")
    if error:
        return jsonify({"error": error}), 400

    try:
        # =========================
        # TEMPORADA ACTIVA
        # =========================
        temporada_activa = Temporada.query.filter_by(activa=True).first()
        if not temporada_activa:
            return jsonify({"error": "No hay temporada activa"}), 400

        # 🔥 Tomar torneo activo
        """torneo_activo = Torneo.query.filter_by(activo=True, temporada_id=temporada_activa.id).first()
        if not torneo_activo:
            return jsonify({"error": "No hay torneo activo en la temporada activa"}), 400"""
        
        torneos_temporada = Torneo.query.filter_by(temporada_id=temporada_activa.id).all()
        torneo_activo = next((t for t in torneos_temporada if t.activo), None)
        torneo_inactivo = next((t for t in torneos_temporada if not t.activo), None)

        if not torneo_activo:
            return jsonify({"error": "No hay torneo activo en la temporada activa."}), 400

        # =========================
        # EQUIPOS
        # =========================
        categorias_validas = {c.lower() for c in CATEGORIAS_INFERIORES}

        equipos_local = Equipo.query.filter_by(club_id=local_id, activo=True).all()
        equipos_visit = Equipo.query.filter_by(club_id=visitante_id, activo=True).all()

        categorias_local = {
            e.categoria.lower(): e
            for e in equipos_local
            if e.categoria and e.categoria.lower() in categorias_validas
        }

        categorias_visit = {
            e.categoria.lower(): e
            for e in equipos_visit
            if e.categoria and e.categoria.lower() in categorias_validas
        }

        categorias_comunes = set(categorias_local.keys()).intersection(categorias_visit.keys())

        if not categorias_comunes:
            return jsonify({"error": "Los clubes no comparten categorías de inferiores."}), 400

        generados = []

        # =========================
        # GENERAR PARTIDOS
        # =========================
        for categoria_key in categorias_comunes:

            eq_local = categorias_local[categoria_key]
            eq_visit = categorias_visit[categoria_key]

            ya_enfrentados = (
                Partido.query
                .join(Partido.torneo)
                .filter(
                    Torneo.temporada_id == temporada_activa.id,
                    func.lower(Partido.categoria) == categoria_key,
                    ((Partido.equipo_local_id == eq_local.id) & (Partido.equipo_visitante_id == eq_visit.id)) |
                    ((Partido.equipo_local_id == eq_visit.id) & (Partido.equipo_visitante_id == eq_local.id))
                )
                .first()
            )

            if ya_enfrentados:
                continue

            # Apertura
            # Partido normal
            p = Partido(
                jornada=jornada,
                fecha_partido=fecha,
                hora_partido=hora,
                categoria=eq_local.categoria,
                equipo_local_id=eq_local.id,
                equipo_visitante_id=eq_visit.id,
                torneo_id=torneo_activo.id,  # <- usamos torneo activo
                jugado=False
            )
            db.session.add(p)

            generados.append({
                "categoria": eq_local.categoria,
                "local": eq_local.club.nombre,
                "visitante": eq_visit.club.nombre,
                "torneo": torneo_activo.nombre
            })

            if not torneo_inactivo:
                continue

            # Partido invertido (opcional, si querés ida y vuelta en el mismo torneo)
            p_invertido = Partido(
                jornada=jornada,
                fecha_partido=fecha,
                hora_partido=hora,
                categoria=eq_local.categoria,
                equipo_local_id=eq_visit.id,
                equipo_visitante_id=eq_local.id,
                torneo_id=torneo_inactivo.id,  # <- mismo torneo inactivo
                jugado=False
            )
            db.session.add(p_invertido)

            generados.append({
                "categoria": eq_local.categoria,
                "local": eq_visit.club.nombre,
                "visitante": eq_local.club.nombre,
                "torneo": torneo_inactivo.nombre
            })

        if not generados:
            return jsonify({"error": "No se generaron partidos nuevos."}), 400

        db.session.commit()

        return jsonify({
            "success": True,
            "msg": f"Se generaron {len(generados)} partidos.",
            "partidos": generados
        })

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error en guardar_partido_inferiores")
        return jsonify({"error": "Error interno del servidor"}), 500


# ====================================================
# GENERADOR AUTOMÁTICO DE FIXTURE INFERIORES
# ====================================================

@views.route('/generar_fixture_automatico_inferiores', methods=['POST'])
@admin_required
def generar_fixture_automatico_inferiores():
    import random as _rnd
    from datetime import date as _date, timedelta as _td

    try:
        # ── Temporada / torneo activo ──────────────────────────────────────
        temporada_activa = Temporada.query.filter_by(activa=True).first()
        if not temporada_activa:
            return jsonify({"error": "No hay temporada activa."}), 400

        torneo_activo = Torneo.query.filter_by(
            activo=True, temporada_id=temporada_activa.id
        ).first()
        if not torneo_activo:
            return jsonify({"error": "No hay torneo activo."}), 400

        # ── Verificar que no existan partidos ya cargados ─────────────────
        existentes = Partido.query.filter(
            Partido.torneo_id == torneo_activo.id,
            func.lower(func.trim(Partido.categoria)).in_(['quinta', 'sexta', 'septima'])
        ).count()
        if existentes > 0:
            return jsonify({
                "error": (
                    f"Ya existen {existentes} partido(s) de inferiores en este torneo. "
                    "Borrelos antes de generar el fixture automático."
                )
            }), 400

        # ── Mapear clubes → equipos de inferiores ─────────────────────────
        CATS_INF = ['quinta', 'sexta', 'septima']
        equipos_inf = Equipo.query.filter(
            func.lower(func.trim(Equipo.categoria)).in_(CATS_INF),
            Equipo.activo.is_(True),
        ).all()

        club_cats = {}  # {club_id: {cat: equipo}}
        for e in equipos_inf:
            cat = e.categoria.strip().lower()
            club_cats.setdefault(e.club_id, {})[cat] = e

        club_ids_validos = list(club_cats.keys())
        if len(club_ids_validos) < 2:
            return jsonify({
                "error": "Se necesitan al menos 2 clubes con categorías inferiores."
            }), 400

        # ── Torneo invertido (Apertura ↔ Clausura) ─────────────────────────
        nombre_invertido = FORMATO.torneo_opuesto(torneo_activo.nombre)
        torneo_invertido = Torneo.query.filter_by(
            temporada_id=temporada_activa.id, nombre=nombre_invertido
        ).first()

        # ── Generar schedule ───────────────────────────────────────────────
        rounds = _round_robin(club_ids_validos)

        for jornada_num, matches in enumerate(rounds, start=1):
            for local_club_id, visita_club_id in matches:
                cats_local = club_cats.get(local_club_id, {})
                cats_visit = club_cats.get(visita_club_id, {})
                cats_comunes = set(cats_local.keys()) & set(cats_visit.keys())

                for cat in cats_comunes:
                    eq_local = cats_local[cat]
                    eq_visit = cats_visit[cat]

                    db.session.add(Partido(
                        jornada=jornada_num,
                        fecha_partido=None,
                        hora_partido=None,
                        categoria=cat,
                        equipo_local_id=eq_local.id,
                        equipo_visitante_id=eq_visit.id,
                        torneo_id=torneo_activo.id,
                        jugado=False
                    ))

                    if torneo_invertido:
                        db.session.add(Partido(
                            jornada=jornada_num,
                            fecha_partido=None,
                            hora_partido=None,
                            categoria=cat,
                            equipo_local_id=eq_visit.id,
                            equipo_visitante_id=eq_local.id,
                            torneo_id=torneo_invertido.id,
                            jugado=False
                        ))

        db.session.commit()

        return jsonify({
            "ok": True,
            "redirect": url_for("views.vista_fixture_generado_inferiores"),
            "total_jornadas": len(rounds),
            "total_clubes": len(club_ids_validos)
        })

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error en generar_fixture_automatico_inferiores")
        return jsonify({"error": "Error interno al generar el fixture."}), 500


@views.route('/vista_fixture_generado_inferiores')
@admin_required
def vista_fixture_generado_inferiores():
    temporada_activa = Temporada.query.filter_by(activa=True).first()
    torneo_activo = (
        Torneo.query.filter_by(activo=True, temporada_id=temporada_activa.id).first()
        if temporada_activa else None
    )

    if not torneo_activo:
        flash("No hay torneo activo.", "danger")
        return redirect(url_for("views.cargar_fixture_inferiores"))

    CATS_INF = ['quinta', 'sexta', 'septima']
    partidos = (
        Partido.query
        .filter(
            Partido.torneo_id == torneo_activo.id,
            func.lower(func.trim(Partido.categoria)).in_(CATS_INF)
        )
        .order_by(Partido.jornada, Partido.categoria)
        .all()
    )

    clubes_map = {c.id: c for c in Club.query.all()}

    jornadas_raw = {}   # {jornada_num: {(min_cid, max_cid): cruce_dict}}
    fechas_clasico = {}

    for p in partidos:
        if not p.equipo_local or not p.equipo_visitante:
            continue

        loc_cid = p.equipo_local.club_id
        vis_cid = p.equipo_visitante.club_id
        key = (min(loc_cid, vis_cid), max(loc_cid, vis_cid))

        if p.jornada not in jornadas_raw:
            jornadas_raw[p.jornada] = {}

        if key not in jornadas_raw[p.jornada]:
            lc = clubes_map.get(loc_cid)
            vc = clubes_map.get(vis_cid)
            loc_l = (lc.localidad or '').strip().lower() if lc else ''
            loc_v = (vc.localidad or '').strip().lower() if vc else ''
            jornadas_raw[p.jornada][key] = {
                'local_nombre': lc.nombre if lc else '?',
                'visit_nombre': vc.nombre if vc else '?',
                'local_club_id': loc_cid,
                'visit_club_id': vis_cid,
                'categorias': [],
                'es_clasico': bool(loc_l and loc_v and loc_l == loc_v)
            }

        cat = p.categoria.strip().lower()
        if cat not in jornadas_raw[p.jornada][key]['categorias']:
            jornadas_raw[p.jornada][key]['categorias'].append(cat)

        if p.fecha_partido and p.jornada not in fechas_clasico:
            fechas_clasico[p.jornada] = p.fecha_partido

    # Sort categories within each cruce
    cat_order = {'quinta': 0, 'sexta': 1, 'septima': 2}
    jornadas = {}
    for jornada_num in sorted(jornadas_raw.keys()):
        cruces = list(jornadas_raw[jornada_num].values())
        for c in cruces:
            c['categorias'].sort(key=lambda x: cat_order.get(x, 99))
        jornadas[jornada_num] = cruces

    # Detect jornada where ALL cruces are clásicos
    clasicos_jornada = None
    for jornada_num, cruces in jornadas.items():
        if cruces and all(c['es_clasico'] for c in cruces):
            clasicos_jornada = jornada_num
            break

    return render_template(
        'plantillasAdmin/vista_fixture_generado_inferiores.html',
        jornadas=jornadas,
        torneo=torneo_activo,
        temporada=temporada_activa,
        fechas_clasico=fechas_clasico,
        clasicos_jornada=clasicos_jornada
    )


# ====================================================
# 1) CARGAR ESTADÍSTICAS MAYORES
# ====================================================
@views.route('/cargar_estadisticas_mayores')
@admin_required
def cargar_estadisticas_mayores():
    # Obtener jornadas regulares
    jornadas = (
        db.session.query(Partido.jornada)
        .join(Torneo)
        .join(Temporada)
        .filter(Temporada.activa == True, Torneo.activo == True)
        .distinct()
        .order_by(Partido.jornada)
        .all()
    )
    jornadas = [j[0] for j in jornadas]
    
    # Obtener fases de playoff que tengan partidos cargados
    fases_playoff = (
        Fase.query
        .join(Torneo)
        .join(Temporada)
        .filter(
            Temporada.activa == True,
            Torneo.activo == True,
            Fase.nombre.in_(FORMATO.FASES_PLAYOFF)
        )
        .order_by(Fase.orden)
        .all()
    )
    
    return render_template(
        'plantillasAdmin/cargar_estadisticas_mayores.html', 
        jornadas=jornadas,
        fases_playoff=fases_playoff
    )

# ====================================================
# 2) CRUCES PLAYOFF INFERIORES (NUEVO)
# ====================================================

@views.route("/api/info_cruce_playoff_inferiores/<int:cruce_id>/<categoria>/<ida_vuelta>")
@admin_required
def info_cruce_playoff_inferiores(cruce_id, categoria, ida_vuelta):
    """
    Devuelve información detallada de un cruce de playoff de inferiores (por partido, categoría e ida/vuelta)
    Solo considera el torneo activo de la temporada activa.
    """
    try:
        categoria = categoria.lower().strip()

        if categoria not in ("quinta", "sexta", "septima"):
            return jsonify({"error": "Categoría inválida"})

        # 🔹 Obtener torneo activo de la temporada activa
        torneo_activo = Torneo.query.join(Temporada).filter(
            Temporada.activa == True,
            Torneo.activo == True
        ).first()

        if not torneo_activo:
            return jsonify({"error": "No hay torneo activo en la temporada activa"})

        # 🔹 Buscar partido en el torneo activo
        partido = Partido.query.filter_by(
            id=cruce_id,
            torneo_id=torneo_activo.id
        ).first()

        if not partido:
            print(f"[DEBUG] info_cruce_playoff_inferiores: Partido id={cruce_id} no encontrado o no pertenece al torneo activo")
            return jsonify({"error": "Partido no encontrado"})

        print(
            f"[DEBUG] info_cruce_playoff_inferiores: "
            f"id={partido.id}, jugado={partido.jugado}, "
            f"local={partido.equipo_local.club.nombre}, "
            f"visitante={partido.equipo_visitante.club.nombre}"
        )

        # 🔹 Obtener nombre de la fase si existe
        fase_nombre = partido.fase.nombre if partido.fase else None

        info = {
            "fase_nombre": fase_nombre,  # 👈 IMPORTANTE PARA EL JS
            "local_id": partido.equipo_local.club_id,
            "visitante_id": partido.equipo_visitante.club_id,
            "local_nombre": partido.equipo_local.club.nombre,
            "visitante_nombre": partido.equipo_visitante.club.nombre,
            categoria: {
                "id": partido.id,
                "jugado": partido.jugado,
                "local": partido.equipo_local.id,
                "visitante": partido.equipo_visitante.id
            }
        }

        return jsonify(info)

    except Exception as e:
        print("ERROR info_cruce_playoff_inferiores:", e)
        return jsonify({"error": "Error interno"})
    
@views.route("/api/cruces_playoff_inferiores/<int:fase_id>/<categoria>/<ida_vuelta>")
@admin_required
def cruces_playoff_inferiores(fase_id, categoria, ida_vuelta):
    """
    Devuelve los cruces de playoff para una fase, categoría e ida/vuelta específica (inferiores)
    Solo considera partidos del torneo activo de la temporada activa.
    """
    try:
        categoria = categoria.lower().strip()
        if categoria not in ("quinta", "sexta", "septima"):
            return jsonify([])

        ida_vuelta = ida_vuelta.lower() if isinstance(ida_vuelta, str) else ida_vuelta
        es_ida = ida_vuelta == "ida" or ida_vuelta is True or ida_vuelta == 1
        jornada = 1 if es_ida else 2

        # 🔹 Obtener torneo activo de la temporada activa
        torneo_activo = Torneo.query.join(Temporada).filter(
            Temporada.activa == True,
            Torneo.activo == True
        ).first()

        if not torneo_activo:
            return jsonify([])

        # 🔹 Filtrar partidos por torneo activo
        partidos = (
            Partido.query
            .filter_by(
                fase_id=fase_id,
                categoria=categoria,
                jornada=jornada,
                torneo_id=torneo_activo.id
            )
            .all()
        )

        print(f"[DEBUG] Playoff: fase_id={fase_id}, categoria={categoria}, jornada={jornada}")
        for p in partidos:
            print(f"[DEBUG] Partido id={p.id}, jugado={p.jugado}, local={p.equipo_local.club.nombre}, visitante={p.equipo_visitante.club.nombre}")

        partidos_pendientes = [p for p in partidos if not p.jugado]
        print(f"[DEBUG] Total partidos pendientes: {len(partidos_pendientes)}")

        resultado = []
        for p in partidos_pendientes:
            resultado.append({
                "id": p.id,
                "texto": f"{p.equipo_local.club.nombre} vs {p.equipo_visitante.club.nombre}"
            })

        return jsonify(resultado)

    except Exception as e:
        print("ERROR cruces_playoff_inferiores:", e)
        return jsonify([])

@views.route('/playoff/chequeo_resultados_inferiores')
@admin_required
def chequeo_resultados_playoff_inferiores():
    """
    Visualiza todos los partidos de playoff de INFERIORES con resultados cargados
    """
    try:
        fases = db.session.query(Fase).filter(
            Fase.partidos.any()
        ).all()
        partidos_por_fase = {}
        for fase in fases:
            partidos = Partido.query.filter_by(
                fase_id=fase.id,
                jugado=True
            ).filter(Partido.categoria.in_(['quinta', 'sexta', 'septima'])).options(
                joinedload(Partido.equipo_local).joinedload(Equipo.club),
                joinedload(Partido.equipo_visitante).joinedload(Equipo.club),
                joinedload(Partido.estadisticas_jugadores).joinedload(EstadoJugadorPartido.jugador)
            ).all()
            if partidos:
                datos_partidos = []
                for partido in partidos:
                    stats = {}
                    for stat in partido.estadisticas_jugadores:
                        stats[stat.jugador.numero_carnet] = {
                            'nombre': f"{stat.jugador.nombre} {stat.jugador.apellido}",
                            'goles': stat.cant_goles,
                            'amarillas': stat.tarjetas_amarillas,
                            'rojas': stat.tarjetas_rojas
                        }
                    datos_partidos.append({
                        'id': partido.id,
                        'fecha': partido.fecha_partido,
                        'hora': partido.hora_partido,
                        'jornada': partido.jornada,
                        'categoria': partido.categoria,
                        'equipo_local': {
                            'nombre': partido.equipo_local.club.nombre,
                            'id': partido.equipo_local_id
                        },
                        'equipo_visitante': {
                            'nombre': partido.equipo_visitante.club.nombre,
                            'id': partido.equipo_visitante_id
                        },
                        'goles_local': partido.goles_local,
                        'goles_visitante': partido.goles_visitante,
                        'estadisticas': stats
                    })
                clave_fase = f"{fase.torneo.nombre} - {fase.nombre}"
                if clave_fase not in partidos_por_fase:
                    partidos_por_fase[clave_fase] = {
                        'fase_id': fase.id,
                        'fase_nombre': fase.nombre,
                        'torneo': fase.torneo.nombre,
                        'ida_vuelta': fase.ida_vuelta,
                        'partidos': []
                    }
                partidos_por_fase[clave_fase]['partidos'].extend(datos_partidos)
        return render_template(
            'plantillasAdmin/chequeo_resultado_playoff_inferiores.html',
            usuario=current_user,
            partidos_por_fase=partidos_por_fase
        )
    except Exception:
        current_app.logger.exception("Error en chequeo_resultados_playoff_inferiores")
        return "No se pudieron cargar los resultados.", 500

@views.route('/playoff/partidos_inferiores', methods=['GET'])
@admin_required
def vista_partidos_playoff_inferiores():
    from app.models.models import Torneo
    torneos = Torneo.query.order_by(Torneo.id.desc()).all()
    fases_list = Fase.query.filter(Fase.nombre.in_(FORMATO.FASES_PLAYOFF)).order_by(Fase.orden).all()
    fases_dict = {}
    for fase in fases_list:
        if fase.nombre not in fases_dict:
            fases_dict[fase.nombre] = fase
    fases = list(fases_dict.values())
    partidos = (
        Partido.query
        .join(Fase)
        .join(Torneo, Partido.torneo_id == Torneo.id)
        .filter(Fase.nombre.in_(FORMATO.FASES_PLAYOFF))
        .filter(Partido.categoria.in_(['quinta', 'sexta', 'septima']))
        .order_by(Torneo.id.desc(), Fase.orden, Partido.jornada)
        .all()
    )
    return render_template(
        "plantillasAdmin/ver_partidos_playoff_inferiores.html",
        torneos=torneos,
        fases=fases,
        partidos=partidos
    )


# ====================================================
# 2) CRUCES PLAYOFF MAYORES (NUEVO)
# ====================================================
@views.route("/api/cruces_playoff_mayores/<int:fase_id>/<categoria>/<ida_vuelta>")
@admin_required
def cruces_playoff_mayores(fase_id, categoria, ida_vuelta):
    """
    Retorna los cruces de playoff para una fase, categoría e ida/vuelta específica
    ida_vuelta puede ser 'ida', 'vuelta', o 'todos' para ambos
    
    Para ida/vuelta, usa el campo jornada:
    - jornada=1 → IDA
    - jornada=2 → VUELTA
    """
    try:
        torneo_activo = Torneo.query.join(Temporada)\
            .filter(Temporada.activa == True, Torneo.activo == True).first()
        if not torneo_activo:
            return jsonify([])
        
        categoria = categoria.lower().strip()
        ida_vuelta = ida_vuelta.lower().strip()
        
        # Obtener la fase para verificar si es ida_vuelta
        fase = Fase.query.get(fase_id)
        if not fase:
            return jsonify([])
        
        # Filtrar por ida/vuelta usando jornada
        query = Partido.query.filter(
            Partido.fase_id == fase_id,
            Partido.torneo_id == torneo_activo.id,
            db.func.lower(Partido.categoria) == categoria,
            Partido.jugado == False
        )
        
        # Si especifica ida o vuelta, filtrar por jornada
        if ida_vuelta == "ida":
            query = query.filter(Partido.jornada == 1)
        elif ida_vuelta == "vuelta":
            query = query.filter(Partido.jornada == 2)
        
        partidos = query.all()
        
        print(f"🎯 Cruces playoff: fase_id={fase_id}, categoria={categoria}, ida_vuelta={ida_vuelta}, partidos={len(partidos)}")
        
        # Agrupar por cruce (local vs visitante)
        cruces = {}
        for p in partidos:
            if not p.equipo_local or not p.equipo_visitante:
                continue
            
            key = tuple(sorted([p.equipo_local.club_id, p.equipo_visitante.club_id]))
            if key not in cruces:
                cruces[key] = {
                    "texto": f"{p.equipo_local.club.nombre} vs {p.equipo_visitante.club.nombre}",
                    "id_representativa": p.id,
                    "local_club": p.equipo_local.club.nombre,
                    "visitante_club": p.equipo_visitante.club.nombre,
                    "local_id": p.equipo_local.club_id,
                    "visitante_id": p.equipo_visitante.club_id,
                    "jornada": p.jornada
                }
        
        respuesta = []
        for c in cruces.values():
            respuesta.append({
                "id": c["id_representativa"],
                "texto": c["texto"],
                "local_club": c["local_club"],
                "visitante_club": c["visitante_club"],
                "local_id": c["local_id"],
                "visitante_id": c["visitante_id"],
                "jornada": c["jornada"]
            })
        
        return jsonify(respuesta)
    
    except Exception as e:
        print(f"❌ ERROR cruces_playoff_mayores: {e}")
        return jsonify([]), 500


# 2.4) INFO CRUCE PLAYOFF (NUEVO)
# ====================================================
@views.route("/api/info_cruce_playoff/<int:cruce_id>/<categoria>/<ida_vuelta>")
@admin_required
def info_cruce_playoff(cruce_id, categoria, ida_vuelta):
    """
    Retorna información de un cruce playoff específico con ambas categorías
    Incluye validación: no se puede cargar vuelta si ida no está completada
    
    Usa jornada para distinguir:
    - jornada=1 → IDA
    - jornada=2 → VUELTA
    """
    try:
        partido = Partido.query.get_or_404(cruce_id)
        
        torneo_activo = Torneo.query.join(Temporada)\
            .filter(Temporada.activa == True, Torneo.activo == True).first()
        if not torneo_activo or partido.torneo_id != torneo_activo.id:
            return jsonify({"error": "Cruce no válido"}), 400
        
        ida_vuelta = ida_vuelta.lower().strip()
        
        # ✅ VALIDACIÓN: Si es vuelta, verificar que ida esté completada
        if ida_vuelta == "vuelta":
            # En la vuelta, los equipos están invertidos, así que buscamos con ambas posibilidades
            partido_ida = Partido.query.filter(
                Partido.fase_id == partido.fase_id,
                Partido.categoria == categoria,
                Partido.jornada == 1,
                db.or_(
                    db.and_(
                        Partido.equipo_local_id == partido.equipo_local_id,
                        Partido.equipo_visitante_id == partido.equipo_visitante_id
                    ),
                    db.and_(
                        Partido.equipo_local_id == partido.equipo_visitante_id,
                        Partido.equipo_visitante_id == partido.equipo_local_id
                    )
                )
            ).first()
            
            if not partido_ida or not partido_ida.jugado:
                return jsonify({"error": "No puedes cargar la vuelta sin haber completado la ida"}), 400
        
        local_club_id = partido.equipo_local.club_id
        visitante_club_id = partido.equipo_visitante.club_id
        
        equipos_local = Equipo.query.filter_by(club_id=local_club_id, activo=True).all()
        equipos_visitante = Equipo.query.filter_by(club_id=visitante_club_id, activo=True).all()
        
        ids_equipos_local = [e.id for e in equipos_local]
        ids_equipos_visitante = [e.id for e in equipos_visitante]
        
        # Buscar partidos de este cruce en la misma fase, filtrando por ida/vuelta (jornada)
        query = Partido.query.filter(
            Partido.fase_id == partido.fase_id,
            Partido.torneo_id == torneo_activo.id,
            Partido.equipo_local_id.in_(ids_equipos_local),
            Partido.equipo_visitante_id.in_(ids_equipos_visitante),
            db.func.lower(Partido.categoria).in_(["primera", "reserva"])
        )
        
        # Filtrar por ida o vuelta usando jornada
        if ida_vuelta == "ida":
            query = query.filter(Partido.jornada == 1)
        elif ida_vuelta == "vuelta":
            query = query.filter(Partido.jornada == 2)
        
        partidos = query.all()
        
        partido_primera = next((p for p in partidos if p.categoria.lower() == "primera"), None)
        partido_reserva = next((p for p in partidos if p.categoria.lower() == "reserva"), None)
        
        return jsonify({
            "primera": {
                "id": partido_primera.id if partido_primera else None,
                "jugado": partido_primera.jugado if partido_primera else True,
                "local": partido_primera.equipo_local_id if partido_primera else None,
                "visitante": partido_primera.equipo_visitante_id if partido_primera else None,
            },
            "reserva": {
                "id": partido_reserva.id if partido_reserva else None,
                "jugado": partido_reserva.jugado if partido_reserva else True,
                "local": partido_reserva.equipo_local_id if partido_reserva else None,
                "visitante": partido_reserva.equipo_visitante_id if partido_reserva else None,
            },
            "local_id": local_club_id,
            "local_nombre": partido.equipo_local.club.nombre,
            "visitante_id": visitante_club_id,
            "visitante_nombre": partido.equipo_visitante.club.nombre,
            "jornada": partido.jornada,
            "fase_nombre": partido.fase.nombre if partido.fase else None,
        })
    
    except Exception:
        current_app.logger.exception("Error en info_cruce_playoff")
        return jsonify({"error": "No se pudo cargar la información del cruce."}), 500

# ====================================================
# 1) CRUCES PENDIENTES MAYORES
# ====================================================
@views.route("/api/cruces_pendientes_mayores/<int:jornada>")
@admin_required
def cruces_pendientes_mayores(jornada):
    # Obtener torneo activo directamente
    torneo_activo = Torneo.query.filter_by(activo=True).first()
    if not torneo_activo:
        return jsonify([])

    # 🔥 Normalizamos categoría a minúsculas
    partidos = Partido.query.filter(
        Partido.jornada == jornada,
        Partido.torneo_id == torneo_activo.id,
        db.func.lower(Partido.categoria).in_(["primera", "reserva"]),
        Partido.jugado == False
    ).all()

    cruces = {}
    for p in partidos:
        if not p.equipo_local or not p.equipo_visitante:
            continue

        key = tuple(sorted([p.equipo_local.club_id, p.equipo_visitante.club_id]))
        if key not in cruces:
            cruces[key] = {
                "texto": f"{p.equipo_local.club.nombre} vs {p.equipo_visitante.club.nombre}",
                "id_representativa": p.id,
                "primera": None,
                "reserva": None
            }

        cat = p.categoria.lower()
        if cat == "primera":
            cruces[key]["primera"] = p.id
        elif cat == "reserva":
            cruces[key]["reserva"] = p.id

    respuesta = []
    for c in cruces.values():
        if c["primera"] or c["reserva"]:
            respuesta.append({
                "id": c["id_representativa"],
                "texto": c["texto"],
                "primera": c["primera"],
                "reserva": c["reserva"]
            })

    return jsonify(respuesta)


# ====================================================
# 2) INFO CRUCE MAYORES
# ====================================================
@views.route("/api/info_cruce/<int:cruce_id>")
@admin_required
def info_cruce(cruce_id):
    try:
        partido_base = Partido.query.get_or_404(cruce_id)

        # 🔥 Usar torneo activo en vez de "Apertura"
        torneo_activo = Torneo.query.filter_by(activo=True).first()
        if not torneo_activo or partido_base.torneo_id != torneo_activo.id:
            return jsonify({"error": "Este cruce no pertenece al torneo activo"}), 400

        local_club_id = partido_base.equipo_local.club_id
        visitante_club_id = partido_base.equipo_visitante.club_id

        equipos_local = Equipo.query.filter_by(club_id=local_club_id, activo=True).all()
        equipos_visitante = Equipo.query.filter_by(club_id=visitante_club_id, activo=True).all()

        ids_equipos_local = [e.id for e in equipos_local]
        ids_equipos_visitante = [e.id for e in equipos_visitante]

        partidos = Partido.query.filter(
            Partido.jornada == partido_base.jornada,
            Partido.torneo_id == torneo_activo.id,
            Partido.equipo_local_id.in_(ids_equipos_local),
            Partido.equipo_visitante_id.in_(ids_equipos_visitante),
            db.func.lower(Partido.categoria).in_(["primera", "reserva"])
        ).all()

        partido_primera = next((p for p in partidos if p.categoria.lower() == "primera"), None)
        partido_reserva = next((p for p in partidos if p.categoria.lower() == "reserva"), None)

        return jsonify({
            "primera": {
                "id": partido_primera.id if partido_primera else None,
                "jugado": partido_primera.jugado if partido_primera else True,
                "local": partido_primera.equipo_local_id if partido_primera else None,
                "visitante": partido_primera.equipo_visitante_id if partido_primera else None,
            },
            "reserva": {
                "id": partido_reserva.id if partido_reserva else None,
                "jugado": partido_reserva.jugado if partido_reserva else True,
                "local": partido_reserva.equipo_local_id if partido_reserva else None,
                "visitante": partido_reserva.equipo_visitante_id if partido_reserva else None,
            },
            "local_id": local_club_id,
            "local_nombre": partido_base.equipo_local.club.nombre,
            "visitante_id": visitante_club_id,
            "visitante_nombre": partido_base.equipo_visitante.club.nombre,
            "jornada": partido_base.jornada
        })

    except Exception:
        current_app.logger.exception("Error en info_cruce")
        return jsonify({"error": "No se pudo cargar la información del cruce."}), 500


# ====================================================
# 4) GUARDAR ESTADÍSTICAS MAYORES
# ====================================================
STATS_MAX_GOLES = 99
STATS_MAX_LISTA = 40


def _int_estricto(valor, minimo=0, maximo=STATS_MAX_GOLES):
    """int de un entero JSON o de un texto de dígitos ASCII (rechaza bool, floats y rangos)."""
    if isinstance(valor, bool):
        raise ValueError("bool")
    if isinstance(valor, int):
        numero = valor
    elif isinstance(valor, str) and valor.strip().isascii() and valor.strip().isdigit():
        numero = int(valor.strip())
    else:
        raise ValueError("no es entero")
    if not minimo <= numero <= maximo:
        raise ValueError("fuera de rango")
    return numero


def _sanear_payload_estadisticas(data, tarjetas_como_dict=False):
    """Valida la forma del JSON de estadísticas de un partido y devuelve (limpio, error).

    No decide reglas de negocio (penales, ida/vuelta): solo garantiza tipos, rangos y largos
    para que el resto no falle con un 500 por datos malformados. Comprueba además que todos
    los jugadores mencionados existan.
    """
    if not isinstance(data, dict):
        return None, "Datos inválidos."
    limpio = {}
    try:
        limpio["partido_id"] = _int_estricto(data.get("partido_id"), 1, 2_000_000_000)
        limpio["goles_local"] = _int_estricto(data.get("goles_local", 0))
        limpio["goles_visitante"] = _int_estricto(data.get("goles_visitante", 0))
    except ValueError:
        return None, "partido_id o goles inválidos."

    ids_jugadores = set()

    for lado in ("local", "visitante"):
        clave = f"goleadores_{lado}"
        lista = data.get(clave) or []
        if not isinstance(lista, list) or len(lista) > STATS_MAX_LISTA:
            return None, f"{clave} inválido."
        goleadores = []
        for item in lista:
            if not isinstance(item, dict):
                return None, f"{clave} inválido."
            try:
                jid = item.get("jugador_id")
                jid = None if jid in (None, "") else _int_estricto(jid, 1, 2_000_000_000)
                goles = _int_estricto(item.get("goles", 0))
            except ValueError:
                return None, f"{clave} inválido."
            if jid is not None:
                ids_jugadores.add(jid)
            goleadores.append({"jugador_id": jid, "goles": goles})
        limpio[clave] = goleadores

        for tipo in ("amarillas", "rojas"):
            clave = f"{tipo}_{lado}"
            valor = data.get(clave) or []
            try:
                if isinstance(valor, dict):  # inferiores: {jugador_id: cantidad}
                    if not tarjetas_como_dict or len(valor) > STATS_MAX_LISTA:
                        raise ValueError
                    limpio[clave] = {str(_int_estricto(k, 1, 2_000_000_000)): _int_estricto(v, 0, 5)
                                     for k, v in valor.items()}
                    ids_jugadores.update(int(k) for k in limpio[clave])
                elif isinstance(valor, list) and len(valor) <= STATS_MAX_LISTA:
                    limpio[clave] = [_int_estricto(j, 1, 2_000_000_000) for j in valor]
                    ids_jugadores.update(limpio[clave])
                else:
                    raise ValueError
            except ValueError:
                return None, f"{clave} inválido."

    penales = data.get("penales")
    if isinstance(penales, bool) or not (penales is None or isinstance(penales, (dict, list, str, int))):
        return None, "penales inválido."
    if isinstance(penales, dict):
        if len(penales) > 4:
            return None, "penales inválido."
        try:
            for v in penales.values():
                if v not in (None, ""):
                    _int_estricto(v)
        except ValueError:
            return None, "penales inválido."
    limpio["penales"] = penales

    if ids_jugadores:
        existentes = {j for (j,) in db.session.query(Jugador.numero_carnet)
                      .filter(Jugador.numero_carnet.in_(ids_jugadores))}
        if existentes != ids_jugadores:
            return None, "Alguno de los jugadores indicados no existe."

    return limpio, None


def validar_y_guardar_estadisticas(data, categoria, notificar=True, cerrado_por=None):
    """Valida y guarda el resultado final de un partido de Primera/Reserva.

    `notificar=False` omite capturas para redes de jornada completa (lo usa el cierre
    del delegado). `cerrado_por` es el id del usuario que cierra, si se quiere dejar registro.
    """
    data, error = _sanear_payload_estadisticas(data)
    if error:
        return {"success": False, "message": error}, 400
    id_partido = data["partido_id"]

    goles_local = data["goles_local"]
    goles_visitante = data["goles_visitante"]
    goleadores_local = data.get("goleadores_local", [])
    goleadores_visitante = data.get("goleadores_visitante", [])
    amarillas_local = data.get("amarillas_local", [])
    amarillas_visitante = data.get("amarillas_visitante", [])
    rojas_local = data.get("rojas_local", [])
    rojas_visitante = data.get("rojas_visitante", [])

    partido = Partido.query.get_or_404(id_partido)

    torneo_activo = Torneo.query.join(Temporada).filter(
        Temporada.activa == True, Torneo.activo == True
    ).first()
    if not torneo_activo or partido.torneo_id != torneo_activo.id:
        return {"success": False, "message": "Este endpoint solo guarda partidos del Apertura."}, 400

    if partido.categoria.lower() != categoria.lower():
        return {"success": False, "message": f"Este endpoint solo guarda datos de {categoria.capitalize()}."}, 400

    if partido.jugado:
        return {"success": False, "message": f"El partido de {categoria.capitalize()} ya fue cargado."}, 400

    total_local = sum(int(g.get("goles", 0)) for g in goleadores_local)
    total_visitante = sum(int(g.get("goles", 0)) for g in goleadores_visitante)
    if total_local != goles_local or total_visitante != goles_visitante:
        return {"success": False, "message": "Los goles no coinciden con los goleadores."}, 400

    # ── Validar goleadores duplicados (mismo jugador_id en dos entradas) ──
    for lado, lista in [("local", goleadores_local), ("visitante", goleadores_visitante)]:
        vistos = {}
        for item in lista:
            jid = item.get("jugador_id")
            if jid is None:
                continue
            if jid in vistos:
                jugador = Jugador.query.get(jid)
                nombre = f"{jugador.nombre} {jugador.apellido}" if jugador else f"ID {jid}"
                return {
                    "success": False,
                    "message": f"El jugador {nombre} ({lado}) aparece más de una vez en los goleadores. Cargá todos sus goles en una sola entrada."
                }, 400
            vistos[jid] = True

    # ── Validar tarjetas duplicadas y combinación amarilla+roja ──
    def _ids(lista):
        return [int(j) for j in lista if j is not None]

    def _duplicados(lista):
        vistos, dups = set(), set()
        for jid in lista:
            if jid in vistos:
                dups.add(jid)
            vistos.add(jid)
        return dups

    lista_amarillas = _ids(amarillas_local + amarillas_visitante)
    lista_rojas = _ids(rojas_local + rojas_visitante)

    dup_amarillas = _duplicados(lista_amarillas)
    if dup_amarillas:
        nombres = []
        for jid in dup_amarillas:
            j = Jugador.query.get(jid)
            nombres.append(f"{j.nombre} {j.apellido}" if j else f"ID {jid}")
        return {
            "success": False,
            "message": f"Un jugador no puede tener dos tarjetas amarillas en el mismo partido: {', '.join(nombres)}."
        }, 400

    dup_rojas = _duplicados(lista_rojas)
    if dup_rojas:
        nombres = []
        for jid in dup_rojas:
            j = Jugador.query.get(jid)
            nombres.append(f"{j.nombre} {j.apellido}" if j else f"ID {jid}")
        return {
            "success": False,
            "message": f"Un jugador no puede tener dos tarjetas rojas en el mismo partido: {', '.join(nombres)}."
        }, 400

    conflictos = set(lista_amarillas) & set(lista_rojas)
    if conflictos:
        nombres = []
        for jid in conflictos:
            j = Jugador.query.get(jid)
            nombres.append(f"{j.nombre} {j.apellido}" if j else f"ID {jid}")
        return {
            "success": False,
            "message": f"Un jugador no puede tener amarilla y roja en el mismo partido: {', '.join(nombres)}."
        }, 400


    penales = data.get("penales")
    from app.routes.views import fase_requiere_ganador
    requiere_ganador = fase_requiere_ganador(partido)
    
    empate = goles_local == goles_visitante
    es_ida_vuelta = getattr(partido.fase, "ida_vuelta", False)

    if requiere_ganador:
        if es_ida_vuelta:
            # Permitir empate en la ida (jornada 1)
            if partido.jornada == 1:
                partido.penales_local = None
                partido.penales_visitante = None
                partido.definido_por_penales = False
            else:
                # En la vuelta (jornada 2), buscar el partido de ida y calcular el global
                from sqlalchemy import or_, and_
                partido_ida = Partido.query.filter(
                    Partido.fase_id == partido.fase_id,
                    Partido.jornada == 1,
                    Partido.categoria == partido.categoria,
                    or_(
                        and_(
                            Partido.equipo_local_id == partido.equipo_local_id,
                            Partido.equipo_visitante_id == partido.equipo_visitante_id
                        ),
                        and_(
                            Partido.equipo_local_id == partido.equipo_visitante_id,
                            Partido.equipo_visitante_id == partido.equipo_local_id
                        )
                    )
                ).first()
                if not partido_ida or not partido_ida.jugado:
                    # Si la ida no está jugada, no se puede cargar la vuelta
                    return {"success": False, "message": "Debe cargar primero el partido de ida"}, 400
                goles_global_local = goles_local + partido_ida.goles_local
                goles_global_visitante = goles_visitante + partido_ida.goles_visitante
                global_empate = goles_global_local == goles_global_visitante
                if global_empate:
                    # Robustecer validación de penales (acepta dict, str, list, int)
                    print(f"[DEBUG] Penales recibidos: {penales} ({type(penales)})")
                    pl = pv = None
                    if isinstance(penales, dict):
                        pl = penales.get("local") or penales.get("l") or penales.get("0")
                        pv = penales.get("visitante") or penales.get("v") or penales.get("1")
                    elif isinstance(penales, str):
                        partes = penales.replace(",", "-").replace(" ", "").split("-")
                        if len(partes) == 2:
                            pl, pv = partes
                    elif isinstance(penales, list):
                        if len(penales) == 2:
                            pl, pv = penales
                    elif isinstance(penales, int):
                        pl = penales
                        pv = None
                    # Si viene como None, string vacío, etc
                    if pl is None or pv is None:
                        print(f"[ERROR] Penales incompletos: pl={pl}, pv={pv}")
                        return {"success": False, "message": "Debe cargar los penales para definir el cruce", "requiere_penales": True}, 400
                    try:
                        pl = int(pl)
                        pv = int(pv)
                    except Exception:
                        print(f"[ERROR] Penales mal formateados: pl={pl}, pv={pv}")
                        return {"success": False, "message": "Penales mal formateados", "requiere_penales": True}, 400
                    if pl == pv:
                        print(f"[ERROR] Penales empatados: pl={pl}, pv={pv}")
                        return {"success": False, "message": "Los penales no pueden empatar", "requiere_penales": True}, 400
                    print(f"[DEBUG] Penales OK: local={pl}, visitante={pv}")
                    partido.penales_local = pl
                    partido.penales_visitante = pv
                    partido.definido_por_penales = True
                else:
                    partido.penales_local = None
                    partido.penales_visitante = None
                    partido.definido_por_penales = False
        else:
            if empate:
                # Robustecer validación de penales (acepta dict, str, list, int)
                print(f"[DEBUG] Penales recibidos: {penales} ({type(penales)})")
                pl = pv = None
                if isinstance(penales, dict):
                    pl = penales.get("local") or penales.get("l") or penales.get("0")
                    pv = penales.get("visitante") or penales.get("v") or penales.get("1")
                elif isinstance(penales, str):
                    partes = penales.replace(",", "-").replace(" ", "").split("-")
                    if len(partes) == 2:
                        pl, pv = partes
                elif isinstance(penales, list):
                    if len(penales) == 2:
                        pl, pv = penales
                elif isinstance(penales, int):
                    pl = penales
                    pv = None
                if pl is None or pv is None:
                    print(f"[ERROR] Penales incompletos: pl={pl}, pv={pv}")
                    return {"success": False, "message": "Debe cargar los penales para definir el partido", "requiere_penales": True}, 400
                try:
                    pl = int(pl)
                    pv = int(pv)
                except Exception:
                    print(f"[ERROR] Penales mal formateados: pl={pl}, pv={pv}")
                    return {"success": False, "message": "Penales mal formateados", "requiere_penales": True}, 400
                if pl == pv:
                    print(f"[ERROR] Penales empatados: pl={pl}, pv={pv}")
                    return {"success": False, "message": "Los penales no pueden empatar", "requiere_penales": True}, 400
                print(f"[DEBUG] Penales OK: local={pl}, visitante={pv}")
                partido.penales_local = pl
                partido.penales_visitante = pv
                partido.definido_por_penales = True
            else:
                partido.penales_local = None
                partido.penales_visitante = None
                partido.definido_por_penales = False
    else:
        partido.penales_local = None
        partido.penales_visitante = None
        partido.definido_por_penales = False

    partido.goles_local = goles_local
    partido.goles_visitante = goles_visitante
    partido.jugado = True
    partido.cerrado_por = cerrado_por
    db.session.flush()

    stats = {}
    def ensure(jid):
        if jid not in stats:
            stats[jid] = {"cant_goles": 0, "tarjetas_amarillas": 0, "tarjetas_rojas": 0}

    for item in (goleadores_local + goleadores_visitante):
        jugador_id = item.get("jugador_id")
        if jugador_id is None:
            continue
        goles = int(item.get("goles", 0))
        ensure(jugador_id)
        stats[jugador_id]["cant_goles"] += goles

    for j in amarillas_local + amarillas_visitante:
        ensure(j)
        stats[j]["tarjetas_amarillas"] += 1

    for j in rojas_local + rojas_visitante:
        ensure(j)
        stats[j]["tarjetas_rojas"] += 1

    try:
        for jugador_id, valores in stats.items():
            db.session.add(EstadoJugadorPartido(
                id_jugador=int(jugador_id),
                id_partido=id_partido,
                cant_goles=int(valores["cant_goles"]),
                tarjetas_amarillas=int(valores["tarjetas_amarillas"]),
                tarjetas_rojas=int(valores["tarjetas_rojas"])
            ))
        db.session.flush()

        recalcular_tabla_posiciones(partido.categoria)

        db.session.commit()
        
        if not notificar:
            return {"success": True, "message": "Estadísticas guardadas correctamente", "jornada_completa": False}, 200

        # -------------------- CAPTURAS PARA REDES AL COMPLETAR LA JORNADA (MAYORES) --------------------
        try:
            if jornada_completa(partido.jornada, categoria="Mayores"):
                try:
                    generar_capturas_jornada(bloque="mayores", jornada=partido.jornada)
                except Exception as e:
                    print(f"⚠️ Error generando capturas para redes (mayores): {e}")

                return {
                    "success": True,
                    "message": f"Jornada {partido.jornada} de Mayores completa. Estadísticas actualizadas",
                    "jornada_completa": True
                }, 200
            return {"success": True, "message": "Estadísticas guardadas correctamente", "jornada_completa": False}, 200

        except Exception:
            current_app.logger.exception("Error al verificar la jornada completa (mayores)")
            return {"success": True, "message": "Estadísticas guardadas correctamente", "jornada_completa": False}, 200

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error guardando estadísticas")
        return {"success": False, "message": "Error interno del servidor"}, 500


# ====================================================
# 5) ENDPOINTS ESPECÍFICOS
# ====================================================
@views.route("/api/guardar_primera", methods=["POST"])
@admin_required
def guardar_primera():
    data = request.get_json(silent=True)
    resp, code = validar_y_guardar_estadisticas(data, "primera")
    return jsonify(resp), code

@views.route("/api/guardar_reserva", methods=["POST"])
@admin_required
def guardar_reserva():
    data = request.get_json(silent=True)
    resp, code = validar_y_guardar_estadisticas(data, "reserva")
    return jsonify(resp), code


# ====================================================
# CARGAR ESTADÍSTICAS INFERIORES
# ====================================================
@views.route('/cargar_estadisticas_inferiores')
@admin_required
def cargar_estadisticas_inferiores():
    categorias_inferiores = ["quinta", "sexta", "septima"]

    jornadas = (
        db.session.query(Partido.jornada)
        .filter(db.func.lower(Partido.categoria).in_(categorias_inferiores))
        .distinct()
        .order_by(Partido.jornada)
        .all()
    )
    jornadas = [j[0] for j in jornadas]

    # Obtener fases de playoff que tengan partidos cargados
    fases_playoff = (
        Fase.query
        .join(Torneo)
        .join(Temporada)
        .filter(
            Temporada.activa == True,
            Torneo.activo == True,
            Fase.nombre.in_(FORMATO.FASES_PLAYOFF)
        )
        .order_by(Fase.orden)
        .all()
    )

    return render_template(
        'plantillasAdmin/cargar_estadisticas_inferiores.html',
        jornadas=jornadas,
        fases_playoff=fases_playoff
    )
    
# ====================================================
# CRUCES POR JORNADA
# ====================================================
@views.route("/api/cruces_por_jornada_inferiores/<int:jornada>")
@admin_required
def cruces_por_jornada_inferiores(jornada):


    from sqlalchemy import or_
    categorias = ["quinta", "sexta", "septima"]
    temporada_activa = Temporada.query.filter_by(activa=True).first()

    if not temporada_activa:
        return jsonify([])

    torneo_apertura = Torneo.query.filter_by(
        activo = True,
        temporada_id=temporada_activa.id
    ).first()

    if not torneo_apertura:
        return jsonify([])
    # Buscar id de fase regular para el torneo apertura
    fase_regular = Fase.query.filter_by(nombre="Regular", torneo_id=torneo_apertura.id).first()

    if fase_regular is not None:
        partidos = (
            Partido.query
            .filter(
                Partido.jornada == jornada,
                db.func.lower(Partido.categoria).in_(categorias),
                Partido.torneo_id == torneo_apertura.id,
                or_(Partido.fase_id == None, Partido.fase_id == fase_regular.id)
            )
            .all()
        )
    else:
        partidos = (
            Partido.query
            .filter(
                Partido.jornada == jornada,
                db.func.lower(Partido.categoria).in_(categorias),
                Partido.torneo_id == torneo_apertura.id,
                Partido.fase_id == None
            )
            .all()
        )

    print("Jornada seleccionada:", jornada)
    print("Partidos encontrados:", [p.id for p in partidos])

    cruces = {}

    for p in partidos:
        local = p.equipo_local.club.nombre if p.equipo_local and p.equipo_local.club else "Desconocido"
        visitante = p.equipo_visitante.club.nombre if p.equipo_visitante and p.equipo_visitante.club else "Desconocido"
        key = f"{local} vs {visitante}"

        if key not in cruces:
            cruces[key] = {
                "local": local,
                "visitante": visitante,
                "id_quinta": None,
                "id_sexta": None,
                "id_septima": None
            }

        cat = p.categoria.lower()
        if cat == "quinta":
            cruces[key]["id_quinta"] = p.id
        elif cat == "sexta":
            cruces[key]["id_sexta"] = p.id
        elif cat == "septima":
            cruces[key]["id_septima"] = p.id

    respuesta = []
    for c in cruces.values():
        ids = [c["id_quinta"], c["id_sexta"], c["id_septima"]]
        # Buscar si hay al menos un partido no jugado en este cruce
        partidos_cruce = [pid for pid in ids if pid]
        partidos_objs = Partido.query.filter(Partido.id.in_(partidos_cruce)).all() if partidos_cruce else []
        pendientes = [p for p in partidos_objs if not p.jugado]
        if pendientes:
            # Solo mostrar cruces con al menos un partido pendiente
            id_repr = None
            # Elegir como id el primer partido pendiente
            for cat in ["id_quinta", "id_sexta", "id_septima"]:
                if c[cat] and any(p.id == c[cat] and not p.jugado for p in partidos_objs):
                    id_repr = c[cat]
                    break
            if not id_repr:
                id_repr = pendientes[0].id
            respuesta.append({
                "id": id_repr,
                "local": c["local"],
                "visitante": c["visitante"],
                "id_quinta": c["id_quinta"],
                "id_sexta": c["id_sexta"],
                "id_septima": c["id_septima"]
            })

    return jsonify(respuesta)


# ====================================================
# INFO CRUCE
# ====================================================
@views.route("/api/info_cruce_inferiores/<int:id_representativo>")
@admin_required
def info_cruce_inferiores(id_representativo):
    p = Partido.query.get_or_404(id_representativo)
    # Buscar todos los partidos de esa jornada y esos clubes para las 3 categorías
    partidos = Partido.query.filter(
        Partido.jornada == p.jornada,
        Partido.equipo_local.has(club_id=p.equipo_local.club.id),
        Partido.equipo_visitante.has(club_id=p.equipo_visitante.club.id),
        db.func.lower(Partido.categoria).in_(["quinta", "sexta", "septima"])
    ).all()

    info = {
        "jornada": p.jornada,
        "local_id": p.equipo_local.club.id if p.equipo_local and p.equipo_local.club else None,
        "visitante_id": p.equipo_visitante.club.id if p.equipo_visitante and p.equipo_visitante.club else None,
        "local_nombre": p.equipo_local.club.nombre if p.equipo_local and p.equipo_local.club else "Desconocido",
        "visitante_nombre": p.equipo_visitante.club.nombre if p.equipo_visitante and p.equipo_visitante.club else "Desconocido"
    }
    for partido in partidos:
        cat = partido.categoria.lower()
        info[cat] = {
            "id": partido.id,
            "jugado": partido.jugado,
            "local": partido.equipo_local.id if partido.equipo_local else None,
            "visitante": partido.equipo_visitante.id if partido.equipo_visitante else None
        }
    return jsonify(info)


# ====================================================
# PARTIDOS DEL CRUCE
# ====================================================
@views.route('/get_partidos_cruce_inferiores', methods=['POST'])
@admin_required
def get_partidos_cruce_inferiores():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"success": False, "message": "Datos inválidos."}), 400
    try:
        jornada = _entero_positivo(data.get("jornada"), JORNADA_MAX)
        local_club_id = _entero_positivo(data.get("local"))
        visitante_club_id = _entero_positivo(data.get("visitante"))
    except ValueError:
        return jsonify({"success": False, "message": "Jornada o clubes inválidos."}), 400
    categorias = ["quinta", "sexta", "septima"]

    try:
        partidos = Partido.query.filter(
            Partido.jornada == jornada,
            Partido.equipo_local.has(club_id=local_club_id),
            Partido.equipo_visitante.has(club_id=visitante_club_id),
            db.func.lower(Partido.categoria).in_(categorias),
            Partido.jugado == False  # 🔥 Solo traer partidos NO jugados (no cargados)
        ).all()

        respuesta = {}

        for p in partidos:
            categoria = p.categoria.lower()

            jugadores_local = [
                {"id": je.jugador.numero_carnet,
                 "nombre": f"{je.jugador.nombre} {je.jugador.apellido}"}
                for je in JugadorEquipo.query.filter_by(equipo_id=p.equipo_local_id).all()
            ]

            jugadores_visitante = [
                {"id": je.jugador.numero_carnet,
                 "nombre": f"{je.jugador.nombre} {je.jugador.apellido}"}
                for je in JugadorEquipo.query.filter_by(equipo_id=p.equipo_visitante_id).all()
            ]

            respuesta[categoria.capitalize()] = {
                "partido_id": p.id,
                "id_equipo_local": p.equipo_local_id,
                "id_equipo_visitante": p.equipo_visitante_id,
                "equipo_local": p.equipo_local.club.nombre if p.equipo_local and p.equipo_local.club else "Desconocido",
                "equipo_visitante": p.equipo_visitante.club.nombre if p.equipo_visitante and p.equipo_visitante.club else "Desconocido",
                "jugadores_local": jugadores_local,
                "jugadores_visitante": jugadores_visitante,
                "goles_local": p.goles_local,
                "goles_visitante": p.goles_visitante
            }

        return jsonify(respuesta)

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error en get_partidos_cruce_inferiores")
        return jsonify({"success": False, "message": "Error interno"}), 500


# ====================================================
# CRUCES PENDIENTES
# ====================================================
@views.route("/api/cruces_pendientes/<int:jornada>")
@admin_required
def cruces_pendientes(jornada):
    torneo_nombre = request.args.get("torneo", "Apertura")
    categorias = ["quinta", "sexta", "septima"]

    partidos = (
        Partido.query
        .join(Torneo)
        .filter(
            Partido.jornada == jornada,
            Partido.jugado == False,
            Torneo.nombre == torneo_nombre,
            db.func.lower(Partido.categoria).in_(categorias)
        )
        .all()
    )

    print(f"Jornada {jornada} - Partidos pendientes:", [p.id for p in partidos])

    cruces = {}
    for p in partidos:
        key = tuple(sorted([
            p.equipo_local.club.nombre if p.equipo_local and p.equipo_local.club else "Desconocido",
            p.equipo_visitante.club.nombre if p.equipo_visitante and p.equipo_visitante.club else "Desconocido"
        ]))

        if key not in cruces:
            cruces[key] = {
                "id": p.id,
                "texto": f"{key[0]} vs {key[1]}"
            }

    return jsonify(list(cruces.values()))


def fase_requiere_ganador(partido):
    if not partido.fase:
        return False

    fases_decisivas = ["Semifinal", "Final", "Finalísima"]
    return partido.fase.nombre in fases_decisivas

@views.route("/api/global_cruce/<int:cruce_id>/<categoria>")
@admin_required
def global_cruce(cruce_id, categoria):

    try:

        partidos = Partido.query.filter_by(cruce_id=cruce_id).all()

        if len(partidos) < 2:
            return jsonify({
                "success": True,
                "global_empate": False
            })

        ida = partidos[0]
        vuelta = partidos[1]

        goles_ida_local = ida.goles_local or 0
        goles_ida_visita = ida.goles_visitante or 0

        goles_vuelta_local = vuelta.goles_local or 0
        goles_vuelta_visita = vuelta.goles_visitante or 0

        global_a = goles_ida_local + goles_vuelta_visita
        global_b = goles_ida_visita + goles_vuelta_local

        empate = global_a == global_b

        return jsonify({
            "success": True,
            "global_empate": empate,
            "global_a": global_a,
            "global_b": global_b
        })

    except Exception as e:

        print("ERROR global_cruce:", e)

        return jsonify({
            "success": False
        })

# ====================================================
# GUARDAR ESTADÍSTICAS INFERIORES
# ====================================================
@views.route('/api/guardar_inferiores', methods=['POST'])
@admin_required
def guardar_inferiores():

    data, error = _sanear_payload_estadisticas(request.get_json(silent=True), tarjetas_como_dict=True)
    if error:
        return jsonify(success=False, message=error), 400
    if data["penales"] and not isinstance(data["penales"], dict):
        return jsonify(success=False, message="penales inválido."), 400

    try:

        # =====================================================
        # DATOS BÁSICOS
        # =====================================================
        partido_id = data["partido_id"]
        goles_local = data["goles_local"]
        goles_visitante = data["goles_visitante"]
        penales = data["penales"]

        goleadores_local = data.get("goleadores_local", [])
        goleadores_visitante = data.get("goleadores_visitante", [])

        amarillas_local = data.get("amarillas_local", [])
        rojas_local = data.get("rojas_local", [])
        amarillas_visitante = data.get("amarillas_visitante", [])
        rojas_visitante = data.get("rojas_visitante", [])

        # =====================================================
        # HELPERS
        # =====================================================
        def validar_tarjetas(datos, label=""):
            if not datos:
                return
            if isinstance(datos, list):
                for item in datos:
                    if not item or item in ("", "0", 0):
                        raise Exception(f"Tarjeta sin jugador seleccionado ({label})")
            elif isinstance(datos, dict):
                for jugador_id in datos.keys():
                    if not jugador_id or jugador_id in ("", "0", 0):
                        raise Exception(f"Tarjeta sin jugador seleccionado ({label})")

        def normalizar_tarjetas(datos):
            resultado = {}
            if isinstance(datos, dict):
                for k, v in datos.items():
                    resultado[str(k)] = int(v)
            elif isinstance(datos, list):
                for item in datos:
                    if isinstance(item, int):
                        resultado[str(item)] = resultado.get(str(item), 0) + 1
            return resultado

        # =====================================================
        # VALIDACIONES TARJETAS
        # =====================================================
        validar_tarjetas(amarillas_local, "amarillas local")
        validar_tarjetas(rojas_local, "rojas local")
        validar_tarjetas(amarillas_visitante, "amarillas visitante")
        validar_tarjetas(rojas_visitante, "rojas visitante")

        amarillas_local = normalizar_tarjetas(amarillas_local)
        rojas_local = normalizar_tarjetas(rojas_local)
        amarillas_visitante = normalizar_tarjetas(amarillas_visitante)
        rojas_visitante = normalizar_tarjetas(rojas_visitante)

        # =====================================================
        # VALIDAR GOLES VS GOLEADORES
        # =====================================================
        total_gl = sum(int(j.get("goles", 0)) for j in goleadores_local)
        total_gv = sum(int(j.get("goles", 0)) for j in goleadores_visitante)

        if total_gl != goles_local:
            return jsonify(success=False, message="Los goles del local no coinciden"), 400

        if total_gv != goles_visitante:
            return jsonify(success=False, message="Los goles del visitante no coinciden"), 400

        # =====================================================
        # VALIDAR GOLEADORES DUPLICADOS
        # =====================================================
        for lado, lista in [("local", goleadores_local), ("visitante", goleadores_visitante)]:
            vistos = {}
            for item in lista:
                jid = item.get("jugador_id")
                if jid is None:
                    continue
                if jid in vistos:
                    j = Jugador.query.get(int(jid))
                    nombre = f"{j.nombre} {j.apellido}" if j else f"ID {jid}"
                    return jsonify(
                        success=False,
                        message=f"El jugador {nombre} ({lado}) aparece más de una vez en los goleadores. Cargá todos sus goles en una sola entrada."
                    ), 400
                vistos[jid] = True

        # =====================================================
        # VALIDAR TARJETAS DUPLICADAS / MIXTAS
        # =====================================================
        # Tras normalizar, el valor del dict es la cantidad de tarjetas por jugador
        for jid_str, cant in {**amarillas_local, **amarillas_visitante}.items():
            if cant > 1:
                j = Jugador.query.get(int(jid_str))
                nombre = f"{j.nombre} {j.apellido}" if j else f"ID {jid_str}"
                return jsonify(
                    success=False,
                    message=f"Un jugador no puede tener dos tarjetas amarillas en el mismo partido: {nombre}."
                ), 400

        for jid_str, cant in {**rojas_local, **rojas_visitante}.items():
            if cant > 1:
                j = Jugador.query.get(int(jid_str))
                nombre = f"{j.nombre} {j.apellido}" if j else f"ID {jid_str}"
                return jsonify(
                    success=False,
                    message=f"Un jugador no puede tener dos tarjetas rojas en el mismo partido: {nombre}."
                ), 400

        todos_amarillas = set(amarillas_local.keys()) | set(amarillas_visitante.keys())
        todos_rojas = set(rojas_local.keys()) | set(rojas_visitante.keys())
        conflictos = todos_amarillas & todos_rojas
        if conflictos:
            nombres = []
            for jid_str in conflictos:
                j = Jugador.query.get(int(jid_str))
                nombres.append(f"{j.nombre} {j.apellido}" if j else f"ID {jid_str}")
            return jsonify(
                success=False,
                message=f"Un jugador no puede tener amarilla y roja en el mismo partido: {', '.join(nombres)}."
            ), 400

        # =====================================================
        # PARTIDO
        # =====================================================
        partido = Partido.query.get_or_404(partido_id)

        if partido.jugado:
            return jsonify(
                success=False,
                message=f"Este partido ya fue cargado anteriormente con resultado "
                        f"{partido.goles_local} - {partido.goles_visitante}"
            ), 409

        empate = goles_local == goles_visitante

        fase_ida_vuelta = getattr(partido.fase, "ida_vuelta", False)
        jornada = partido.jornada

        # =====================================================
        # FASE IDA / VUELTA
        # =====================================================
        if fase_ida_vuelta:

            if jornada == 1:

                if penales:
                    return jsonify(
                        success=False,
                        message="No se permiten penales en el partido de ida"
                    ), 400

                partido.penales_local = None
                partido.penales_visitante = None
                partido.definido_por_penales = False

            elif jornada == 2:

                ida = Partido.query.filter_by(
                    fase_id=partido.fase_id,
                    categoria=partido.categoria,
                    jornada=1,
                    equipo_local_id=partido.equipo_visitante_id,
                    equipo_visitante_id=partido.equipo_local_id
                ).first()

                if not ida or not ida.jugado:
                    return jsonify(
                        success=False,
                        message="Primero debe cargarse el partido de ida antes de registrar la vuelta."
                    ), 400

                goles_ida_local = ida.goles_local or 0
                goles_ida_visita = ida.goles_visitante or 0

                global_local = goles_ida_local + goles_visitante
                global_visita = goles_ida_visita + goles_local

                global_empate = global_local == global_visita

                if global_empate:

                    if not penales:
                        return jsonify(
                            success=False,
                            message="El global está empatado. Debe definir por penales."
                        ), 400

                    pl = int(penales.get("local", 0))
                    pv = int(penales.get("visitante", 0))

                    if pl == pv:
                        return jsonify(
                            success=False,
                            message="Los penales no pueden terminar empatados"
                        ), 400

                    partido.penales_local = pl
                    partido.penales_visitante = pv
                    partido.definido_por_penales = True

                else:

                    if penales:
                        return jsonify(
                            success=False,
                            message="El global no está empatado. No corresponde penales."
                        ), 400

                    partido.penales_local = None
                    partido.penales_visitante = None
                    partido.definido_por_penales = False

        else:

            requiere_ganador = fase_requiere_ganador(partido)

            if requiere_ganador and empate:

                if penales is None:
                    return jsonify(
                        success=False,
                        message="Debe cargar penales para definir el partido"
                    ), 400

                pl = int(penales.get("local", 0))
                pv = int(penales.get("visitante", 0))

                if pl == pv:
                    return jsonify(
                        success=False,
                        message="Los penales no pueden empatar"
                    ), 400

                partido.penales_local = pl
                partido.penales_visitante = pv
                partido.definido_por_penales = True

            else:

                partido.penales_local = None
                partido.penales_visitante = None
                partido.definido_por_penales = False

        # =====================================================
        # GUARDAR RESULTADO
        # =====================================================
        partido.goles_local = goles_local
        partido.goles_visitante = goles_visitante
        partido.jugado = True

        # =====================================================
        # GUARDAR GOLEADORES
        # =====================================================
        for g in goleadores_local:
            jugador_id = int(g["jugador_id"])
            goles = int(g["goles"])

            est = EstadoJugadorPartido.query.filter_by(
                id_jugador=jugador_id,
                id_partido=partido.id
            ).first()

            if not est:
                est = EstadoJugadorPartido(
                    id_jugador=jugador_id,
                    id_partido=partido.id
                )
                db.session.add(est)

            est.cant_goles = goles

        for g in goleadores_visitante:
            jugador_id = int(g["jugador_id"])
            goles = int(g["goles"])

            est = EstadoJugadorPartido.query.filter_by(
                id_jugador=jugador_id,
                id_partido=partido.id
            ).first()

            if not est:
                est = EstadoJugadorPartido(
                    id_jugador=jugador_id,
                    id_partido=partido.id
                )
                db.session.add(est)

            est.cant_goles = goles

        # =====================================================
        # GUARDAR TARJETAS
        # =====================================================
        def guardar_tarjetas(datos, campo):
            for jugador_id, cantidad in datos.items():

                est = EstadoJugadorPartido.query.filter_by(
                    id_jugador=int(jugador_id),
                    id_partido=partido.id
                ).first()

                if not est:
                    est = EstadoJugadorPartido(
                        id_jugador=int(jugador_id),
                        id_partido=partido.id
                    )
                    db.session.add(est)

                setattr(est, campo, cantidad)

        guardar_tarjetas(amarillas_local, "tarjetas_amarillas")
        guardar_tarjetas(amarillas_visitante, "tarjetas_amarillas")
        guardar_tarjetas(rojas_local, "tarjetas_rojas")
        guardar_tarjetas(rojas_visitante, "tarjetas_rojas")

        db.session.commit()

        # -------------------- CAPTURAS PARA REDES AL COMPLETAR LA JORNADA (INFERIORES) --------------------
        try:
            if partido.jornada and jornada_completa(partido.jornada, categoria="Inferiores"):
                try:
                    generar_capturas_jornada(bloque="inferiores", jornada=partido.jornada)
                except Exception as e:
                    print(f"⚠️ Error generando capturas para redes (inferiores): {e}")

                return jsonify(
                    success=True,
                    message=f"Jornada {partido.jornada} de Inferiores completa. Estadísticas actualizadas",
                    jornada_completa=True
                )
            return jsonify(success=True, message="Partido guardado correctamente", jornada_completa=False)
        except Exception:
            current_app.logger.exception("Error al verificar la jornada completa (inferiores)")
            return jsonify(success=True, message="Partido guardado correctamente", jornada_completa=False)

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error guardando estadísticas de inferiores")
        return jsonify(success=False, message="Error interno del servidor"), 500

# ====================================================
# FUNCIÓN: OBTENER GANADORES DE CUARTOS DE FINAL
# ====================================================
def obtener_ganadores_cuartos(torneo_id, categoria):
    """
    Calcula los ganadores de Cuartos de Final sumando ida y vuelta.
    En caso de empate, usa la tabla de posiciones como desempate.
    Retorna lista de 4 club_ids ganadores
    """
    try:
        categoria = categoria.lower().strip()
        
        print(f"\n🎯 === OBTENER GANADORES CUARTOS ===")
        print(f"   Torneo ID: {torneo_id}")
        print(f"   Categoría: {categoria}")
        
        # Obtener torneo para verificar
        torneo = Torneo.query.get(torneo_id)
        if torneo:
            print(f"   Torneo: {torneo.nombre} ({torneo.temporada.nombre})")
        
        # Obtener la fase de Cuartos
        fase_cuartos = Fase.query.filter_by(
            nombre="Cuartos",
            torneo_id=torneo_id
        ).first()
        
        if not fase_cuartos:
            print(f"❌ No existe fase de Cuartos para torneo_id={torneo_id}")
            print(f"   Fases disponibles para este torneo:")
            fases_torneo = Fase.query.filter_by(torneo_id=torneo_id).all()
            for f in fases_torneo:
                print(f"   - {f.nombre} (ID: {f.id})")
            return []
        
        print(f"✅ Fase de Cuartos encontrada: ID={fase_cuartos.id}")
        
        # Obtener todos los partidos de Cuartos (ida y vuelta)
        partidos = Partido.query.filter_by(
            fase_id=fase_cuartos.id,
            categoria=categoria,
            jugado=True
        ).all()
        
        print(f"📊 Partidos de Cuartos encontrados: {len(partidos)}")
        
        if not partidos:
            print("❌ No hay partidos jugados en Cuartos")
            print(f"   (Buscando en fase_id={fase_cuartos.id}, categoria={categoria}, jugado=True)")
            return []
        
        # Agrupar partidos por cruce (ida y vuelta)
        cruces = {}
        for partido in partidos:
            # Usar los club_ids para identificar el cruce
            club_local_id = partido.equipo_local.club_id
            club_visitante_id = partido.equipo_visitante.club_id
            
            print(f"   - Partido ID={partido.id}: {partido.equipo_local.club.nombre} vs {partido.equipo_visitante.club.nombre} ({partido.goles_local}-{partido.goles_visitante})")
            
            # Crear clave ordenada para el cruce
            clave_cruce = tuple(sorted([club_local_id, club_visitante_id]))
            
            if clave_cruce not in cruces:
                cruces[clave_cruce] = {
                    'club_a': clave_cruce[0],
                    'club_b': clave_cruce[1],
                    'goles_club_a': 0,
                    'goles_club_b': 0,
                    'partidos': []
                }
            
            # Sumar goles
            if club_local_id == clave_cruce[0]:
                cruces[clave_cruce]['goles_club_a'] += partido.goles_local
                cruces[clave_cruce]['goles_club_b'] += partido.goles_visitante
            else:
                cruces[clave_cruce]['goles_club_a'] += partido.goles_visitante
                cruces[clave_cruce]['goles_club_b'] += partido.goles_local
            
            cruces[clave_cruce]['partidos'].append(partido)
        
        print(f"📍 Cruces encontrados: {len(cruces)}")
        
        # Determinar ganadores
        ganadores_ids = []
        tabla_posiciones = recalcular_tabla_posiciones(categoria)
        tabla_map = {equipo['id_equipo']: idx for idx, equipo in enumerate(tabla_posiciones)}
        
        for clave_cruce, datos_cruce in cruces.items():
            club_a = datos_cruce['club_a']
            club_b = datos_cruce['club_b']
            goles_a = datos_cruce['goles_club_a']
            goles_b = datos_cruce['goles_club_b']
            
            print(f"🔄 Cruce: {club_a} ({goles_a}) vs {club_b} ({goles_b})")
            
            if goles_a > goles_b:
                ganador = club_a
                print(f"   ✅ Ganador: {club_a}")
            elif goles_b > goles_a:
                ganador = club_b
                print(f"   ✅ Ganador: {club_b}")
            else:
                # EMPATE: usar tabla de posiciones
                # Obtener equipos para buscar en la tabla
                equipo_a = Equipo.query.filter_by(
                    club_id=club_a,
                    categoria=categoria
                ).first()
                equipo_b = Equipo.query.filter_by(
                    club_id=club_b,
                    categoria=categoria
                ).first()
                
                posicion_a = tabla_map.get(equipo_a.id, float('inf')) if equipo_a else float('inf')
                posicion_b = tabla_map.get(equipo_b.id, float('inf')) if equipo_b else float('inf')
                
                ganador = club_a if posicion_a < posicion_b else club_b
                print(f"   ⚽ Empate {goles_a}-{goles_b}. Desempate por tabla: Posición A={posicion_a}, Posición B={posicion_b}. Ganador: {ganador}")
            
            ganadores_ids.append(ganador)
        
        print(f"🏆 Ganadores finales: {ganadores_ids}")
        return ganadores_ids
    
    except Exception as e:
        print(f"❌ ERROR en obtener_ganadores_cuartos: {str(e)}")
        return []


@views.route("/api/playoff/clubes_clasificados", methods=["GET"])
@admin_required
def clubes_clasificados():
    
    from app.utils.playoff_utils import obtener_ganador_partido
    """
    Retorna los clubes clasificados para una fase específica.
    Acepta:
    - torneo_id: ID del torneo
    - nombre_fase: Nombre de la fase (Cuartos, Semifinal, Final, Finalísima)
    - categoria: Categoría (primera, reserva, etc)
    
    ✅ Busca automáticamente la fase correcta según el torneo y nombre
    """
    try:
        torneo_id = request.args.get("torneo_id", type=int)
        nombre_fase = request.args.get("nombre_fase", type=str)  # Cambié de fase_id a nombre_fase
        categoria = request.args.get("categoria", type=str, default="primera")
        
        print(f"\n🔍 === CLUBES_CLASIFICADOS ===")
        print(f"   torneo_id={torneo_id}, nombre_fase={nombre_fase}, categoria={categoria}")
        
        if not torneo_id or not nombre_fase or not categoria:
            return jsonify(success=False, message="Faltan parámetros (torneo_id, nombre_fase, categoria)"), 400
        
        categoria = categoria.lower().strip()
        nombre_fase = nombre_fase.strip()
        
        # Obtener torneo
        torneo = Torneo.query.get(torneo_id)
        if not torneo:
            print(f"❌ Torneo inexistente: torneo_id={torneo_id}")
            return jsonify(success=False, message="Torneo inexistente"), 404
        
        # Buscar la fase CORRECTA automáticamente usando torneo_id + nombre_fase
        fase = Fase.query.filter_by(
            torneo_id=torneo_id,
            nombre=nombre_fase
        ).first()
        
        if not fase:
            print(f"❌ Fase inexistente")
            print(f"   Buscando: torneo_id={torneo_id}, nombre={nombre_fase}")
            print(f"   Fases disponibles en {torneo.nombre} ({torneo.temporada.nombre}):")
            fases_disponibles = Fase.query.filter_by(torneo_id=torneo_id).all()
            for f in fases_disponibles:
                print(f"      → {f.nombre} (ID={f.id})")
            return jsonify(success=False, message=f"La fase {nombre_fase} no existe para el torneo {torneo.nombre}"), 404
        
        print(f"✅ Torneo: {torneo.nombre} ({torneo.temporada.nombre})")
        print(f"✅ Fase: {fase.nombre} (ID={fase.id}) ← BÚSQUEDA AUTOMÁTICA")
        
        fases_ordenadas = list(FORMATO.FASES_PLAYOFF)
        
        # ============== OBTENER CLUBES DISPONIBLES ==============
        if fase.nombre == "Cuartos":
            # Los primeros 8 de la tabla de posiciones
            tabla = recalcular_tabla_posiciones(categoria)
            print(f"📊 Tabla de posiciones para '{categoria}': {len(tabla)} equipos")
            
            if tabla:
                equipo_ids = [t['id_equipo'] for t in tabla[:8]]
            else:
                # Si no hay tabla, tomar los primeros 8 equipos
                equipos_categoria = Equipo.query.filter(
                    func.lower(Equipo.categoria) == categoria
                ).limit(8).all()
                equipo_ids = [e.id for e in equipos_categoria]
            
            if equipo_ids:
                equipos = Equipo.query.filter(Equipo.id.in_(equipo_ids)).all()
                clubes_ids = [e.club_id for e in equipos]
            else:
                clubes_ids = []
        else:
            # Para fases posteriores, obtener clubes de la fase anterior
            print(f"📍 Fase: {fase.nombre} - Buscando ganadores de la fase anterior")
            idx = fases_ordenadas.index(fase.nombre)
            nombre_fase_anterior = fases_ordenadas[idx-1]
            print(f"   Buscando fase anterior: {nombre_fase_anterior}")
            
            # Buscar la fase anterior del MISMO torneo
            fase_anterior = Fase.query.filter_by(
                nombre=nombre_fase_anterior, 
                torneo_id=torneo.id
            ).first()
            
            if not fase_anterior:
                print(f"❌ No existe fase {nombre_fase_anterior} para este torneo")
                print(f"   Fases disponibles en este torneo:")
                fases_disponibles = Fase.query.filter_by(torneo_id=torneo.id).all()
                for f in fases_disponibles:
                    print(f"   - {f.nombre} (ID={f.id})")
                return jsonify(success=False, message="No existe fase anterior"), 400
            
            print(f"✅ Fase anterior encontrada: {fase_anterior.nombre} (ID={fase_anterior.id})")
            
            # Obtener partidos de la fase anterior
            partidos_fase_anterior = Partido.query.filter_by(
                fase_id=fase_anterior.id,
                categoria=categoria
            ).all()
            
            print(f"📋 Partidos en fase anterior: {len(partidos_fase_anterior)}")
            
            # LÓGICA DE GANADORES:
            clubes_ids = set()
            hay_resultados = any(p.jugado for p in partidos_fase_anterior)
            
            if hay_resultados:
                # 🏆 ESPECIAL: Si es Semifinal y fase anterior es Cuartos (ida/vuelta), usar función especial
                if fase.nombre == "Semifinal" and fase_anterior.nombre == "Cuartos" and fase_anterior.ida_vuelta:
                    print("🎯 SEMIFINAL: Calculando ganadores de Cuartos (ida/vuelta) con desempate por tabla")
                    ganadores = obtener_ganadores_cuartos(torneo_id, categoria)
                    clubes_ids = set(ganadores)
                else:
                    
                    print("🏆 Calculando ganadores usando lógica playoff")

                    for partido in partidos_fase_anterior:
                        if not partido.jugado:
                            continue

                        ganador = obtener_ganador_partido(partido)

                        if ganador:
                            clubes_ids.add(ganador.club_id)
                print(f"✅ Con resultados. Ganadores: {clubes_ids}")
            else:
                # Sin resultados, traer todos los clubes que participan
                for partido in partidos_fase_anterior:
                    clubes_ids.add(partido.equipo_local.club_id)
                    clubes_ids.add(partido.equipo_visitante.club_id)
                print(f"📦 Sin resultados. Clubes participantes: {clubes_ids}")
            
            clubes_ids = list(clubes_ids)
        
        # ============== EXCLUIR CLUBES YA USADOS EN ESTA FASE ==============
        # Obtener todos los clubes que ya tienen partidos cargados en esta fase
        partidos_en_fase = Partido.query.filter_by(
            fase_id=fase.id,
            categoria=categoria
        ).all()
        
        clubes_usados = set()
        for partido in partidos_en_fase:
            clubes_usados.add(partido.equipo_local.club_id)
            clubes_usados.add(partido.equipo_visitante.club_id)
        
        print(f"🚫 Clubes ya usados en esta fase: {clubes_usados}")
        
        # Filtrar clubes disponibles
        clubes_ids = [cid for cid in clubes_ids if cid not in clubes_usados]
        print(f"✅ Clubes disponibles finales: {clubes_ids}")
        
        if not clubes_ids:
            print(f"❌ No hay clubes disponibles")
            return jsonify(success=True, clubes=[])
        
        # Obtener información de los clubes
        clubes = Club.query.filter(Club.id.in_(clubes_ids)).order_by(Club.nombre).all()
        print(f"🏆 Clubes encontrados en BD: {len(clubes)} - {[c.nombre for c in clubes]}")
        
        resultado = [
            {
                "id": club.id,
                "nombre": club.nombre
            }
            for club in clubes
        ]
        
        return jsonify(success=True, clubes=resultado)
    
    except Exception as e:
        print("❌ ERROR clubes_clasificados:", e)
        import traceback
        traceback.print_exc()
        return jsonify(success=False, message="Error interno del servidor"), 500


#-----------------------------------------
# CARGAR PARTIDOS PLAYOFF
#-----------------------------------------
@views.route("/api/playoff/jornadas_disponibles", methods=["GET"])
@admin_required
def jornadas_disponibles():
    torneo_id = request.args.get("torneo_id", type=int)
    fase_id = request.args.get("fase_id", type=int)
    categoria = request.args.get("categoria", type=str)

    if not torneo_id or not fase_id or not categoria:
        return jsonify({"success": False, "message": "Faltan parámetros"}), 400

    # Obtener jornadas ya cargadas para esta combinación
    partidos = Partido.query.filter_by(
        torneo_id=torneo_id,
        fase_id=fase_id,
        categoria=categoria.lower()
    ).all()

    jornadas_existentes = [p.jornada for p in partidos]
    
    # Consultar si la fase es ida y vuelta
    fase = Fase.query.get(fase_id)
    if not fase:
        return jsonify({"success": False, "message": "Fase inexistente"}), 404

    opciones = []
    if fase.ida_vuelta:
        if 1 not in jornadas_existentes:
            opciones.append({"valor": 1, "label": "Ida"})
        if 2 not in jornadas_existentes:
            opciones.append({"valor": 2, "label": "Vuelta"})
    else:
        if 1 not in jornadas_existentes:
            opciones.append({"valor": 1, "label": "Único"})

    return jsonify({"success": True, "opciones": opciones})


@views.route("/api/playoff/crear_partido", methods=["POST"])
@admin_required
def crear_partido_playoff():
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not data:
            return jsonify(success=False, message="JSON inválido"), 400

        # ============== CAMPOS OBLIGATORIOS ==============
        required = ["torneo_id","categoria","club_local_id","club_visitante_id"]
        for campo in required:
            if not data.get(campo):
                return jsonify(success=False, message=f"Falta el campo obligatorio: {campo}"), 400

        # ============== TIPOS Y RANGOS ==============
        try:
            data["torneo_id"] = _entero_positivo(data["torneo_id"])
            data["club_local_id"] = _entero_positivo(data["club_local_id"])
            data["club_visitante_id"] = _entero_positivo(data["club_visitante_id"])
            if data.get("fase_id"):
                data["fase_id"] = _entero_positivo(data["fase_id"])
            data["jornada"] = _entero_positivo(data.get("jornada") or 1, 2)
        except ValueError:
            return jsonify(success=False, message="Torneo, fase, clubes o jornada inválidos"), 400
        if not isinstance(data["categoria"], str) or not isinstance(data.get("fase_nombre") or "", str):
            return jsonify(success=False, message="Categoría o fase inválidas"), 400
        if data.get("ida_vuelta") is not None and not isinstance(data["ida_vuelta"], (bool, str)):
            return jsonify(success=False, message="ida_vuelta inválido"), 400
        for campo_fecha in ("fecha_partido", "hora_partido"):
            if data.get(campo_fecha) is not None and not isinstance(data[campo_fecha], str):
                return jsonify(success=False, message=f"{campo_fecha} inválido"), 400

        # ============== NORMALIZAR CATEGORÍA ==============
        categoria = data["categoria"].lower().strip()
        categorias_validas = ("primera", "reserva", "quinta", "sexta", "septima")
        if categoria not in categorias_validas:
            return jsonify(success=False, message=f"Categoría inválida. Válidas: {', '.join(categorias_validas)}"), 400

        if data["club_local_id"] == data["club_visitante_id"]:
            return jsonify(success=False, message="El club local y visitante no pueden ser el mismo"), 400

        # ============== TORNEO Y FASE ==============
        torneo = Torneo.query.get(data["torneo_id"])
        if not torneo:
            return jsonify(success=False, message="Torneo inexistente"), 404
        # Validar que el torneo pertenezca a la temporada activa
        temporada_activa = Temporada.query.filter_by(activa=True).first()
        if not temporada_activa or torneo.temporada_id != temporada_activa.id:
            return jsonify(success=False, message="El torneo no pertenece a la temporada activa"), 400

        # Permitir que el frontend envíe fase_nombre o fase_id
        fase = None
        if "fase_nombre" in data and data["fase_nombre"]:
            # Buscar la fase correcta para el torneo y nombre
            fase = Fase.query.filter_by(torneo_id=torneo.id, nombre=data["fase_nombre"]).first()
            if not fase:
                return jsonify(success=False, message="No existe la fase seleccionada para este torneo"), 404
        elif "fase_id" in data and data["fase_id"]:
            fase = Fase.query.get(data["fase_id"])
            if not fase:
                return jsonify(success=False, message="Fase inexistente"), 404
            if fase.torneo_id != torneo.id:
                # Buscar la fase correcta por nombre y torneo
                fase = Fase.query.filter_by(torneo_id=torneo.id, nombre=fase.nombre).first()
                if not fase:
                    return jsonify(success=False, message="La fase seleccionada no corresponde al torneo elegido"), 400
        else:
            return jsonify(success=False, message="Debe especificar fase_nombre o fase_id"), 400

        # ============== JORNADA ==============
        jornada = data["jornada"]

        # ============== DETERMINAR SI ES IDA Y VUELTA ==============
        # Si el frontend envía ida_vuelta, usamos ese valor; si no, usamos el de la fase
        ida_vuelta = data.get("ida_vuelta", fase.ida_vuelta)
        if isinstance(ida_vuelta, str):
            ida_vuelta = ida_vuelta.lower() == "true"
        
        if ida_vuelta and jornada not in (1,2):
            return jsonify(success=False, message="La fase ida/vuelta solo permite jornada 1 o 2"), 400
        if not ida_vuelta:
            jornada = 1

        # ============== CLUBES ==============
        club_local = Club.query.get(data["club_local_id"])
        club_visitante = Club.query.get(data["club_visitante_id"])
        if not club_local or not club_visitante:
            return jsonify(success=False, message="Club inexistente"), 404

        equipo_local = Equipo.query.filter(
            Equipo.club_id == club_local.id,
            func.lower(func.trim(Equipo.categoria)) == categoria
        ).first()
        equipo_visitante = Equipo.query.filter(
            Equipo.club_id == club_visitante.id,
            func.lower(func.trim(Equipo.categoria)) == categoria
        ).first()
        if not equipo_local or not equipo_visitante:
            return jsonify(success=False, message=f"Alguno de los clubes no tiene equipo cargado en la categoría {categoria.capitalize()}"), 400

        # ============== VALIDAR SECUENCIA DE FASES ==============
        # Cuartos NO necesita validación previa (puede cargarse sin jornadas regulares)
        # Semifinal, Final, Finalísima SÍ necesitan que la fase anterior esté cargada y completada
        fases_ordenadas = list(FORMATO.FASES_PLAYOFF)
        if fase.nombre in fases_ordenadas:
            idx = fases_ordenadas.index(fase.nombre)
            # Solo validar para fases posteriores a Cuartos
            if idx > 0:
                # Validar que haya partidos COMPLETADOS (jugado=True) en la fase anterior para la misma categoría
                fase_anterior = Fase.query.filter_by(nombre=fases_ordenadas[idx-1], torneo_id=torneo.id).first()
                if not fase_anterior:
                    return jsonify(success=False, message=f"No existe la fase anterior: {fases_ordenadas[idx-1]}"), 400
                
                # Contar partidos cargados en la fase anterior
                partidos_ant = Partido.query.filter_by(
                    fase_id=fase_anterior.id, 
                    categoria=categoria
                ).all()
                
                if len(partidos_ant) == 0:
                    return jsonify(success=False, message=f"No se pueden cargar partidos de {fase.nombre} antes de completar {fases_ordenadas[idx-1]}"), 400
                
                # Validar que TODOS los partidos de la fase anterior estén completados
                partidos_incompletos = [p for p in partidos_ant if not p.jugado]
                if partidos_incompletos:
                    return jsonify(success=False, message=f"No se pueden cargar partidos de {fase.nombre} mientras haya partidos incompletos de {fases_ordenadas[idx-1]}. Completa los {len(partidos_incompletos)} partido(s) pendiente(s)."), 400

        # ============== DUPLICADOS ==============
        existe = Partido.query.filter_by(
            torneo_id=torneo.id,
            fase_id=fase.id,
            categoria=categoria,
            equipo_local_id=equipo_local.id,
            equipo_visitante_id=equipo_visitante.id,
            jornada=jornada
        ).first()
        if existe:
            return jsonify(success=False, message="Este partido ya existe en esta fase"), 409

        # ============== FECHA Y HORA ==============
        fecha = None
        hora = None
        if data.get("fecha_partido"):
            try:
                fecha = datetime.strptime(data["fecha_partido"], "%Y-%m-%d").date()
            except ValueError:
                return jsonify(success=False, message="Formato de fecha inválido (YYYY-MM-DD)"), 400
        if data.get("hora_partido"):
            try:
                hora = datetime.strptime(data["hora_partido"], "%H:%M").time()
            except ValueError:
                return jsonify(success=False, message="Formato de hora inválido (HH:MM)"), 400

        # ============== CREAR PARTIDO(S) ==============
        partidos_creados = []

        if ida_vuelta:
            # Crear ida
            partido_ida = Partido(
                torneo_id=torneo.id,
                fase_id=fase.id,
                categoria=categoria,
                jornada=1,
                equipo_local_id=equipo_local.id,
                equipo_visitante_id=equipo_visitante.id,
                fecha_partido=fecha,
                hora_partido=hora,
                goles_local=0,
                goles_visitante=0,
                jugado=False
            )
            db.session.add(partido_ida)
            partidos_creados.append(partido_ida)

            # Crear vuelta (local y visitante invertidos)
            partido_vuelta = Partido(
                torneo_id=torneo.id,
                fase_id=fase.id,
                categoria=categoria,
                jornada=2,
                equipo_local_id=equipo_visitante.id,
                equipo_visitante_id=equipo_local.id,
                fecha_partido=fecha,
                hora_partido=hora,
                goles_local=0,
                goles_visitante=0,
                jugado=False
            )
            db.session.add(partido_vuelta)
            partidos_creados.append(partido_vuelta)
        else:
            # Partido único
            partido = Partido(
                torneo_id=torneo.id,
                fase_id=fase.id,
                categoria=categoria,
                jornada=1,
                equipo_local_id=equipo_local.id,
                equipo_visitante_id=equipo_visitante.id,
                fecha_partido=fecha,
                hora_partido=hora,
                goles_local=0,
                goles_visitante=0,
                jugado=False
            )
            db.session.add(partido)
            partidos_creados.append(partido)

        db.session.commit()

        partidos_msg = f"{len(partidos_creados)} partido(s)" if len(partidos_creados) > 1 else "Partido"
        return jsonify(success=True, message=f"{partidos_msg} creado(s) correctamente", ids=[p.id for p in partidos_creados])
    
    except Exception:
        current_app.logger.exception("Error en crear_partido_playoff")
        db.session.rollback()
        return jsonify(success=False, message="Error interno del servidor"), 500

# ===========================================
# VISTA HTML: CARGA DE PARTIDOS PLAYOFF
# ===========================================
@views.route("/crear_partido_playoff", methods=["GET"])
@admin_required
def vista_crear_partido_playoff():

    # =========================
    # TEMPORADA ACTIVA
    # =========================
    temporada_activa = Temporada.query.filter_by(activa=True).first()

    if not temporada_activa:
        flash("No hay temporada activa configurada", "danger")
        return redirect(url_for("views.index"))

    # =========================
    # SOLO TORNEOS DE TEMPORADA ACTIVA
    # =========================
    torneos = (
        Torneo.query
        .filter(
            Torneo.temporada_id == temporada_activa.id,
            Torneo.nombre.in_(["Apertura", "Clausura"])
        )
        .order_by(Torneo.nombre.asc())
        .all()
    )

    clubes = Club.query.filter(Club.activo.is_(True)).order_by(Club.nombre).all()
    categorias = ["Primera", "Reserva", "Quinta", "Sexta", "Septima"]

    # Traer fases únicas
    fases_list = (
        Fase.query
        .filter(Fase.nombre.in_(FORMATO.FASES_PLAYOFF))
        .order_by(Fase.orden)
        .all()
    )

    fases_nombres = []
    fases_vistas = set()
    for fase in fases_list:
        if fase.nombre not in fases_vistas:
            fases_nombres.append(fase.nombre)
            fases_vistas.add(fase.nombre)

    return render_template(
        "plantillasAdmin/cargar_partidos_playoff.html",
        temporada_activa=temporada_activa,
        torneos=torneos,
        fases=fases_nombres,
        clubes=clubes,
        categorias=categorias
    )


@views.route("/playoff/partidos", methods=["GET"])
@admin_required
def vista_partidos_playoff():
    torneos = Torneo.query.order_by(Torneo.id.desc()).all()
    
    fases_list = Fase.query.filter(Fase.nombre.in_(FORMATO.FASES_PLAYOFF)).order_by(Fase.orden).all()
    
    # Eliminar duplicados manteniendo el orden por nombre
    fases_dict = {}
    for fase in fases_list:
        if fase.nombre not in fases_dict:
            fases_dict[fase.nombre] = fase
    fases = list(fases_dict.values())

    # Traer todos los partidos de playoff
    partidos = (
        Partido.query
        .join(Fase)
        .join(Torneo, Partido.torneo_id == Torneo.id)
        .filter(Fase.nombre.in_(FORMATO.FASES_PLAYOFF))
        .order_by(Torneo.id.desc(), Fase.orden, Partido.jornada)
        .all()
    )

    return render_template(
        "plantillasAdmin/ver_partidos_playoff.html",
        torneos=torneos,
        fases=fases,
        partidos=partidos
    )

# VIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDEOVIDE

def _rol_video():
    """'administrador' / 'periodista' si el usuario puede gestionar videos, si no None."""
    rol = (current_user.rol or "").lower().strip()
    return rol if current_user.activo and rol in ("administrador", "periodista") else None


def _datos_video(form):
    """(titulo, descripcion, jornada) validados, o (None, mensaje_de_error)."""
    titulo = " ".join((form.get("titulo_video") or "").split())
    descripcion = (form.get("descripcion") or "").strip() or None
    jornada_raw = (form.get("jornada_jugada") or "").strip()
    if not titulo:
        return None, "El título es obligatorio."
    if len(titulo) > VIDEO_TITULO_MAX:
        return None, f"El título admite hasta {VIDEO_TITULO_MAX} caracteres."
    if descripcion and len(descripcion) > VIDEO_DESCRIPCION_MAX:
        return None, f"La descripción admite hasta {VIDEO_DESCRIPCION_MAX} caracteres."
    jornada = None
    if jornada_raw:
        try:
            jornada = _entero_positivo(jornada_raw, JORNADA_MAX)
        except ValueError:
            return None, f"La jornada debe ser un número entre 1 y {JORNADA_MAX}."
    return (titulo, descripcion, jornada), None


def _archivo_subido(form):
    """Valida el video (y la miniatura) que el navegador subió directo a R2.

    Devuelve ((clave, tamano, clave_poster), None) o (None, mensaje_de_error).
    """
    if not videos_r2.habilitado():
        return None, "La subida de videos no está habilitada en esta liga."
    clave = (form.get("clave_archivo") or "").strip()
    poster = (form.get("clave_poster") or "").strip() or None
    if not videos_r2.clave_valida(clave) or clave.endswith(".jpg"):
        return None, "No se recibió el video. Volvé a intentar la subida."
    if poster and (not videos_r2.clave_valida(poster) or not poster.endswith(".jpg")):
        poster = None
    tamano = videos_r2.tamano_objeto(clave)
    if tamano is None:
        return None, "El video no llegó completo. Volvé a intentar la subida."
    if tamano > videos_r2.max_bytes():
        videos_r2.borrar(clave)
        return None, f"El video supera el máximo de {videos_r2.max_bytes() // (1024 * 1024)} MB."
    if Video.query.filter_by(url=videos_r2.url_publica(clave)).first():
        return None, "Ese archivo ya está publicado."
    if poster and (videos_r2.tamano_objeto(poster) or 0) > videos_r2.POSTER_MAX_BYTES:
        videos_r2.borrar(poster)
        poster = None
    return (clave, tamano, poster), None


def _datos_formulario_video(**extra):
    contexto = dict(usuario=current_user, r2_habilitado=videos_r2.habilitado(),
                    max_mb=videos_r2.max_bytes() // (1024 * 1024), max_seg=videos_r2.max_segundos(),
                    mis_videos=_videos_gestionables())
    contexto.update(extra)
    return contexto


def _videos_gestionables():
    """Admin: todos los videos. Periodista: solo los suyos."""
    try:
        q = Video.query.order_by(Video.fecha_subida.desc())
        if _rol_video() != "administrador":
            q = q.filter(Video.id_autor == current_user.id_usuario)
        return q.all()
    except Exception:
        # Si la base falla, el formulario igual debe mostrarse con su mensaje de error.
        db.session.rollback()
        current_app.logger.exception("No se pudo listar los videos")
        return []


@views.route('/cargar_video', methods=['GET', 'POST'])
@login_required
def cargar_video():
    if not _rol_video():
        flash("Acceso denegado.", "danger")
        return redirect(url_for("views.index"))

    def _formulario(mensaje):
        # Si el navegador ya subió archivos a R2 y el alta falla, no los dejamos huérfanos.
        for campo in ("clave_archivo", "clave_poster"):
            videos_r2.borrar((request.form.get(campo) or "").strip())
        flash(mensaje, "danger")
        return render_template("plantillasAdmin/cargar_video.html",
                               **_datos_formulario_video(form_data=request.form))

    if request.method == "POST":
        datos, error = _datos_video(request.form)
        if error:
            return _formulario(error)
        titulo, descripcion, jornada_jugada = datos

        es_archivo = request.form.get("tipo") == "archivo"
        poster_url = tamano = None
        if es_archivo:
            archivo, error = _archivo_subido(request.form)
            if error:
                return _formulario(error)
            clave, tamano, clave_poster = archivo
            url_video = videos_r2.url_publica(clave)
            poster_url = videos_r2.url_publica(clave_poster) if clave_poster else None
        else:
            url_video = url_canonica((request.form.get("url") or "").strip())
            if not url_video:
                return _formulario("Ingresá un enlace de YouTube válido (youtube.com/watch?v=..., youtu.be/...).")

        try:
            db.session.add(Video(
                titulo_video=titulo,
                url=url_video,
                tipo="archivo" if es_archivo else "youtube",
                poster_url=poster_url,
                tamano_bytes=tamano,
                descripcion=descripcion,
                jornada_jugada=jornada_jugada,
                id_autor=current_user.id_usuario,
            ))
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Error al guardar el video")
            return _formulario("No se pudo guardar el video. Intentá de nuevo.")

        flash("🎥 Video cargado correctamente.", "success")
        return redirect(url_for("views.cargar_video"))

    return render_template("plantillasAdmin/cargar_video.html", **_datos_formulario_video(form_data={}))


@views.route('/video/firmar', methods=['POST'])
@login_required
def firmar_subida_video():
    """Firma una URL de subida directa a R2 (el archivo no pasa por la app).

    CSRF: lo valida CSRFProtect (cabecera X-CSRFToken desde el formulario).
    """
    if not _rol_video():
        return jsonify(error="Acceso denegado."), 403
    datos = request.get_json(silent=True) or {}
    try:
        url, clave, cabeceras = videos_r2.firmar_subida(
            datos.get("tipo_mime"), datos.get("tamano"), poster=bool(datos.get("poster")))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        current_app.logger.exception("Error al firmar la subida del video")
        return jsonify(error="No se pudo preparar la subida. Intentá de nuevo."), 500
    return jsonify(url=url, clave=clave, cabeceras=cabeceras)


def _video_gestionable_o_404(id_video):
    video = db.session.get(Video, id_video)
    if video is None or not _rol_video():
        abort(404)
    if _rol_video() != "administrador" and video.id_autor != current_user.id_usuario:
        abort(404)
    return video


@views.route('/editar_video/<int:id_video>', methods=['GET', 'POST'])
@login_required
def editar_video(id_video):
    if not _rol_video():
        flash("Acceso denegado.", "danger")
        return redirect(url_for("views.index"))
    video = _video_gestionable_o_404(id_video)

    if request.method == "POST":
        datos, error = _datos_video(request.form)
        url_video = video.url
        if not error and video.tipo != "archivo":
            url_video = url_canonica((request.form.get("url") or "").strip())
            if not url_video:
                error = "Ingresá un enlace de YouTube válido (youtube.com/watch?v=..., youtu.be/...)."
        if error:
            flash(error, "danger")
            return render_template("plantillasAdmin/editar_video.html", usuario=current_user,
                                   video=video, form_data=request.form)
        video.titulo_video, video.descripcion, video.jornada_jugada = datos
        video.url = url_video
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Error al editar el video")
            flash("No se pudo guardar el video. Intentá de nuevo.", "danger")
            return render_template("plantillasAdmin/editar_video.html", usuario=current_user,
                                   video=video, form_data=request.form)
        flash("Video actualizado.", "success")
        return redirect(url_for("views.cargar_video"))

    return render_template("plantillasAdmin/editar_video.html", usuario=current_user,
                           video=video, form_data={})


@views.route('/eliminar_video/<int:id_video>', methods=['POST'])
@login_required
def eliminar_video(id_video):
    if not _rol_video():
        flash("Acceso denegado.", "danger")
        return redirect(url_for("views.index"))
    video = _video_gestionable_o_404(id_video)
    claves = [videos_r2.clave_de_url(video.url), videos_r2.clave_de_url(video.poster_url or "")]
    try:
        db.session.delete(video)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al eliminar el video")
        flash("No se pudo eliminar el video. Intentá de nuevo.", "danger")
        return redirect(url_for("views.cargar_video"))
    for clave in claves:
        videos_r2.borrar(clave)
    flash("Video eliminado.", "success")
    return redirect(url_for("views.cargar_video"))


VIDEO_TITULO_MAX = 300
VIDEO_DESCRIPCION_MAX = 5000


#-----------------------------------------
# NOTICIAS - CARGAR NOTICIAS CON IMAGENES
#-----------------------------------------

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


NOTICIA_TITULO_MAX = 300
NOTICIA_CATEGORIA_MAX = 100
NOTICIA_CONTENIDO_MAX = 50_000
NOTICIA_IMAGEN_MAX_BYTES = 5 * 1024 * 1024


def _slug_noticia_unico(titulo):
    """Slug a partir del título, único en la tabla (títulos repetidos o sin letras no chocan)."""
    base = slugify(titulo)[:170] or "noticia"
    slug, n = base, 1
    while Noticia.query.filter_by(slug=slug).first():
        n += 1
        slug = f"{base}-{n}"
    return slug


@views.route('/cargar_noticia', methods=['GET', 'POST'])
@login_required
def cargar_noticia():

    if not current_user.activo or (current_user.rol or "").lower().strip() not in ("administrador", "periodista"):
        flash("Acceso denegado.", "danger")
        return redirect(url_for("views.index"))

    def _formulario(mensaje=None, categoria="danger"):
        if mensaje:
            flash(mensaje, categoria)
        return render_template("plantillasAdmin/cargar_noticia.html", usuario=current_user,
                               form_data=request.form)

    if request.method == "POST":
        titulo = " ".join((request.form.get("titulo") or "").split())
        contenido = sanear_html(request.form.get("contenido") or "").strip()
        categoria = " ".join((request.form.get("categoria") or "").split()) or None

        if not titulo or not contenido:
            return _formulario("El título y el contenido son obligatorios.")
        if len(titulo) > NOTICIA_TITULO_MAX:
            return _formulario(f"El título admite hasta {NOTICIA_TITULO_MAX} caracteres.")
        if categoria and len(categoria) > NOTICIA_CATEGORIA_MAX:
            return _formulario(f"La categoría admite hasta {NOTICIA_CATEGORIA_MAX} caracteres.")
        if len(contenido) > NOTICIA_CONTENIDO_MAX:
            return _formulario(f"El contenido admite hasta {NOTICIA_CONTENIDO_MAX} caracteres.")

        file = request.files.get("imagen")
        error_imagen = _validar_escudo(file, "imagen", max_bytes=NOTICIA_IMAGEN_MAX_BYTES)
        if error_imagen:
            return _formulario(error_imagen)

        imagen_url = None
        if file and file.filename:
            imagen_url = _subir_escudo(file, carpeta="noticias")  # None en demo, False si falla
            if imagen_url is False:
                return _formulario("No se pudo subir la imagen. Intentá de nuevo.")

        try:
            noticia = Noticia(
                titulo=titulo,
                contenido=contenido,
                categoria=categoria,
                imagen_url=imagen_url,
                id_autor=current_user.id_usuario,
                slug=_slug_noticia_unico(titulo),
            )
            db.session.add(noticia)
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Error al guardar la noticia")
            return _formulario("No se pudo guardar la noticia. Intentá de nuevo.")

        flash("📰 Noticia cargada correctamente.", "success")
        return redirect(url_for("views.cargar_noticia"))

    return render_template("plantillasAdmin/cargar_noticia.html", usuario=current_user, form_data={})


@views.route('/noticia/<int:noticia_id>')
@cache_publico
def noticia_detalle(noticia_id):
    noticia = Noticia.query.get_or_404(noticia_id)
    return render_template('noticia_detalle.html', noticia=noticia)

#-----------------------------------------
# BOLETINES - CARGA DEL ADMIN (PDF + tabla de sanciones opcional)
#-----------------------------------------

def _subir_pdf_boletin(archivo, carpeta="boletines"):
    """Sube el PDF a Cloudinary y devuelve su URL (None en demo, False si falla).

    Va como `image`: Cloudinary entrega los PDF así y permite forzar la descarga (fl_attachment).
    El nombre en Cloudinary es aleatorio: no lo controla quien sube el archivo.
    """
    if LIGA.demo:
        return None
    try:
        resultado = cloudinary.uploader.upload(
            archivo, folder=f"{carpeta}/{LIGA.slug}", public_id=secrets.token_hex(16))
        return resultado.get("secure_url")
    except Exception:
        current_app.logger.exception("Falló la subida del boletín a Cloudinary")
        return False


def _borrar_pdf_boletin(url):
    """Borra el PDF de Cloudinary (si falla solo queda un archivo huérfano, no se corta nada)."""
    public_id = bol.public_id_de_url(url)
    if not public_id or LIGA.demo:
        return
    try:
        cloudinary.uploader.destroy(public_id, resource_type="image")
    except Exception:
        current_app.logger.exception("No se pudo borrar el PDF del boletín en Cloudinary")


def _filas_del_formulario(form):
    """Filas tal como las escribió la persona (para volver a mostrarlas si hay un error)."""
    columnas = {campo: form.getlist(f"s_{campo}") for campo, _, _, _ in bol.COLUMNAS}
    cantidad = max((len(v) for v in columnas.values()), default=0)
    return [{atributo: (columnas[campo][i] if i < len(columnas[campo]) else "")
             for campo, atributo, _, _ in bol.COLUMNAS} for i in range(cantidad)]


def _datos_boletin_form(form):
    """Lee y valida título, fecha, bloque y filas. Devuelve (datos, error)."""
    titulo = " ".join((form.get("titulo") or "").split())
    if not titulo:
        return None, "El nombre del boletín es obligatorio."
    if len(titulo) > bol.TITULO_MAX:
        return None, f"El nombre admite hasta {bol.TITULO_MAX} caracteres."
    fecha = bol.leer_fecha(form.get("fecha"))
    if fecha is None:
        return None, "Elegí una fecha válida."
    bloque = (form.get("bloque") or "").strip()
    if bloque not in bol.BLOQUES:
        return None, "Elegí si el boletín es de mayores, inferiores o ambos."
    filas, error = bol.leer_sanciones(form)
    if error:
        return None, error
    return {"titulo": titulo, "fecha": fecha, "bloque": bloque, "filas": filas}, None


def _render_boletin_admin(boletin=None, filas=None, form_data=None):
    return render_template(
        "plantillasAdmin/cargar_boletin.html", usuario=current_user, boletin=boletin,
        filas=filas or [], form_data=form_data or {}, bloques=bol.BLOQUES,
        hoy=dt.date.today().isoformat(), max_mb=bol.PDF_MAX_BYTES // (1024 * 1024),
        boletines=Boletin.query.order_by(Boletin.fecha.desc(), Boletin.id_boletin.desc()).all(),
    )


def _guardar_boletin(boletin, datos, url_pdf):
    """Aplica los datos al boletín (nuevo o existente) y reemplaza sus filas de sanciones."""
    boletin.titulo, boletin.fecha, boletin.bloque = datos["titulo"], datos["fecha"], datos["bloque"]
    if url_pdf:
        boletin.archivo_url = url_pdf
    boletin.sanciones = [BoletinSancion(orden=i, **fila) for i, fila in enumerate(datos["filas"])]


@views.route('/cargar_boletin', methods=['GET', 'POST'])
@admin_required
def cargar_boletin():
    if request.method == "GET":
        return _render_boletin_admin()

    def _error(mensaje):
        flash(mensaje, "danger")
        return _render_boletin_admin(filas=_filas_del_formulario(request.form), form_data=request.form)

    if LIGA.demo:
        flash("En la demo no se guardan boletines.", "info")
        return redirect(url_for("views.cargar_boletin"))
    datos, error = _datos_boletin_form(request.form)
    if error:
        return _error(error)
    archivo = request.files.get("archivo")
    error = bol.validar_pdf(archivo)
    if error:
        return _error(error)
    url_pdf = _subir_pdf_boletin(archivo)
    if not url_pdf:
        return _error("No se pudo subir el PDF. Intentá de nuevo.")
    try:
        boletin = Boletin(id_autor=current_user.id_usuario, archivo_url=url_pdf)
        _guardar_boletin(boletin, datos, url_pdf)
        db.session.add(boletin)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al guardar el boletín")
        _borrar_pdf_boletin(url_pdf)
        return _error("No se pudo guardar el boletín. Intentá de nuevo.")
    invalidar_cache()
    flash("Boletín publicado.", "success")
    return redirect(url_for("views.cargar_boletin"))


@views.route('/editar_boletin/<int:id_boletin>', methods=['GET', 'POST'])
@admin_required
def editar_boletin(id_boletin):
    boletin = db.session.get(Boletin, id_boletin)
    if boletin is None:
        abort(404)
    if request.method == "GET":
        filas = [{a: getattr(s, a) or "" for _, a, _, _ in bol.COLUMNAS} for s in boletin.sanciones]
        return _render_boletin_admin(boletin=boletin, filas=filas)

    def _error(mensaje):
        flash(mensaje, "danger")
        return _render_boletin_admin(boletin=boletin, filas=_filas_del_formulario(request.form),
                                     form_data=request.form)

    if LIGA.demo:
        flash("En la demo no se guardan boletines.", "info")
        return redirect(url_for("views.cargar_boletin"))
    datos, error = _datos_boletin_form(request.form)
    if error:
        return _error(error)
    archivo = request.files.get("archivo")
    error = bol.validar_pdf(archivo, obligatorio=False)
    if error:
        return _error(error)
    url_nueva = None
    if archivo and archivo.filename:
        url_nueva = _subir_pdf_boletin(archivo)
        if not url_nueva:
            return _error("No se pudo subir el PDF. Intentá de nuevo.")
    url_vieja = boletin.archivo_url
    try:
        _guardar_boletin(boletin, datos, url_nueva)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al editar el boletín")
        if url_nueva:
            _borrar_pdf_boletin(url_nueva)
        return _error("No se pudo guardar el boletín. Intentá de nuevo.")
    if url_nueva:
        _borrar_pdf_boletin(url_vieja)
    invalidar_cache()
    flash("Boletín actualizado.", "success")
    return redirect(url_for("views.cargar_boletin"))


@views.route('/eliminar_boletin/<int:id_boletin>', methods=['POST'])
@admin_required
def eliminar_boletin(id_boletin):
    boletin = db.session.get(Boletin, id_boletin)
    if boletin is None:
        abort(404)
    url = boletin.archivo_url
    try:
        db.session.delete(boletin)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al eliminar el boletín")
        flash("No se pudo eliminar el boletín. Intentá de nuevo.", "danger")
        return redirect(url_for("views.cargar_boletin"))
    _borrar_pdf_boletin(url)
    invalidar_cache()
    flash("Boletín eliminado.", "success")
    return redirect(url_for("views.cargar_boletin"))


#-----------------------------------------
# DESIGNACIONES ARBITRALES - CARGA DEL ADMIN (solo el PDF de la jornada)
#-----------------------------------------

def _datos_designacion_form(form):
    """Lee y valida título, fecha y bloque. Devuelve (datos, error)."""
    titulo = " ".join((form.get("titulo") or "").split())
    if not titulo:
        return None, "El nombre de la designación es obligatorio."
    if len(titulo) > bol.TITULO_MAX:
        return None, f"El nombre admite hasta {bol.TITULO_MAX} caracteres."
    fecha = bol.leer_fecha(form.get("fecha"))
    if fecha is None:
        return None, "Elegí una fecha válida."
    bloque = (form.get("bloque") or "").strip()
    if bloque not in bol.BLOQUES:
        return None, "Elegí si es de mayores, inferiores o ambos."
    return {"titulo": titulo, "fecha": fecha, "bloque": bloque}, None


def _render_designacion_admin(designacion=None, form_data=None):
    return render_template(
        "plantillasAdmin/cargar_designacion.html", usuario=current_user, designacion=designacion,
        form_data=form_data or {}, bloques=bol.BLOQUES, hoy=dt.date.today().isoformat(),
        max_mb=bol.PDF_MAX_BYTES // (1024 * 1024),
        designaciones=Designacion.query.order_by(
            Designacion.fecha.desc(), Designacion.id_designacion.desc()).all(),
    )


def _guardar_designacion(designacion, datos, url_pdf):
    designacion.titulo, designacion.fecha, designacion.bloque = datos["titulo"], datos["fecha"], datos["bloque"]
    if url_pdf:
        designacion.archivo_url = url_pdf


_FALTA_PDF_DESIGNACION = "Elegí el PDF de las designaciones."


@views.route('/cargar_designacion', methods=['GET', 'POST'])
@admin_required
def cargar_designacion():
    if request.method == "GET":
        return _render_designacion_admin()

    def _error(mensaje):
        flash(mensaje, "danger")
        return _render_designacion_admin(form_data=request.form)

    if LIGA.demo:
        flash("En la demo no se guardan designaciones.", "info")
        return redirect(url_for("views.cargar_designacion"))
    datos, error = _datos_designacion_form(request.form)
    if error:
        return _error(error)
    archivo = request.files.get("archivo")
    error = bol.validar_pdf(archivo, falta=_FALTA_PDF_DESIGNACION)
    if error:
        return _error(error)
    url_pdf = _subir_pdf_boletin(archivo, "designaciones")
    if not url_pdf:
        return _error("No se pudo subir el PDF. Intentá de nuevo.")
    try:
        designacion = Designacion(id_autor=current_user.id_usuario, archivo_url=url_pdf)
        _guardar_designacion(designacion, datos, url_pdf)
        db.session.add(designacion)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al guardar la designación")
        _borrar_pdf_boletin(url_pdf)
        return _error("No se pudo guardar la designación. Intentá de nuevo.")
    invalidar_cache()
    flash("Designaciones publicadas.", "success")
    return redirect(url_for("views.cargar_designacion"))


@views.route('/editar_designacion/<int:id_designacion>', methods=['GET', 'POST'])
@admin_required
def editar_designacion(id_designacion):
    designacion = db.session.get(Designacion, id_designacion)
    if designacion is None:
        abort(404)
    if request.method == "GET":
        return _render_designacion_admin(designacion=designacion)

    def _error(mensaje):
        flash(mensaje, "danger")
        return _render_designacion_admin(designacion=designacion, form_data=request.form)

    if LIGA.demo:
        flash("En la demo no se guardan designaciones.", "info")
        return redirect(url_for("views.cargar_designacion"))
    datos, error = _datos_designacion_form(request.form)
    if error:
        return _error(error)
    archivo = request.files.get("archivo")
    error = bol.validar_pdf(archivo, obligatorio=False)
    if error:
        return _error(error)
    url_nueva = None
    if archivo and archivo.filename:
        url_nueva = _subir_pdf_boletin(archivo, "designaciones")
        if not url_nueva:
            return _error("No se pudo subir el PDF. Intentá de nuevo.")
    url_vieja = designacion.archivo_url
    try:
        _guardar_designacion(designacion, datos, url_nueva)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al editar la designación")
        if url_nueva:
            _borrar_pdf_boletin(url_nueva)
        return _error("No se pudo guardar la designación. Intentá de nuevo.")
    if url_nueva:
        _borrar_pdf_boletin(url_vieja)
    invalidar_cache()
    flash("Designaciones actualizadas.", "success")
    return redirect(url_for("views.cargar_designacion"))


@views.route('/eliminar_designacion/<int:id_designacion>', methods=['POST'])
@admin_required
def eliminar_designacion(id_designacion):
    designacion = db.session.get(Designacion, id_designacion)
    if designacion is None:
        abort(404)
    url = designacion.archivo_url
    try:
        db.session.delete(designacion)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al eliminar la designación")
        flash("No se pudo eliminar. Intentá de nuevo.", "danger")
        return redirect(url_for("views.cargar_designacion"))
    _borrar_pdf_boletin(url)
    invalidar_cache()
    flash("Designaciones eliminadas.", "success")
    return redirect(url_for("views.cargar_designacion"))


@views.route('/boletin/importar_sanciones', methods=['POST'])
@admin_required
def importar_sanciones_boletin():
    """Lee una planilla (.xlsx, .csv o Google Sheets) y devuelve las filas para revisarlas en el
    formulario. No guarda nada: el boletín se publica recién con el botón del formulario.

    CSRF: lo valida CSRFProtect (cabecera X-CSRFToken desde el formulario).
    """
    try:
        url = (request.form.get("sheets_url") or "").strip()
        if url:
            df = _leer_csv(_leer_sheet(url))
        else:
            archivo = request.files.get("archivo")
            if not archivo or not archivo.filename:
                raise ImportacionInvalida("Elegí un archivo o pegá el enlace de una hoja de Google Sheets.")
            df = _dataframe_desde_archivo(archivo)
        filas, avisos = bol.filas_desde_planilla(df)
    except (ImportacionInvalida, ValueError) as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        current_app.logger.exception("Error al importar las sanciones del boletín")
        return jsonify(error="No se pudo leer la planilla. Verificá el archivo e intentá de nuevo."), 500
    return jsonify(filas=filas, avisos=avisos)


# CHEQUEO DE RESULTADOS PLAYOFF
@views.route('/playoff/chequeo_resultados')
@admin_required
def chequeo_resultados_playoff():
    """
    Endpoint para visualizar todos los partidos de playoff con resultados cargados
    Muestra goles, tarjetas y resultados de los partidos
    Solo para chequeo interno
    """
    try:
        # Obtener todas las fases de playoff que tengan partidos
        fases = db.session.query(Fase).filter(
            Fase.partidos.any()
        ).all()
        
        partidos_por_fase = {}
        
        for fase in fases:
            # Obtener todos los partidos de esta fase que estén jugados
            partidos = Partido.query.filter_by(
                fase_id=fase.id,
                jugado=True
            ).options(
                joinedload(Partido.equipo_local).joinedload(Equipo.club),
                joinedload(Partido.equipo_visitante).joinedload(Equipo.club),
                joinedload(Partido.estadisticas_jugadores).joinedload(EstadoJugadorPartido.jugador)
            ).all()
            
            if partidos:
                datos_partidos = []
                for partido in partidos:
                    # Obtener estadísticas de jugadores
                    stats = {}
                    for stat in partido.estadisticas_jugadores:
                        stats[stat.jugador.numero_carnet] = {
                            'nombre': f"{stat.jugador.nombre} {stat.jugador.apellido}",
                            'goles': stat.cant_goles,
                            'amarillas': stat.tarjetas_amarillas,
                            'rojas': stat.tarjetas_rojas
                        }
                    
                    datos_partidos.append({
                        'id': partido.id,
                        'fecha': partido.fecha_partido,
                        'hora': partido.hora_partido,
                        'jornada': partido.jornada,
                        'categoria': partido.categoria,
                        'equipo_local': {
                            'nombre': partido.equipo_local.club.nombre,
                            'id': partido.equipo_local_id
                        },
                        'equipo_visitante': {
                            'nombre': partido.equipo_visitante.club.nombre,
                            'id': partido.equipo_visitante_id
                        },
                        'goles_local': partido.goles_local,
                        'goles_visitante': partido.goles_visitante,
                        'estadisticas': stats
                    })
                
                # Agrupar por torneo y categoría para una mejor visualización
                clave_fase = f"{fase.torneo.nombre} - {fase.nombre}"
                if clave_fase not in partidos_por_fase:
                    partidos_por_fase[clave_fase] = {
                        'fase_id': fase.id,
                        'fase_nombre': fase.nombre,
                        'torneo': fase.torneo.nombre,
                        'ida_vuelta': fase.ida_vuelta,
                        'partidos': []
                    }
                partidos_por_fase[clave_fase]['partidos'].extend(datos_partidos)
        
        return render_template(
            'plantillasAdmin/chequeo_resultados_playoff.html',
            usuario=current_user,
            partidos_por_fase=partidos_por_fase
        )
    
    except Exception:
        current_app.logger.exception("Error en chequeo_resultados_playoff")
        flash("No se pudieron cargar los resultados.", 'danger')
        return redirect(url_for('views.index'))
    
