import hashlib
import hmac
import re

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import (
    acceso_temporalmente_bloqueado,
    cambiar_password_usuario,
    limpiar_fallos_acceso,
    obtener_usuario_por_nombre,
    registrar_fallo_acceso,
)

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("main.dashboard"))

    if request.method == "POST":
        nombre_usuario = request.form.get("nombre_usuario", "").strip().lower()
        contrasena = request.form.get("contrasena", "")
        if (
            not re.fullmatch(r"[a-z0-9._-]{3,80}", nombre_usuario)
            or len(contrasena) > 128
        ):
            flash("Usuario o contraseña incorrectos.", "error")
            return render_template("login.html"), 401

        clave_intentos = hmac.new(
            current_app.config["SECRET_KEY"].encode("utf-8"),
            (request.remote_addr or "unknown").encode("utf-8"),
            hashlib.sha256
        ).hexdigest()
        try:
            bloqueado = acceso_temporalmente_bloqueado(clave_intentos)
        except Exception:
            current_app.logger.exception("No se pudo consultar el límite de intentos de acceso")
            abort(503, "No se pudo validar el acceso. Intenta nuevamente.")
        if bloqueado:
            abort(429, "Demasiados intentos. Espera 15 minutos antes de volver a intentar.")

        try:
            usuario = obtener_usuario_por_nombre(nombre_usuario)
        except Exception:
            current_app.logger.exception("No se pudo consultar la cuenta de acceso")
            abort(503, "No se pudo validar el acceso. Intenta nuevamente.")

        if (
            not usuario
            or not usuario["activo"]
            or not check_password_hash(usuario["password_hash"], contrasena)
        ):
            try:
                registrar_fallo_acceso(clave_intentos)
            except Exception:
                current_app.logger.exception("No se pudo registrar el intento de acceso")
                abort(503, "No se pudo validar el acceso. Intenta nuevamente.")
            flash("Usuario o contraseña incorrectos.", "error")
            return render_template("login.html"), 401

        try:
            limpiar_fallos_acceso(clave_intentos)
        except Exception:
            current_app.logger.exception("No se pudieron limpiar los intentos de acceso")
            abort(503, "No se pudo validar el acceso. Intenta nuevamente.")

        session.clear()
        session["user_id"] = usuario["id"]
        session["session_version"] = usuario["session_version"]
        session.permanent = True
        return redirect(url_for("main.dashboard"))

    return render_template("login.html")


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Sesión cerrada.", "success")
    return redirect(url_for("auth.login"))


@auth_bp.route("/cambiar-contrasena", methods=["GET", "POST"])
def cambiar_contrasena():
    if request.method == "POST":
        contrasena_actual = request.form.get("contrasena_actual", "")
        contrasena_nueva = request.form.get("contrasena_nueva", "")
        confirmar = request.form.get("confirmar", "")
        if not check_password_hash(g.current_user["password_hash"], contrasena_actual):
            return render_template(
                "cambiar_contrasena.html",
                error="La contraseña actual no es correcta."
            ), 400
        if not 14 <= len(contrasena_nueva) <= 128:
            return render_template(
                "cambiar_contrasena.html",
                error="La nueva contraseña debe tener entre 14 y 128 caracteres."
            ), 400
        if contrasena_nueva != confirmar:
            return render_template(
                "cambiar_contrasena.html",
                error="La confirmación no coincide."
            ), 400
        try:
            nueva_version = cambiar_password_usuario(
                g.current_user["id"],
                generate_password_hash(contrasena_nueva)
            )
        except Exception:
            current_app.logger.exception("No se pudo cambiar la contraseña")
            abort(503, "No se pudo cambiar la contraseña. Intenta nuevamente.")
        session.clear()
        session["user_id"] = g.current_user["id"]
        session["session_version"] = nueva_version
        session.permanent = True
        flash("Contraseña actualizada.", "success")
        return redirect(url_for("main.dashboard"))
    return render_template("cambiar_contrasena.html", error=None)
