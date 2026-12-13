"""Cuenta propia: cambio de contraseña, obligatorio en el primer ingreso de un periodista.

Al crear un periodista el administrador le manda por mail una contraseña temporal. Esa
cuenta queda con `debe_cambiar_password=True` y, hasta que elija una propia, el único
lugar al que puede ir es esta pantalla (o cerrar sesión).
"""
from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user

from app.database.db import db
from app.utils.rate_limit import LimitadorIntentos

cuenta = Blueprint("cuenta", __name__)

PASSWORD_MIN = 8
PASSWORD_MAX = 128
# Intentos fallidos de "contraseña actual" por usuario: sin esto, quien tenga una sesión
# abierta ajena podría adivinar la clave desde acá.
_FALLOS_CLAVE_ACTUAL = LimitadorIntentos(5, 15 * 60)
_ENDPOINTS_PERMITIDOS = {
    "cuenta.cambiar_password", "views.logout", "static",
    "pwa.manifest", "pwa.sw", "pwa.icono", "pwa.offline",
}


def _debe_cambiar():
    return current_user.is_authenticated and bool(getattr(current_user, "debe_cambiar_password", False))


@cuenta.before_app_request
def _forzar_cambio_de_password():
    if not _debe_cambiar():
        return None
    endpoint = request.endpoint or ""
    if endpoint in _ENDPOINTS_PERMITIDOS or endpoint.endswith(".static"):
        return None
    if request.path.startswith("/api/") or request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"error": "Tenés que cambiar tu contraseña antes de continuar."}), 403
    return redirect(url_for("cuenta.cambiar_password"))


def _destino_por_rol():
    rol = (current_user.rol or "").lower().strip()
    if rol == "administrador":
        return url_for("views.adminview")
    if rol == "periodista":
        return url_for("views.panel_periodista")
    if rol == "delegado":
        return url_for("delegado.panel")
    return url_for("views.index")


@cuenta.route("/cambiar_password", methods=["GET", "POST"])
@login_required
def cambiar_password():
    forzado = _debe_cambiar()

    def _formulario(mensaje=None, codigo=200):
        if mensaje:
            flash(mensaje, "danger")
        return render_template("cuenta/cambiar_password.html", forzado=forzado), codigo

    if request.method == "POST":
        actual = request.form.get("password_actual") or ""
        nueva = request.form.get("password_nueva") or ""
        confirmar = request.form.get("password_confirmar") or ""
        clave = current_user.id_usuario

        espera = _FALLOS_CLAVE_ACTUAL.segundos_de_espera(clave)
        if espera:
            resp = current_app.make_response(
                _formulario(f"Demasiados intentos fallidos. Probá de nuevo en {max(1, -(-espera // 60))} min.", 429))
            resp.headers["Retry-After"] = str(espera)
            return resp

        if not current_user.check_password(actual):
            _FALLOS_CLAVE_ACTUAL.registrar_fallo(clave)
            return _formulario("La contraseña actual no es correcta.")
        if not (PASSWORD_MIN <= len(nueva) <= PASSWORD_MAX):
            return _formulario(f"La contraseña nueva debe tener entre {PASSWORD_MIN} y {PASSWORD_MAX} caracteres.")
        if nueva != confirmar:
            return _formulario("La confirmación no coincide con la contraseña nueva.")
        if nueva == actual:
            return _formulario("La contraseña nueva tiene que ser distinta de la actual.")

        usuario = current_user._get_current_object()
        try:
            usuario.set_password(nueva)
            usuario.debe_cambiar_password = False
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Error al cambiar la contraseña")
            return _formulario("No se pudo cambiar la contraseña. Intentá de nuevo.")

        _FALLOS_CLAVE_ACTUAL.olvidar(clave)
        # Sesión nueva tras cambiar la clave (se conserva solo tema/color del escaparate).
        conservar = {k: session[k] for k in ("tema", "marca") if k in session}
        session.clear()
        session.update(conservar)
        login_user(usuario)

        flash("Contraseña actualizada correctamente.", "success")
        return redirect(_destino_por_rol())

    return _formulario()
