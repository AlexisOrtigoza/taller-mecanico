import importlib.util
import os
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

load_dotenv()

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_FILES = sorted(_MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.py"))
_MIGRATION_VERSIONS = [path.stem.split("_", 1)[0] for path in _MIGRATION_FILES]
_MIGRATION_LOCK_ID = 753109248


class DatabaseMigrationError(RuntimeError):
    pass


def obtener_conexion(para_migracion=False):
    usuario = os.getenv("DB_USER")
    contrasena = os.getenv("DB_PASS")
    if para_migracion:
        usuario = os.getenv("DB_MIGRATION_USER") or usuario
        contrasena = os.getenv("DB_MIGRATION_PASS") or contrasena
    if not usuario or not contrasena:
        raise RuntimeError("Configura DB_USER y DB_PASS en el entorno.")
    host = os.getenv("DB_HOST", "localhost").strip()
    sslmode = os.getenv("DB_SSLMODE")
    host_local = host.lower() in {"localhost", "127.0.0.1", "::1"}
    if not sslmode:
        sslmode = "disable" if host_local else "verify-full"
    if not host_local and sslmode != "verify-full":
        raise RuntimeError(
            "Las conexiones PostgreSQL remotas requieren DB_SSLMODE=verify-full."
        )
    opciones_ssl = {"sslmode": sslmode}
    certificado = os.getenv("DB_SSLROOTCERT")
    if certificado:
        opciones_ssl["sslrootcert"] = certificado
    return psycopg2.connect(
        host=host,
        database=os.getenv("DB_NAME", "taller-mecanico"),
        user=usuario,
        password=contrasena,
        port=os.getenv("DB_PORT", "5432"),
        connect_timeout=5,
        **opciones_ssl
    )


def aplicar_migraciones():
    conexion = None
    cursor = None
    bloqueado = False
    try:
        conexion = obtener_conexion(para_migracion=True)
        cursor = conexion.cursor()
        cursor.execute("SELECT pg_advisory_lock(%s)", (_MIGRATION_LOCK_ID,))
        bloqueado = True
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version VARCHAR(20) PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conexion.commit()

        for ruta in _MIGRATION_FILES:
            version = ruta.stem.split("_", 1)[0]
            cursor.execute(
                "SELECT 1 FROM schema_migrations WHERE version = %s",
                (version,)
            )
            if cursor.fetchone():
                continue

            spec = importlib.util.spec_from_file_location(
                "application_migration_" + version,
                ruta
            )
            if spec is None or spec.loader is None:
                raise DatabaseMigrationError(
                    f"No se pudo cargar la migración {ruta.name}."
                )
            migracion = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migracion)
            migracion.upgrade(cursor)
            cursor.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s)",
                (version,)
            )
            conexion.commit()
    except Exception as error:
        if conexion:
            conexion.rollback()
        raise DatabaseMigrationError(
            "La migración de base de datos falló; revisa el esquema y los logs."
        ) from error
    finally:
        if bloqueado and cursor and conexion:
            try:
                cursor.execute("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK_ID,))
                conexion.commit()
            except psycopg2.Error:
                conexion.rollback()
        if cursor:
            cursor.close()
        if conexion:
            conexion.close()


def verificar_migraciones():
    if not _MIGRATION_VERSIONS:
        raise DatabaseMigrationError("No hay migraciones instaladas.")
    conexion = None
    cursor = None
    try:
        conexion = obtener_conexion()
        cursor = conexion.cursor()
        cursor.execute("SELECT version FROM schema_migrations ORDER BY version")
        aplicadas = [fila[0] for fila in cursor.fetchall()]
        if aplicadas != _MIGRATION_VERSIONS:
            raise DatabaseMigrationError(
                "La base de datos no está actualizada. Ejecuta `flask --app app upgrade-db`."
            )
    except DatabaseMigrationError:
        raise
    except Exception as error:
        raise DatabaseMigrationError(
            "No se puede verificar el esquema; ejecuta las migraciones antes de iniciar."
        ) from error
    finally:
        if cursor:
            cursor.close()
        if conexion:
            conexion.close()


def obtener_usuario_por_nombre(nombre_usuario):
    conexion = obtener_conexion()
    cursor = conexion.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT id, nombre_usuario, nombre_completo, password_hash, activo,
                   rol, debe_cambiar_password, session_version
            FROM usuarios
            WHERE nombre_usuario = %s
        """, (nombre_usuario,))
        return cursor.fetchone()
    finally:
        cursor.close()
        conexion.close()


def obtener_usuario_activo(usuario_id):
    conexion = obtener_conexion()
    cursor = conexion.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT id, nombre_usuario, nombre_completo, password_hash,
                   rol, debe_cambiar_password, session_version
            FROM usuarios
            WHERE id = %s AND activo = TRUE
        """, (usuario_id,))
        return cursor.fetchone()
    finally:
        cursor.close()
        conexion.close()


def crear_usuario_administrador(nombre_usuario, password_hash):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("LOCK TABLE usuarios IN EXCLUSIVE MODE")
        cursor.execute("SELECT COUNT(*) FROM usuarios")
        if cursor.fetchone()[0]:
            raise ValueError("Ya existe una cuenta; el alta inicial es de un solo administrador.")
        cursor.execute("""
            INSERT INTO usuarios
                (nombre_usuario, nombre_completo, password_hash, rol,
                 activo, debe_cambiar_password)
            VALUES (%s, %s, %s, 'admin', TRUE, FALSE)
        """, (nombre_usuario, nombre_usuario, password_hash))
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def listar_usuarios():
    conexion = obtener_conexion()
    cursor = conexion.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT id, nombre_usuario, nombre_completo, rol, activo,
                   debe_cambiar_password, creado_en
            FROM usuarios
            ORDER BY nombre_completo, nombre_usuario
        """)
        return cursor.fetchall()
    finally:
        cursor.close()
        conexion.close()


def crear_usuario_operativo(nombre_usuario, nombre_completo, rol, password_hash):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("""
            INSERT INTO usuarios
                (nombre_usuario, nombre_completo, password_hash, rol,
                 activo, debe_cambiar_password)
            VALUES (%s, %s, %s, %s, TRUE, TRUE)
            RETURNING id
        """, (nombre_usuario, nombre_completo, password_hash, rol))
        usuario_id = cursor.fetchone()[0]
        conexion.commit()
        return usuario_id
    except psycopg2.errors.UniqueViolation as error:
        conexion.rollback()
        raise ValueError("Ese nombre de usuario ya está registrado.") from error
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def actualizar_usuario(usuario_id, nombre_completo, rol, activo):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("LOCK TABLE usuarios IN EXCLUSIVE MODE")
        cursor.execute("""
            SELECT rol, activo
            FROM usuarios
            WHERE id = %s
            FOR UPDATE
        """, (usuario_id,))
        usuario = cursor.fetchone()
        if not usuario:
            raise ValueError("La cuenta seleccionada no existe.")

        rol_actual, activo_actual = usuario
        if rol_actual == "admin" and activo_actual and (rol != "admin" or not activo):
            cursor.execute("""
                SELECT COUNT(*)
                FROM usuarios
                WHERE rol = 'admin' AND activo = TRUE AND id <> %s
            """, (usuario_id,))
            if cursor.fetchone()[0] == 0:
                raise ValueError("Debe quedar al menos un administrador activo.")

        cursor.execute("""
            UPDATE usuarios
            SET nombre_completo = %s, rol = %s, activo = %s,
                session_version = session_version + 1
            WHERE id = %s
        """, (nombre_completo, rol, activo, usuario_id))
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def restablecer_password_usuario(usuario_id, password_hash):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("""
            UPDATE usuarios
            SET password_hash = %s, debe_cambiar_password = TRUE,
                session_version = session_version + 1
            WHERE id = %s AND activo = TRUE
        """, (password_hash, usuario_id))
        if cursor.rowcount == 0:
            raise ValueError("La cuenta seleccionada no existe o está desactivada.")
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def cambiar_password_usuario(usuario_id, password_hash):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("""
            UPDATE usuarios
            SET password_hash = %s, debe_cambiar_password = FALSE,
                session_version = session_version + 1
            WHERE id = %s AND activo = TRUE
            RETURNING session_version
        """, (password_hash, usuario_id))
        if cursor.rowcount == 0:
            raise ValueError("La cuenta ya no está activa.")
        nueva_version = cursor.fetchone()[0]
        conexion.commit()
        return nueva_version
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def obtener_mecanicos():
    conexion = obtener_conexion()
    cursor = conexion.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT id, nombre_completo, activo
            FROM usuarios
            WHERE rol = 'mecanico'
            ORDER BY nombre_completo
        """)
        return cursor.fetchall()
    finally:
        cursor.close()
        conexion.close()


def acceso_temporalmente_bloqueado(clave):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("""
            SELECT fallos >= 5
               AND inicio_ventana >= CURRENT_TIMESTAMP - INTERVAL '15 minutes'
            FROM intentos_acceso
            WHERE clave = %s
        """, (clave,))
        resultado = cursor.fetchone()
        return bool(resultado and resultado[0])
    finally:
        cursor.close()
        conexion.close()


def registrar_fallo_acceso(clave):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("""
            DELETE FROM intentos_acceso
            WHERE inicio_ventana < CURRENT_TIMESTAMP - INTERVAL '1 day'
        """)
        cursor.execute("""
            INSERT INTO intentos_acceso (clave, inicio_ventana, fallos)
            VALUES (%s, CURRENT_TIMESTAMP, 1)
            ON CONFLICT (clave) DO UPDATE
            SET fallos = CASE
                    WHEN intentos_acceso.inicio_ventana
                        < CURRENT_TIMESTAMP - INTERVAL '15 minutes'
                    THEN 1
                    ELSE intentos_acceso.fallos + 1
                END,
                inicio_ventana = CASE
                    WHEN intentos_acceso.inicio_ventana
                        < CURRENT_TIMESTAMP - INTERVAL '15 minutes'
                    THEN CURRENT_TIMESTAMP
                    ELSE intentos_acceso.inicio_ventana
                END
        """, (clave,))
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def limpiar_fallos_acceso(clave):
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    try:
        cursor.execute("DELETE FROM intentos_acceso WHERE clave = %s", (clave,))
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()
