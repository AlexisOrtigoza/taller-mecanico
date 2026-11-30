import re
import secrets

from flask import Blueprint, abort, current_app, g, make_response, redirect, render_template, request, url_for, flash
from werkzeug.security import generate_password_hash

from db import (
    actualizar_usuario,
    crear_usuario_operativo,
    listar_usuarios,
    restablecer_password_usuario,
)

usuarios_bp = Blueprint("usuarios", __name__)
ROLES = {"admin", "cajero", "mecanico"}


def _renderizar_usuarios(error=None, temporary_password=None, status=200, usuarios=None):
    if usuarios is None:
        try:
            usuarios = listar_usuarios()
        except Exception:
            current_app.logger.exception("No se pudo cargar la administración de usuarios")
            abort(503, "No se pudo cargar la administración de usuarios.")
    response = make_response(render_template(
        "usuarios.html",
        usuarios=usuarios,
        error=error,
        temporary_password=temporary_password,
        roles=ROLES
    ), status)
    response.headers["Cache-Control"] = "no-store"
    return response


@usuarios_bp.route("/")
def lista_usuarios():
    return _renderizar_usuarios()


@usuarios_bp.route("/nuevo", methods=["POST"])
def nuevo_usuario():
    nombre_usuario = request.form.get("nombre_usuario", "").strip().lower()
    nombre_completo = request.form.get("nombre_completo", "").strip()
    rol = request.form.get("rol", "").strip()
    if not re.fullmatch(r"[a-z0-9._-]{3,80}", nombre_usuario):
        return _renderizar_usuarios(
            "El usuario debe tener de 3 a 80 caracteres: letras, números, punto, guion o guion bajo.",
            status=400
        )
    if not 2 <= len(nombre_completo) <= 120:
        return _renderizar_usuarios("El nombre completo debe tener entre 2 y 120 caracteres.", status=400)
    if rol not in ROLES:
        return _renderizar_usuarios("Selecciona un rol válido.", status=400)

    try:
        usuarios = listar_usuarios()
    except Exception:
        current_app.logger.exception("No se pudo cargar la administración de usuarios")
        abort(503, "No se pudo cargar la administración de usuarios.")

    temporary_password = secrets.token_urlsafe(18)
    try:
        usuario_id = crear_usuario_operativo(
            nombre_usuario,
            nombre_completo,
            rol,
            generate_password_hash(temporary_password)
        )
    except ValueError as error:
        return _renderizar_usuarios(str(error), status=400, usuarios=usuarios)
    except Exception:
        current_app.logger.exception("No se pudo crear la cuenta de personal")
        abort(503, "No se pudo crear la cuenta de personal.")
    usuarios.append({
        "id": usuario_id,
        "nombre_usuario": nombre_usuario,
        "nombre_completo": nombre_completo,
        "rol": rol,
        "activo": True,
        "debe_cambiar_password": True,
        "creado_en": None
    })
    usuarios.sort(key=lambda usuario: (usuario["nombre_completo"], usuario["nombre_usuario"]))
    return _renderizar_usuarios(
        temporary_password=temporary_password,
        status=201,
        usuarios=usuarios
    )


@usuarios_bp.route("/<int:usuario_id>/actualizar", methods=["POST"])
def actualizar_usuario_route(usuario_id):
    nombre_completo = request.form.get("nombre_completo", "").strip()
    rol = request.form.get("rol", "").strip()
    activo = request.form.get("activo") == "on"
    if not 2 <= len(nombre_completo) <= 120 or rol not in ROLES:
        return _renderizar_usuarios("Revisa el nombre y el rol de la cuenta.", status=400)
    if usuario_id == g.current_user["id"] and (not activo or rol != "admin"):
        return _renderizar_usuarios(
            "No puedes desactivar tu propia cuenta ni cambiar tu propio rol.",
            status=400
        )
    try:
        actualizar_usuario(usuario_id, nombre_completo, rol, activo)
    except ValueError as error:
        return _renderizar_usuarios(str(error), status=400)
    except Exception:
        current_app.logger.exception("No se pudo actualizar la cuenta de personal")
        abort(503, "No se pudo actualizar la cuenta de personal.")
    flash("La cuenta fue actualizada.", "success")
    return redirect(url_for("usuarios.lista_usuarios"))


@usuarios_bp.route("/<int:usuario_id>/restablecer", methods=["POST"])
def restablecer_password_route(usuario_id):
    try:
        usuarios = listar_usuarios()
    except Exception:
        current_app.logger.exception("No se pudo cargar la administración de usuarios")
        abort(503, "No se pudo cargar la administración de usuarios.")
    usuario_actualizado = next(
        (usuario for usuario in usuarios if usuario["id"] == usuario_id and usuario["activo"]),
        None
    )
    if not usuario_actualizado:
        return _renderizar_usuarios(
            "La cuenta seleccionada no existe o está desactivada.",
            status=400,
            usuarios=usuarios
        )
    temporary_password = secrets.token_urlsafe(18)
    try:
        restablecer_password_usuario(
            usuario_id,
            generate_password_hash(temporary_password)
        )
    except ValueError as error:
        return _renderizar_usuarios(str(error), status=400, usuarios=usuarios)
    except Exception:
        current_app.logger.exception("No se pudo restablecer la contraseña")
        abort(503, "No se pudo restablecer la contraseña.")
    usuario_actualizado["debe_cambiar_password"] = True
    return _renderizar_usuarios(
        temporary_password=temporary_password,
        usuarios=usuarios
    )
