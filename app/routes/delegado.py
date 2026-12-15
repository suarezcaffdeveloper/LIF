"""Delegados: carga de goles en vivo y marcador público de los partidos en juego.

Un delegado (rol `delegado`) entra solo a este panel: inicia el partido, va cargando gol por
gol (o gol en contra) y al final lo finaliza. Mientras tanto Partido.goles_* no se toca: el
marcador en vivo sale de contar los EventoPartido no anulados. Al finalizar se vuelcan a las
tablas de siempre con la misma validación del panel admin (validar_y_guardar_estadisticas),
sin capturas para redes ni mails.

Qué partidos puede cargar: cualquiera de Primera/Reserva del torneo activo (queda registrado
quién cargó cada evento). Los datos de un partido finalizado solo los corrige el administrador.
"""
import datetime as dt
import re
from functools import wraps

from flask import Blueprint, current_app, jsonify, render_template, request, redirect, url_for, flash
from flask_login import current_user
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.database.db import db
from app.ligas import FORMATO, LIGA
from app.models.models import Equipo, EstadoJugadorPartido, EventoPartido, Fase, Jugador, JugadorEquipo, Partido, Torneo, Usuario
from app.utils.rate_limit import LimitadorIntentos

delegado = Blueprint("delegado", __name__)

CATEGORIAS_EN_VIVO = ("primera", "reserva")
# Un partido finalizado por el delegado sigue en el bloque "En vivo" del inicio este tiempo.
MINUTOS_FINALIZADO_EN_VIVO = 30
# Dos goles iguales (mismo equipo y goleador) con menos de esto entre sí se piden confirmar:
# casi seguro lo cargaron los dos delegados a la vez. Con confirmar_duplicado se guarda igual.
SEGUNDOS_DUPLICADO = 20
MINUTOS_MAX_COLA = 10  # hasta cuánto atrás se acepta la hora de un toque que esperó en la cola offline
ROLES_CARGA =("delegado", "administrador")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

# Tope de escrituras por usuario: frena un script o un dedo enloquecido, no a un delegado real
# (un gol cada tanto). Reutiliza el limitador de login: cada escritura cuenta como "intento".
_ESCRITURAS = LimitadorIntentos(120, 60)


# ------------------------------------------------------------------ permisos
def _no_autorizado(es_api, codigo, mensaje):
    if es_api:
        return jsonify({"success": False, "message": mensaje}), codigo
    if codigo == 401:
        return current_app.login_manager.unauthorized()
    flash(mensaje, "danger")
    return redirect(url_for("views.index"))


def delegado_required(f):
    """Delegado (o administrador) con la cuenta activa. En /api/ responde JSON."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        es_api = request.path.startswith("/api/")
        if not current_user.is_authenticated:
            return _no_autorizado(es_api, 401, "Iniciá sesión para continuar.")
        rol = (current_user.rol or "").lower().strip()
        if rol not in ROLES_CARGA or not current_user.activo:
            return _no_autorizado(es_api, 403, "Solo los delegados pueden cargar resultados en vivo.")
        return f(*args, **kwargs)
    return wrapper


def _limitar():
    """None si puede escribir; si no, la respuesta 429."""
    clave = current_user.id_usuario
    espera = _ESCRITURAS.segundos_de_espera(clave)
    if espera:
        resp = jsonify({"success": False, "message": "Demasiadas acciones seguidas. Esperá unos segundos."})
        resp.status_code = 429
        resp.headers["Retry-After"] = str(espera)
        return resp
    _ESCRITURAS.registrar_fallo(clave)
    return None


# ------------------------------------------------------------------ utilidades
def _hoy():
    """Hoy en la hora de la liga (el servidor corre en UTC: de noche ya sería 'mañana')."""
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
    except Exception:
        return (dt.datetime.utcnow() - dt.timedelta(hours=3)).date()


def _torneo_activo():
    return Torneo.query.filter_by(activo=True).first()


def _error(mensaje, codigo=400, **extra):
    return jsonify({"success": False, "message": mensaje, **extra}), codigo


def _partido_cargable(partido_id, bloquear=False):
    """(partido, None) si es de Primera/Reserva del torneo activo; si no, (None, respuesta de error)."""
    consulta = db.session.query(Partido).filter(Partido.id == partido_id)
    if bloquear:
        consulta = consulta.with_for_update()  # serializa cierre y eventos del mismo partido
    partido = consulta.first()
    if partido is None:
        return None, _error("El partido no existe.", 404)
    torneo = _torneo_activo()
    if not torneo or partido.torneo_id != torneo.id:
        return None, _error("Este partido no es del torneo activo.", 400)
    if (partido.categoria or "").lower() not in CATEGORIAS_EN_VIVO:
        return None, _error("Solo se cargan en vivo partidos de Primera y Reserva.", 400)
    return partido, None


def _nombre_jugador(j):
    return f"{j.apellido}, {j.nombre}" if j else None


def _fase_label(partido):
    fase = partido.fase
    if fase is not None and fase.nombre in FORMATO.FASES_PLAYOFF:
        return fase.nombre + (" · Ida/Vuelta" if fase.ida_vuelta else "")
    return f"Fecha {partido.jornada}"


def _etiqueta_categoria(partido):
    slug = (partido.categoria or "").lower()
    for c in LIGA.categorias:
        if c.slug == slug:
            return c.etiqueta
    return (partido.categoria or "").capitalize()


def _escudo(equipo):
    url = equipo.club.escudo_url if equipo and equipo.club else None
    if not url:
        return "/static/escudos/predeterminada.png"
    cdn = current_app.jinja_env.filters.get("cdn")
    return cdn(url, 96) if cdn else url


def _eventos_activos(partido_id):
    return (
        EventoPartido.query
        .filter_by(partido_id=partido_id, anulado=False)
        .options(joinedload(EventoPartido.jugador))
        .order_by(EventoPartido.id)
        .all()
    )


def _marcador(partido, eventos):
    local = sum(1 for e in eventos if e.equipo_id == partido.equipo_local_id)
    visitante = sum(1 for e in eventos if e.equipo_id == partido.equipo_visitante_id)
    return local, visitante


def _resumen_equipo(equipo, goles):
    return {"equipo_id": equipo.id, "nombre": equipo.club.nombre, "escudo": _escudo(equipo), "goles": goles}


def _jugadores_de(equipo_id):
    filas = (
        JugadorEquipo.query.filter_by(equipo_id=equipo_id).join(Jugador)
        .order_by(Jugador.apellido.asc(), Jugador.nombre.asc()).all()
    )
    return [{"id": f.jugador.numero_carnet, "nombre": _nombre_jugador(f.jugador)} for f in filas]


def _serializar(partido, con_jugadores=False):
    eventos = _eventos_activos(partido.id)
    gl, gv = _marcador(partido, eventos)
    usuarios = {u.id_usuario: u.nombre_completo or u.email for u in
                Usuario.query.filter(Usuario.id_usuario.in_({e.creado_por for e in eventos if e.creado_por}))} \
        if eventos else {}
    datos = {
        "id": partido.id,
        "categoria": _etiqueta_categoria(partido),
        "fase": _fase_label(partido),
        "jornada": partido.jornada,
        "fecha": partido.fecha_partido.isoformat() if partido.fecha_partido else None,
        "hora": partido.hora_partido.strftime("%H:%M") if partido.hora_partido else None,
        "estado": "finalizado" if partido.jugado else partido.estado,
        "jugado": bool(partido.jugado),
        "local": _resumen_equipo(partido.equipo_local, gl if not partido.jugado else partido.goles_local),
        "visitante": _resumen_equipo(partido.equipo_visitante, gv if not partido.jugado else partido.goles_visitante),
        "eventos": [{
            "id": e.id,
            "tipo": e.tipo,
            "lado": "local" if e.equipo_id == partido.equipo_local_id else "visitante",
            "jugador_id": e.jugador_id,
            "jugador": _nombre_jugador(e.jugador),
            "cargado_por": usuarios.get(e.creado_por),
            "hora": e.creado_en.isoformat() + "Z" if e.creado_en else None,
        } for e in eventos],
        "sin_autor": sum(1 for e in eventos if e.tipo == "gol" and e.jugador_id is None),
    }
    if con_jugadores:
        datos["local"]["jugadores"] = _jugadores_de(partido.equipo_local_id)
        datos["visitante"]["jugadores"] = _jugadores_de(partido.equipo_visitante_id)
    return datos


def _respuesta_estado(partido, mensaje=None, codigo=200):
    cuerpo = {"success": True, "partido": _serializar(partido)}
    if mensaje:
        cuerpo["message"] = mensaje
    return jsonify(cuerpo), codigo


def _jugador_del_equipo(jugador_id, equipo_id):
    return db.session.query(JugadorEquipo).filter_by(numero_carnet=jugador_id, equipo_id=equipo_id).first() is not None


def _jugador_id_de(data):
    """(id | None, error). `jugador_id` vacío o ausente significa 'sin identificar'."""
    bruto = data.get("jugador_id")
    if bruto in (None, ""):
        return None, None
    if isinstance(bruto, bool):
        return None, "Jugador inválido."
    try:
        valor = int(bruto)
    except (TypeError, ValueError):
        return None, "Jugador inválido."
    if valor < 1 or valor > 2_000_000_000:
        return None, "Jugador inválido."
    return valor, None


# ------------------------------------------------------------------ páginas
MAX_JORNADAS_SIGUIENTES = 8  # cuántas jornadas posteriores se listan (cada una plegada)
_DIAS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")


def _clave_cruce(p):
    """Un cruce = mismo par de clubes en la misma jornada y fase (Primera y Reserva juntas)."""
    return (p.jornada, p.fase_id, frozenset((p.equipo_local.club_id, p.equipo_visitante.club_id)))


def _hermanos(partido):
    """Partidos del mismo cruce (Primera/Reserva), con Primera primero."""
    consulta = Partido.query.filter(
        Partido.torneo_id == partido.torneo_id,
        Partido.jornada == partido.jornada,
        Partido.fase_id.is_(None) if partido.fase_id is None else Partido.fase_id == partido.fase_id,
        func.lower(Partido.categoria).in_(CATEGORIAS_EN_VIVO),
    ).options(joinedload(Partido.equipo_local), joinedload(Partido.equipo_visitante))
    clave = _clave_cruce(partido)
    hermanos = [p for p in consulta.all() if _clave_cruce(p) == clave]
    hermanos.sort(key=lambda p: CATEGORIAS_EN_VIVO.index(p.categoria.lower()))
    return hermanos


def _estado_partido(p):
    return "finalizado" if p.jugado else p.estado


def _cuando(fecha, hora, hoy):
    """'Hoy · 16:00 hs', 'Sáb 20/12 · 16:00 hs' o 'Fecha a confirmar'."""
    if not fecha:
        return "Fecha a confirmar"
    if fecha == hoy:
        dia = "Hoy"
    elif fecha == hoy + dt.timedelta(days=1):
        dia = "Mañana"
    else:
        dia = f"{_DIAS[fecha.weekday()]} {fecha.strftime('%d/%m')}"
    return f"{dia} · {hora.strftime('%H:%M')} hs" if hora else dia


def _orden_cruce(p):
    """Orden en que se juegan: primero la fase regular por fecha, después los playoffs por ronda."""
    return (0 if p.fase_id is None else 1 + (p.fase.orden if p.fase else 0), p.jornada)


def _datos_cruce(partidos, hoy=None):
    """Tarjeta de un cruce: los dos clubes (con escudo) y el estado de cada categoría."""
    partidos = sorted(partidos, key=lambda p: CATEGORIAS_EN_VIVO.index(p.categoria.lower()))
    base = partidos[0]
    items = [{
        "id": p.id, "categoria": _etiqueta_categoria(p), "estado": _estado_partido(p),
        "goles_local": p.goles_local, "goles_visitante": p.goles_visitante,
    } for p in partidos]
    # Al tocar la tarjeta se abre el partido que se está jugando; si no, el primero sin terminar.
    destino = next((i for i in items if i["estado"] == "en_juego"), None) \
        or next((i for i in items if i["estado"] != "finalizado"), items[0])
    fechas = [p.fecha_partido for p in partidos if p.fecha_partido]
    horas = [p.hora_partido for p in partidos if p.hora_partido]
    fecha = min(fechas) if fechas else None
    hora = min(horas) if horas else None
    if any(i["estado"] == "en_juego" for i in items):
        seccion = "en_juego"
    elif all(i["estado"] == "finalizado" for i in items):
        seccion = "terminado"
    else:
        seccion = "pendiente"
    return {
        "local": base.equipo_local.club.nombre, "visitante": base.equipo_visitante.club.nombre,
        "escudo_local": _escudo(base.equipo_local), "escudo_visitante": _escudo(base.equipo_visitante),
        "fase": _fase_label(base), "fecha": fecha, "hora": hora, "cuando": _cuando(fecha, hora, hoy or _hoy()),
        "partidos": items, "destino": destino["id"], "seccion": seccion,
        "orden": _orden_cruce(base), "ids": [p.id for p in partidos],
    }


def _agrupar_por_jornada(cruces):
    """[{'etiqueta': 'Fecha 5', 'cruces': [...]}] respetando el orden en que se juegan."""
    grupos = {}
    for c in sorted(cruces, key=lambda c: (c["orden"], c["fecha"] is None, c["fecha"] or dt.date.max,
                                           c["hora"] or dt.time.max, c["destino"])):
        grupos.setdefault(c["orden"], {"etiqueta": c["fase"], "cruces": []})["cruces"].append(c)
    return [grupos[k] for k in sorted(grupos)]


def _cruce_para_retomar(en_juego):
    """El cruce al que tiene que volver el delegado: el único en juego o, si hay varios, donde cargó goles."""
    if not en_juego:
        return None
    if len(en_juego) == 1:
        return en_juego[0]
    ids = {i: c for c in en_juego for i in c["ids"]}
    ultimo = (EventoPartido.query
              .filter(EventoPartido.creado_por == current_user.id_usuario, EventoPartido.partido_id.in_(list(ids)))
              .order_by(EventoPartido.id.desc()).first())
    return ids[ultimo.partido_id] if ultimo else None


@delegado.route("/delegado")
@delegado_required
def panel():
    """Lista de cruces. Si el delegado ya está cargando un cruce, vuelve directo a él (salvo ?lista=1)."""
    torneo = _torneo_activo()
    en_juego, proximos, siguientes, jugados = [], None, [], None
    hoy = _hoy()
    if torneo:
        partidos = (
            Partido.query
            .filter(Partido.torneo_id == torneo.id, func.lower(Partido.categoria).in_(CATEGORIAS_EN_VIVO))
            .options(joinedload(Partido.equipo_local).joinedload(Equipo.club),
                     joinedload(Partido.equipo_visitante).joinedload(Equipo.club), joinedload(Partido.fase))
            .all()
        )
        cruces = {}
        for p in partidos:
            cruces.setdefault(_clave_cruce(p), []).append(p)
        datos = [_datos_cruce(g, hoy) for g in cruces.values()]
        en_juego = sorted((c for c in datos if c["seccion"] == "en_juego"), key=lambda c: c["destino"])
        if request.args.get("lista") != "1":
            retomar = _cruce_para_retomar(en_juego)
            if retomar:
                return redirect(url_for("delegado.pantalla_partido", partido_id=retomar["destino"]))
        pendientes = _agrupar_por_jornada([c for c in datos if c["seccion"] == "pendiente"])
        if pendientes:
            proximos, siguientes = pendientes[0], pendientes[1:1 + MAX_JORNADAS_SIGUIENTES]
        terminados = _agrupar_por_jornada([c for c in datos if c["seccion"] == "terminado"])
        jugados = terminados[-1] if terminados else None  # la última jornada que se jugó
    return render_template("delegado/panel.html", torneo=torneo, hoy=hoy, en_juego=en_juego,
                           proximos=proximos, siguientes=siguientes, jugados=jugados)


@delegado.route("/delegado/partido/<int:partido_id>")
@delegado_required
def pantalla_partido(partido_id):
    partido, error = _partido_cargable(partido_id)
    if error is not None:
        flash("Ese partido no se puede cargar en vivo.", "danger")
        return redirect(url_for("delegado.panel"))
    pestanas = [{"id": h.id, "categoria": _etiqueta_categoria(h), "estado": _estado_partido(h), "activa": h.id == partido.id}
                for h in _hermanos(partido)]
    return render_template("delegado/partido.html", partido_id=partido.id, pestanas=pestanas,
                           fase=_fase_label(partido))


# ------------------------------------------------------------------ API del delegado
@delegado.route("/api/delegado/partido/<int:partido_id>")
@delegado_required
def api_estado(partido_id):
    partido, error = _partido_cargable(partido_id)
    if error is not None:
        return error
    cuerpo = {"success": True, "partido": _serializar(partido, con_jugadores=request.args.get("jugadores") == "1")}
    resp = jsonify(cuerpo)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@delegado.route("/api/delegado/partido/<int:partido_id>/iniciar", methods=["POST"])
@delegado_required
def api_iniciar(partido_id):
    limite = _limitar()
    if limite is not None:
        return limite
    partido, error = _partido_cargable(partido_id, bloquear=True)
    if error is not None:
        return error
    if partido.jugado:
        return _error("Ese partido ya está finalizado.")
    if partido.estado == "en_juego":
        return _respuesta_estado(partido)  # otro delegado ya lo inició: no es un error
    partido.estado = "en_juego"
    partido.inicio_real = dt.datetime.utcnow()
    db.session.commit()
    return _respuesta_estado(partido, "Partido iniciado.")


@delegado.route("/api/delegado/partido/<int:partido_id>/deshacer_inicio", methods=["POST"])
@delegado_required
def api_deshacer_inicio(partido_id):
    """Vuelve a 'programado' un partido iniciado por error (solo si todavía no tiene goles)."""
    limite = _limitar()
    if limite is not None:
        return limite
    partido, error = _partido_cargable(partido_id, bloquear=True)
    if error is not None:
        return error
    if partido.jugado:
        return _error("Ese partido ya está finalizado.")
    if _eventos_activos(partido.id):
        return _error("El partido ya tiene goles cargados: anulalos primero.")
    partido.estado = "programado"
    partido.inicio_real = None
    db.session.commit()
    return _respuesta_estado(partido, "Se canceló el inicio del partido.")


def _momento_del_toque(ts_ms):
    """Cuándo se tocó el botón (UTC naive). Un gol que esperó en la cola offline conserva su hora real."""
    ahora = dt.datetime.utcnow()
    if isinstance(ts_ms, bool) or not isinstance(ts_ms, (int, float)):
        return ahora
    try:
        momento = dt.datetime.utcfromtimestamp(ts_ms / 1000)
    except (OverflowError, OSError, ValueError):
        return ahora
    return min(ahora, max(momento, ahora - dt.timedelta(minutes=MINUTOS_MAX_COLA)))


def _gol_parecido(partido_id, tipo, equipo_suma, jugador_id, ts_ms):
    """Un gol igual (tipo, equipo y goleador) cargado hace instantes: casi seguro lo cargó el otro delegado."""
    momento = _momento_del_toque(ts_ms)
    ventana = dt.timedelta(seconds=SEGUNDOS_DUPLICADO)
    return (
        EventoPartido.query
        .filter(EventoPartido.partido_id == partido_id, EventoPartido.anulado.is_(False),
                EventoPartido.tipo == tipo, EventoPartido.equipo_id == equipo_suma,
                EventoPartido.jugador_id.is_(None) if jugador_id is None else EventoPartido.jugador_id == jugador_id,
                EventoPartido.creado_en >= momento - ventana, EventoPartido.creado_en <= momento + ventana)
        .options(joinedload(EventoPartido.jugador))
        .order_by(EventoPartido.id.desc())
        .first()
    )


def _duplicado(evento):
    autor = db.session.get(Usuario, evento.creado_por) if evento.creado_por else None
    segundos = max(0, int((dt.datetime.utcnow() - evento.creado_en).total_seconds()))
    nombre = _nombre_jugador(evento.jugador) if evento.tipo == "gol" else None
    cargado_por = (autor.nombre_completo or autor.email) if autor else None
    return jsonify({
        "success": False, "duplicado": True,
        "message": "Ya hay un gol igual cargado hace instantes.",
        "evento": {"id": evento.id, "tipo": evento.tipo, "jugador": nombre or (
            "Sin identificar" if evento.tipo == "gol" else None),
            "cargado_por": cargado_por, "hace_segundos": segundos},
    }), 409


def _crear_evento(partido_id, tipo):
    limite = _limitar()
    if limite is not None:
        return limite
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("Datos inválidos.")

    token = data.get("token")
    if not isinstance(token, str) or not _TOKEN_RE.match(token):
        return _error("Falta el identificador de la acción. Recargá la página.")

    partido, error = _partido_cargable(partido_id, bloquear=True)
    if error is not None:
        return error

    repetido = EventoPartido.query.filter_by(token=token).first()
    if repetido is not None:  # reintento de algo que ya se guardó (señal cortada): no duplicar
        return _respuesta_estado(partido) if repetido.partido_id == partido.id else _error("Identificador repetido.")

    if partido.jugado:
        return _error("El partido ya está finalizado.")
    if partido.estado != "en_juego":
        return _error("Primero hay que iniciar el partido.")

    lado = data.get("lado")
    if lado not in ("local", "visitante"):
        return _error("Indicá de qué equipo es.")
    jugador_id, err = _jugador_id_de(data)
    if err:
        return _error(err)

    equipo_lado = partido.equipo_local_id if lado == "local" else partido.equipo_visitante_id
    equipo_rival = partido.equipo_visitante_id if lado == "local" else partido.equipo_local_id
    # `lado` = equipo del jugador que hizo el gol. En un gol en contra el gol suma al rival.
    equipo_suma = equipo_lado if tipo == "gol" else equipo_rival
    if jugador_id is not None and not _jugador_del_equipo(jugador_id, equipo_lado):
        return _error("Ese jugador no pertenece al equipo elegido.")

    if data.get("confirmar_duplicado") is not True:
        parecido = _gol_parecido(partido.id, tipo, equipo_suma, jugador_id, data.get("ts"))
        if parecido is not None:
            return _duplicado(parecido)

    evento = EventoPartido(
        partido_id=partido.id, tipo=tipo, equipo_id=equipo_suma, jugador_id=jugador_id,
        token=token, creado_por=current_user.id_usuario,
    )
    db.session.add(evento)
    try:
        db.session.commit()
    except IntegrityError:  # el mismo toque llegó dos veces a la vez
        db.session.rollback()
        partido = db.session.get(Partido, partido_id)
        return _respuesta_estado(partido)
    return _respuesta_estado(partido, "Gol en contra cargado." if tipo == "gol_contra" else "Gol cargado.", 201)


@delegado.route("/api/delegado/partido/<int:partido_id>/gol", methods=["POST"])
@delegado_required
def api_gol(partido_id):
    return _crear_evento(partido_id, "gol")


@delegado.route("/api/delegado/partido/<int:partido_id>/gol_contra", methods=["POST"])
@delegado_required
def api_gol_contra(partido_id):
    return _crear_evento(partido_id, "gol_contra")


def _evento_editable(evento_id):
    """(evento, partido, None) si el evento sigue vigente y su partido admite cambios."""
    evento = db.session.get(EventoPartido, evento_id)
    if evento is None:
        return None, None, _error("El gol no existe.", 404)
    partido, error = _partido_cargable(evento.partido_id, bloquear=True)
    if error is not None:
        return None, None, error
    db.session.refresh(evento)
    if partido.jugado:
        return None, None, _error("El partido ya está finalizado: solo el administrador puede corregirlo.", 403)
    if partido.estado != "en_juego":
        return None, None, _error("El partido no está en juego.")
    if evento.anulado:
        return None, None, _error("Ese gol ya fue anulado.")
    return evento, partido, None


@delegado.route("/api/delegado/evento/<int:evento_id>/anular", methods=["POST"])
@delegado_required
def api_anular(evento_id):
    limite = _limitar()
    if limite is not None:
        return limite
    evento, partido, error = _evento_editable(evento_id)
    if error is not None:
        return error
    evento.anulado = True
    evento.anulado_por = current_user.id_usuario
    evento.anulado_en = dt.datetime.utcnow()
    db.session.commit()
    return _respuesta_estado(partido, "Gol anulado.")


@delegado.route("/api/delegado/evento/<int:evento_id>/autor", methods=["POST"])
@delegado_required
def api_autor(evento_id):
    """Asigna (o corrige) quién hizo un gol que se había cargado sin identificar."""
    limite = _limitar()
    if limite is not None:
        return limite
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("Datos inválidos.")
    jugador_id, err = _jugador_id_de(data)
    if err:
        return _error(err)
    evento, partido, error = _evento_editable(evento_id)
    if error is not None:
        return error
    if jugador_id is not None:
        # El autor juega en el equipo al que suma el gol (o en el rival si fue en contra).
        equipo_autor = evento.equipo_id
        if evento.tipo == "gol_contra":
            equipo_autor = (partido.equipo_visitante_id if evento.equipo_id == partido.equipo_local_id
                            else partido.equipo_local_id)
        if not _jugador_del_equipo(jugador_id, equipo_autor):
            return _error("Ese jugador no pertenece al equipo del gol.")
    evento.jugador_id = jugador_id
    db.session.commit()
    return _respuesta_estado(partido, "Goleador actualizado.")


def _penales_desde(data):
    """('L-V' | None, error). Se manda como texto 'L-V' para que 0 también cuente como dato."""
    bruto = data.get("penales")
    if bruto in (None, "", {}):
        return None, None
    if not isinstance(bruto, dict):
        return None, "Penales inválidos."
    try:
        local = int(bruto.get("local"))
        visitante = int(bruto.get("visitante"))
    except (TypeError, ValueError):
        return None, "Cargá los penales de los dos equipos."
    if not (0 <= local <= 99 and 0 <= visitante <= 99):
        return None, "Penales inválidos."
    return f"{local}-{visitante}", None


@delegado.route("/api/delegado/partido/<int:partido_id>/finalizar", methods=["POST"])
@delegado_required
def api_finalizar(partido_id):
    """Cierra el partido: vuelca los goles a las tablas con la validación del panel admin."""
    from app.routes.views import validar_y_guardar_estadisticas

    limite = _limitar()
    if limite is not None:
        return limite
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    penales, err = _penales_desde(data)
    if err:
        return _error(err)

    partido, error = _partido_cargable(partido_id, bloquear=True)
    if error is not None:
        return error
    if partido.jugado:
        return _error("El partido ya está finalizado.")
    if partido.estado != "en_juego":
        return _error("El partido no está en juego.")

    eventos = _eventos_activos(partido.id)
    sin_autor = [e for e in eventos if e.tipo == "gol" and e.jugador_id is None]
    if sin_autor:
        n = len(sin_autor)
        return _error(
            f"Hay {n} gol{'es' if n != 1 else ''} sin goleador. Elegí quién {'los hizo' if n != 1 else 'lo hizo'} antes de finalizar.",
            sin_autor=n,
        )

    payload = {"partido_id": partido.id, "penales": penales}
    for lado, equipo_id in (("local", partido.equipo_local_id), ("visitante", partido.equipo_visitante_id)):
        propios = {}
        en_contra = 0
        for e in eventos:
            if e.equipo_id != equipo_id:
                continue
            if e.tipo == "gol":
                propios[e.jugador_id] = propios.get(e.jugador_id, 0) + 1
            else:
                en_contra += 1
        goleadores = [{"jugador_id": j, "goles": n} for j, n in propios.items()]
        if en_contra:
            # Gol en contra: suma al marcador pero no a ningún goleador (jugador_id nulo).
            goleadores.append({"jugador_id": None, "goles": en_contra})
        payload[f"goles_{lado}"] = sum(propios.values()) + en_contra
        payload[f"goleadores_{lado}"] = goleadores

    resp, codigo = validar_y_guardar_estadisticas(
        payload, partido.categoria.lower(), notificar=False, cerrado_por=current_user.id_usuario
    )
    if codigo != 200:
        db.session.rollback()
        return jsonify(resp), codigo
    partido = db.session.get(Partido, partido_id)
    partido.fin_real = dt.datetime.utcnow()
    db.session.commit()
    return _respuesta_estado(partido, "Partido finalizado. Tablas y goleadores actualizados.")


# ------------------------------------------------------------------ API pública
@delegado.route("/api/en_vivo")
def api_en_vivo():
    """Partidos en juego ahora, más los que el delegado cerró hace poco. Público y sin caché."""
    partidos = []
    torneo = _torneo_activo()
    if torneo:
        limite = dt.datetime.utcnow() - dt.timedelta(minutes=MINUTOS_FINALIZADO_EN_VIVO)
        en_juego = and_(Partido.estado == "en_juego", Partido.jugado.is_(False))
        recien_cerrado = and_(Partido.estado == "finalizado", Partido.jugado.is_(True), Partido.fin_real >= limite)
        encontrados = (
            Partido.query
            .filter(Partido.torneo_id == torneo.id, or_(en_juego, recien_cerrado),
                    func.lower(Partido.categoria).in_(CATEGORIAS_EN_VIVO))
            .options(joinedload(Partido.equipo_local), joinedload(Partido.equipo_visitante), joinedload(Partido.fase))
            .order_by(Partido.inicio_real, Partido.id)
            .all()
        )
        # Primero los que se siguen jugando; después los recién terminados, el más reciente arriba.
        encontrados = (
            [p for p in encontrados if p.estado == "en_juego"]
            + sorted((p for p in encontrados if p.estado != "en_juego"), key=lambda p: p.fin_real, reverse=True)
        )
        ids = [p.id for p in encontrados]
        por_partido = {i: [] for i in ids}
        if ids:
            for e in (EventoPartido.query.filter(EventoPartido.partido_id.in_(ids), EventoPartido.anulado.is_(False))
                      .options(joinedload(EventoPartido.jugador)).order_by(EventoPartido.id)):
                por_partido[e.partido_id].append(e)
        # Goleadores de los ya cerrados: salen de lo guardado (refleja correcciones del admin).
        cerrados = [p for p in encontrados if p.estado != "en_juego"]
        guardados = {p.id: [] for p in cerrados}
        equipo_de = {}
        if cerrados:
            equipos = {e for p in cerrados for e in (p.equipo_local_id, p.equipo_visitante_id)}
            for je in JugadorEquipo.query.filter(JugadorEquipo.equipo_id.in_(equipos)):
                equipo_de.setdefault(je.numero_carnet, set()).add(je.equipo_id)
            for st in (EstadoJugadorPartido.query
                       .filter(EstadoJugadorPartido.id_partido.in_(list(guardados)), EstadoJugadorPartido.cant_goles > 0)
                       .order_by(EstadoJugadorPartido.id_partido, EstadoJugadorPartido.id_jugador)):
                guardados[st.id_partido].append(st)

        for p in encontrados:
            eventos = por_partido[p.id]
            terminado = p.estado != "en_juego"
            if terminado:
                gl, gv = p.goles_local, p.goles_visitante
            else:
                gl, gv = _marcador(p, eventos)

            def _goles(equipo_id):
                items = []
                if terminado:
                    for st in guardados[p.id]:
                        if equipo_id in equipo_de.get(st.id_jugador, ()):
                            items.extend([st.jugador.apellido] * st.cant_goles)
                for e in eventos:
                    if e.equipo_id != equipo_id:
                        continue
                    if e.tipo == "gol_contra":
                        # En contra: no se identifica quién fue; si igual hay nombre cargado, se muestra.
                        items.append(f"{e.jugador.apellido} (en contra)" if e.jugador else "En contra")
                    elif not terminado:
                        items.append(e.jugador.apellido if e.jugador else "Sin identificar")
                return items

            item = {
                "id": p.id,
                "estado": "finalizado" if terminado else "en_juego",
                "categoria": _etiqueta_categoria(p),
                "fase": _fase_label(p),
                "local": _resumen_equipo(p.equipo_local, gl),
                "visitante": _resumen_equipo(p.equipo_visitante, gv),
                "goles_local": _goles(p.equipo_local_id),
                "goles_visitante": _goles(p.equipo_visitante_id),
            }
            if terminado and p.definido_por_penales and p.penales_local is not None:
                item["penales"] = {"local": p.penales_local, "visitante": p.penales_visitante}
            partidos.append(item)
    resp = jsonify({"partidos": partidos})
    resp.headers["Cache-Control"] = "no-store"
    return resp
