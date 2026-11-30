import hmac
import os
import re
import secrets
from datetime import timedelta

import click
from flask import Flask, abort, g, request, session, url_for, redirect
from werkzeug.security import generate_password_hash

from blueprints.auth import auth_bp
from blueprints.main import main_bp
from blueprints.clientes import clientes_bp
from blueprints.vehiculos import vehiculos_bp
from blueprints.ordenes import ordenes_bp
from blueprints.repuestos import repuestos_bp
from blueprints.usuarios import usuarios_bp
from blueprints.caja import caja_bp
from db import (
    DatabaseMigrationError,
    aplicar_migraciones,
    crear_usuario_administrador,
    obtener_usuario_activo,
    verificar_migraciones,
)

app = Flask(__name__)
debug_enabled = os.getenv("FLASK_DEBUG", "").strip().lower() in {"1", "true", "yes"}
secret_key = os.getenv("SECRET_KEY")
if not secret_key:
    if not debug_enabled:
        raise RuntimeError("SECRET_KEY es obligatoria fuera del modo de desarrollo.")
    secret_key = secrets.token_hex(32)
app.config["SECRET_KEY"] = secret_key
app.config["DEBUG"] = debug_enabled
if not debug_enabled and len(secret_key) < 32:
    raise RuntimeError("SECRET_KEY debe tener al menos 32 caracteres.")
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config["SESSION_COOKIE_SECURE"] = os.getenv(
    "SESSION_COOKIE_SECURE", "0" if debug_enabled else "1"
) == "1"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
app.config["SESSION_REFRESH_EACH_REQUEST"] = True
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
if not debug_enabled and not app.config["SESSION_COOKIE_SECURE"]:
    raise RuntimeError("SESSION_COOKIE_SECURE debe estar activada fuera del modo de desarrollo.")

app.register_blueprint(auth_bp, url_prefix="/auth")
app.register_blueprint(main_bp)
app.register_blueprint(clientes_bp, url_prefix='/clientes')
app.register_blueprint(vehiculos_bp, url_prefix='/vehiculos')
app.register_blueprint(ordenes_bp, url_prefix='/ordenes')
app.register_blueprint(repuestos_bp, url_prefix='/repuestos')
app.register_blueprint(usuarios_bp, url_prefix='/usuarios')
app.register_blueprint(caja_bp, url_prefix='/caja')

@app.before_request
def exigir_esquema_actualizado():
    if request.endpoint == "static":
        return None
    if app.extensions.get("database_schema_ready"):
        return None
    try:
        verificar_migraciones()
    except Exception as error:
        app.logger.exception("La base de datos no está lista para recibir solicitudes")
        if isinstance(error, DatabaseMigrationError):
            abort(503, str(error))
        abort(503, "No se puede validar la base de datos. Revisa la configuración y las migraciones.")
    app.extensions["database_schema_ready"] = True


@app.before_request
def exigir_autenticacion():
    if request.endpoint in {"auth.login", "ordenes.seguimiento_orden", "static"}:
        return None
    usuario_id = session.get("user_id")
    if not usuario_id:
        return redirect(url_for("auth.login"))
    try:
        g.current_user = obtener_usuario_activo(usuario_id)
    except Exception:
        app.logger.exception("No se pudo validar la sesión")
        abort(503, "No se pudo validar la sesión. Intenta nuevamente.")
    if not g.current_user:
        session.clear()
        return redirect(url_for("auth.login"))
    if session.get("session_version") != g.current_user["session_version"]:
        session.clear()
        return redirect(url_for("auth.login"))
    if (
        g.current_user["debe_cambiar_password"]
        and request.endpoint not in {"auth.cambiar_contrasena", "auth.logout"}
    ):
        return redirect(url_for("auth.cambiar_contrasena"))

    rol = g.current_user["rol"]
    endpoint = request.endpoint or ""
    if rol == "admin":
        return None
    if rol == "cajero":
        permitido = (
            endpoint == "main.dashboard"
            or endpoint.startswith(("clientes.", "vehiculos.", "ordenes.", "caja."))
            or (endpoint == "repuestos.gestionar_repuestos" and request.method == "GET")
            or endpoint in {"auth.cambiar_contrasena", "auth.logout"}
        )
        if permitido:
            return None
    elif rol == "mecanico":
        permitido = (
            endpoint in {
                "main.dashboard",
                "ordenes.obtener_detalle_orden",
                "ordenes.cambiar_estado_orden",
                "auth.cambiar_contrasena",
                "auth.logout",
            }
            or (endpoint == "repuestos.gestionar_repuestos" and request.method == "GET")
        )
        if permitido:
            return None
    abort(403)


@app.before_request
def proteger_post_con_csrf():
    if request.method != 'POST':
        return None

    token_sesion = session.get('csrf_token')
    token_formulario = request.form.get('csrf_token')
    if not token_sesion or not token_formulario:
        abort(400, 'Token CSRF faltante')
    if not hmac.compare_digest(token_sesion, token_formulario):
        abort(400, 'Token CSRF invalido')


@app.context_processor
def agregar_token_csrf():
    if 'csrf_token' not in session:
        session['csrf_token'] = secrets.token_hex(32)
    usuario = getattr(g, 'current_user', None)
    usuario_publico = {
        clave: valor
        for clave, valor in usuario.items()
        if clave != "password_hash"
    } if usuario else None
    return {
        'csrf_token': session['csrf_token'],
        'current_user': usuario_publico
    }


@app.after_request
def agregar_cabeceras_seguras(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=()"
    )
    if request.endpoint and (
        request.endpoint.startswith("usuarios.")
        or request.endpoint == "auth.cambiar_contrasena"
    ):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.cli.command("upgrade-db")
def upgrade_db():
    """Aplica las migraciones versionadas de PostgreSQL."""
    try:
        aplicar_migraciones()
    except DatabaseMigrationError as error:
        app.logger.exception("Falló la actualización del esquema")
        raise click.ClickException(str(error)) from error
    click.echo("Migraciones aplicadas correctamente.")


@app.cli.command("create-admin")
def create_admin():
    """Crea la cuenta administradora inicial con contraseña protegida."""
    try:
        verificar_migraciones()
    except DatabaseMigrationError as error:
        raise click.ClickException(str(error)) from error

    nombre_usuario = click.prompt("Nombre de usuario").strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,80}", nombre_usuario):
        raise click.ClickException(
            "Usa de 3 a 80 caracteres: letras, números, punto, guion o guion bajo."
        )
    contrasena = click.prompt("Contraseña", hide_input=True, confirmation_prompt=True)
    if len(contrasena) < 14:
        raise click.ClickException("La contraseña debe tener al menos 14 caracteres.")
    if len(contrasena) > 128:
        raise click.ClickException("La contraseña no puede superar 128 caracteres.")

    try:
        crear_usuario_administrador(
            nombre_usuario,
            generate_password_hash(contrasena)
        )
    except ValueError as error:
        raise click.ClickException(str(error)) from error
    except Exception as error:
        app.logger.exception("No se pudo crear el administrador")
        raise click.ClickException("No se pudo crear el administrador.") from error
    click.echo("Cuenta administradora creada.")

if __name__ == '__main__':
    app.run(debug=app.config["DEBUG"])
