from flask_mail import Message
from threading import Thread
from types import SimpleNamespace
from flask import current_app
from app import mail
import smtplib
from email.mime.text import MIMEText
from ..models.models import Partido
from flask import render_template
from sqlalchemy import func
from datetime import datetime
from ..ligas import LIGA, FORMATO


def _pie():
    return f"{LIGA.nombre} — Temporada {datetime.now().year}"


def _enviar_mail_bienvenida(destinatario, nombre):
    """
    Envía un mail de bienvenida a un nuevo usuario registrado.
    """
    asunto = f"Bienvenid@ a {LIGA.nombre}"

    msg = Message(asunto, recipients=[destinatario])

    # Fallback texto plano
    msg.body = (
        f"Hola {nombre}, ¡bienvenid@!\n\n"
        f"Tu registro en {LIGA.nombre} fue exitoso.\n"
        f"Ya podés acceder a la plataforma y seguir toda la acción de la liga:\n\n"
        f"  · Fixture y resultados\n"
        f"  · Tabla de posiciones\n"
        f"  · Goleadores y estadísticas\n"
        f"  · Noticias y videos\n\n"
        f"{LIGA.url_publica}\n\n"
        f"{_pie()}"
    )
 
    msg.html = render_template(
        "emails/bienvenida.html",
        nombre=nombre
    )
 
    try:
        mail.send(msg)
        print("📧 Mail enviado correctamente a", destinatario)
        return True
    except Exception as e:
        print("❌ Error enviando mail:", e)
        return False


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
# AUTOMATIZAR ENVIO DE MAIL CUANDO SE CARGA JORNADA
# --------------------------------------------------------------

def _enviar_mail_jornada(usuarios, jornada, categoria):
    """
    Envía un mail a los usuarios notificando que se cargó la jornada.
    usuarios: lista de objetos Usuario con atributo email y nombre_completo
    jornada: número de la jornada
    categoria: 'Mayores' o 'Inferiores'
    """
    subject = f"⚽ Jornada {jornada} de {categoria} — Resultados disponibles"
 
    for u in usuarios:
        msg = Message(
            subject=subject,
            recipients=[u.email]
        )
 
        # Fallback texto plano
        msg.body = (
            f"Hola {u.nombre_completo},\n\n"
            f"Los resultados de la Jornada {jornada} de {categoria} "
            f"ya están disponibles en la plataforma.\n\n"
            f"Podés ver el fixture completo, la tabla de posiciones actualizada "
            f"y los goleadores desde:\n"
            f"{LIGA.url_publica}\n\n"
            f"{_pie()}"
        )
 
        msg.html = render_template(
            "emails/jornada_cargada.html",
            nombre=u.nombre_completo,
            jornada=jornada,
            categoria=categoria
        )
 
        mail.send(msg)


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


def enviar_mail_bienvenida(destinatario, nombre):
    return _en_segundo_plano(_enviar_mail_bienvenida, destinatario, nombre)


def enviar_mail_periodista(destinatario, nombre, password):
    return _en_segundo_plano(_enviar_mail_periodista, destinatario, nombre, password)


def enviar_mail_jornada(usuarios, jornada, categoria):
    # Copia simple de los datos: los objetos ORM no se pueden usar desde otro hilo.
    destinatarios = [SimpleNamespace(email=u.email, nombre_completo=u.nombre_completo) for u in usuarios]
    return _en_segundo_plano(_enviar_mail_jornada, destinatarios, jornada, categoria)
