from flask_mail import Message
from threading import Thread
from flask import current_app
from app import mail
from ..models.models import Partido
from flask import render_template
from sqlalchemy import func
from datetime import datetime
from ..ligas import LIGA, FORMATO


def _pie():
    return f"{LIGA.nombre} — Temporada {datetime.now().year}"


# --------------------------------------------------------------
# --------------------------------------------------------------
# --------------------------------------------------------------

def _enviar_mail_periodista(destinatario, nombre, password):
    """
    Envía las credenciales de acceso a un nuevo usuario periodista.
    """
    asunto = f"Credenciales de acceso — Panel Periodista {LIGA.nombre_corto}"

    msg = Message(asunto, recipients=[destinatario])

    # Fallback texto plano
    msg.body = (
        f"Hola {nombre},\n\n"
        f"Tu cuenta de periodista en {LIGA.nombre} "
        f"fue creada exitosamente.\n\n"
        f"USUARIO: {destinatario}\n"
        f"CONTRASEÑA: {password}\n\n"
        f"Podés iniciar sesión desde:\n"
        f"{LIGA.url_publica}/login\n\n"
        f"Importante: no compartas estas credenciales con nadie.\n\n"
        f"{_pie()}"
    )
 
    msg.html = render_template(
        "emails/credenciales_periodista.html",
        nombre=nombre,
        destinatario=destinatario,
        password=password
    )
 
    try:
        mail.send(msg)
        print("📧 Mail enviado correctamente a", destinatario)
        return True
    except Exception as e:
        print("❌ Error enviando mail:", e)
        return False


def jornada_completa(jornada, categoria):
    """
    Retorna True si todos los partidos existentes de la jornada están jugados
    en el TORNEO ACTIVO (Apertura).
    Solo considera la categoría indicada ('Mayores' o 'Inferiores').
    Normaliza categorías a minúsculas y sin espacios.
    """
    from ..models.models import Temporada, Torneo

    categoria = categoria.lower().strip()

    categorias_validas = LIGA.bloques.get(categoria)
    if not categorias_validas:
        return False

    try:
        # Obtener el torneo Apertura activo
        temporada_activa = Temporada.query.filter_by(activa=True).first()
        if not temporada_activa:
            print("⚠️ No hay temporada activa")
            return False

        torneo_activo = Torneo.query.filter_by(
            nombre=FORMATO.TORNEO_INICIAL,
            temporada_id=temporada_activa.id
        ).first()

        if not torneo_activo:
            print("⚠️ No hay torneo Apertura en la temporada activa")
            return False

        # Traer partidos de la jornada para estas categorías (normalizando)
        partidos = Partido.query.filter(
            Partido.jornada == jornada,
            Partido.torneo_id == torneo_activo.id,
            func.lower(func.trim(Partido.categoria)).in_(categorias_validas)
        ).all()

        if not partidos:
            print(f"⚠️ No hay partidos de jornada {jornada} en el torneo activo para {categoria}")
            return False

        # Verificar que TODOS los partidos estén jugados
        todos_jugados = all(p.jugado for p in partidos)

        if todos_jugados:
            print(f"✅ Jornada {jornada} de {categoria} COMPLETA ({len(partidos)} partidos)")
        else:
            partidos_pendientes = [p.id for p in partidos if not p.jugado]
            print(f"⏳ Jornada {jornada} INCOMPLETA: Faltan {len(partidos_pendientes)} partidos: {partidos_pendientes}")

        return todos_jugados

    except Exception as e:
        print(f"❌ Error en jornada_completa(): {e}")
        return False


# --------------------------------------------------------------
# ENVÍO EN SEGUNDO PLANO
# --------------------------------------------------------------
# SMTP puede tardar segundos (o fallar por timeout); no debe ocupar un hilo de
# gunicorn ni demorar la respuesta al admin. Cada envío corre en su propio hilo
# con su contexto de app (los errores se loguean, nunca llegan al usuario).

def _en_segundo_plano(funcion, *args):
    app = current_app._get_current_object()

    def _trabajo():
        try:
            with app.app_context(), app.test_request_context():
                funcion(*args)
        except Exception as e:
            print("❌ Error en envío de mail en segundo plano:", e)

    Thread(target=_trabajo, daemon=True).start()
    return True


def enviar_mail_periodista(destinatario, nombre, password):
    return _en_segundo_plano(_enviar_mail_periodista, destinatario, nombre, password)


# --------------------------------------------------------------
# CONTACTO
# --------------------------------------------------------------

def _enviar_mail_contacto(id_mensaje):
    """Manda a la liga el mensaje del formulario (ya guardado en la base) y deja anotado
    si salió. `reply_to` es quien escribió: la liga contesta con "Responder"."""
    from ..database.db import db
    from ..models.models import MensajeContacto

    m = db.session.get(MensajeContacto, id_mensaje)
    if m is None or LIGA.contacto is None or not LIGA.contacto.email:
        return
    msg = Message(
        f"[{LIGA.nombre_corto} · {m.motivo}] Mensaje de {m.nombre}",
        recipients=[LIGA.contacto.email],
        reply_to=m.email,
    )
    msg.body = (
        f"Nuevo mensaje desde la web de {LIGA.nombre}.\n\n"
        f"Nombre: {m.nombre}\n"
        f"Email: {m.email}\n"
        f"Motivo: {m.motivo}\n\n"
        f"{m.mensaje}\n\n"
        f"—\nPara responder, usá \"Responder\": le llega a {m.email}."
    )
    try:
        mail.send(msg)
        m.enviado_ok = True
    except Exception as e:
        print("❌ Error enviando mensaje de contacto:", e)
        m.enviado_ok = False
    db.session.commit()


def enviar_mail_contacto(id_mensaje):
    return _en_segundo_plano(_enviar_mail_contacto, id_mensaje)
