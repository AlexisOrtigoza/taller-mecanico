import os
import unittest
from decimal import Decimal
from unittest.mock import patch

os.environ["FLASK_DEBUG"] = "1"

from werkzeug.security import generate_password_hash

import app as application
import db as database


class FakeCursor:
    def execute(self, query, parameters=None):
        self.query = query
        self.parameters = parameters

    def fetchone(self):
        return {
            "id": 17,
            "estado": "Pendiente",
            "marca": "Toyota",
            "modelo": "Yaris",
            "chapa": "ABC123"
        }

    def close(self):
        pass


class FakeConnection:
    def cursor(self, cursor_factory=None):
        self.requested_cursor_factory = cursor_factory
        return FakeCursor()

    def close(self):
        pass


class RecordingCursor:
    def __init__(self, fetchone_values=(), fetchall_values=()):
        self.fetchone_values = list(fetchone_values)
        self.fetchall_values = list(fetchall_values)
        self.executed = []
        self.rowcount = 1

    def execute(self, query, parameters=None):
        self.executed.append((query, parameters))

    def fetchone(self):
        return self.fetchone_values.pop(0)

    def fetchall(self):
        return self.fetchall_values.pop(0)

    def close(self):
        pass


class RecordingConnection:
    def __init__(self, cursor):
        self.recording_cursor = cursor
        self.committed = False
        self.rolled_back = False

    def cursor(self, cursor_factory=None):
        self.requested_cursor_factory = cursor_factory
        return self.recording_cursor

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        pass


class SecurityTests(unittest.TestCase):
    def setUp(self):
        application.app.config.update(
            TESTING=True,
            SECRET_KEY="test-session-key",
            SESSION_COOKIE_SECURE=False
        )
        application.app.extensions.pop("database_schema_ready", None)
        self.schema_check = patch.object(application, "verificar_migraciones")
        self.schema_check.start()
        self.addCleanup(self.schema_check.stop)
        self.client = application.app.test_client()

    def authenticate_as(self, role, user_id=31, must_change_password=False):
        with self.client.session_transaction() as current_session:
            current_session["user_id"] = user_id
            current_session["session_version"] = 1
            current_session["csrf_token"] = "test-csrf-token"
        return {
            "id": user_id,
            "nombre_usuario": "empleado",
            "nombre_completo": "Empleado de prueba",
            "password_hash": generate_password_hash("Correct-Horse-Battery-42"),
            "rol": role,
            "debe_cambiar_password": must_change_password,
            "session_version": 1
        }

    def test_dashboard_redirects_to_login_without_session(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/auth/login")

    def test_post_requires_csrf_token(self):
        response = self.client.post("/auth/login", data={})

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Token CSRF", response.data)

    def test_login_rotates_session_and_sets_user_id(self):
        password = "Correct-Horse-Battery-42"
        response = self.client.get("/auth/login")
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as current_session:
            csrf_token = current_session["csrf_token"]

        with patch("blueprints.auth.acceso_temporalmente_bloqueado", return_value=False), \
             patch("blueprints.auth.limpiar_fallos_acceso"), \
             patch(
                 "blueprints.auth.obtener_usuario_por_nombre",
                 return_value={
                     "id": 9,
                     "nombre_usuario": "admin",
                     "password_hash": generate_password_hash(password),
                     "activo": True,
                     "session_version": 4
                 }
             ):
            response = self.client.post(
                "/auth/login",
                data={
                    "csrf_token": csrf_token,
                    "nombre_usuario": "admin",
                    "contrasena": password
                }
            )

        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as current_session:
            self.assertEqual(current_session["user_id"], 9)
            self.assertEqual(current_session["session_version"], 4)
            self.assertTrue(current_session.permanent)

    def test_login_is_throttled_after_repeated_failures(self):
        response = self.client.get("/auth/login")
        with self.client.session_transaction() as current_session:
            csrf_token = current_session["csrf_token"]

        with patch("blueprints.auth.acceso_temporalmente_bloqueado", return_value=True), \
             patch("blueprints.auth.obtener_usuario_por_nombre") as lookup:
            response = self.client.post(
                "/auth/login",
                data={
                    "csrf_token": csrf_token,
                    "nombre_usuario": "admin",
                    "contrasena": "incorrecta"
                }
            )

        self.assertEqual(response.status_code, 429)
        lookup.assert_not_called()

    def test_public_tracking_uses_token_and_exposes_only_basic_status(self):
        with patch(
            "blueprints.ordenes.obtener_conexion",
            return_value=FakeConnection()
        ):
            response = self.client.get("/ordenes/seguimiento/" + ("A" * 43))

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Toyota Yaris", response.data)
        self.assertIn(b"Pendiente", response.data)
        self.assertNotIn(b"Costo actual", response.data)
        self.assertNotIn(b"Sintoma", response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Robots-Tag"], "noindex, nofollow")

    def test_sequential_order_id_is_not_a_valid_tracking_token(self):
        response = self.client.get("/ordenes/seguimiento/17")

        self.assertEqual(response.status_code, 404)

    def test_security_headers_are_set(self):
        response = self.client.get("/auth/login")

        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")

    def test_cashier_cannot_open_staff_management_or_mutate_inventory(self):
        user = self.authenticate_as("cajero")
        with patch.object(application, "obtener_usuario_activo", return_value=user):
            staff_response = self.client.get("/usuarios/")
            inventory_response = self.client.post(
                "/repuestos",
                data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(staff_response.status_code, 403)
        self.assertEqual(inventory_response.status_code, 403)

    def test_admin_can_create_staff_account_and_receives_temporary_password(self):
        user = self.authenticate_as("admin")
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.usuarios.listar_usuarios", return_value=[]), \
             patch("blueprints.usuarios.crear_usuario_operativo", return_value=55) as create_user:
            response = self.client.post(
                "/usuarios/nuevo",
                data={
                    "csrf_token": "test-csrf-token",
                    "nombre_usuario": "mecanico1",
                    "nombre_completo": "Mecánico Uno",
                    "rol": "mecanico"
                }
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn(b"Contrase\xc3\xb1a temporal", response.data)
        self.assertIn(b"@mecanico1", response.data)
        create_user.assert_called_once()
        self.assertEqual(create_user.call_args.args[:3], ("mecanico1", "Mecánico Uno", "mecanico"))

    def test_admin_can_render_staff_management(self):
        user = self.authenticate_as("admin")
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.usuarios.listar_usuarios", return_value=[]):
            response = self.client.get("/usuarios/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn(b"Cuentas del personal", response.data)

    def test_mechanic_cannot_open_customer_records(self):
        user = self.authenticate_as("mecanico")
        with patch.object(application, "obtener_usuario_activo", return_value=user):
            response = self.client.get("/clientes/")

        self.assertEqual(response.status_code, 403)

    def test_temporary_password_requires_change_before_dashboard(self):
        user = self.authenticate_as("mecanico", must_change_password=True)
        with patch.object(application, "obtener_usuario_activo", return_value=user):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/auth/cambiar-contrasena")

    def test_user_can_change_temporary_password(self):
        user = self.authenticate_as("mecanico", must_change_password=True)
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.auth.cambiar_password_usuario", return_value=2) as change_password:
            response = self.client.post(
                "/auth/cambiar-contrasena",
                data={
                    "csrf_token": "test-csrf-token",
                    "contrasena_actual": "Correct-Horse-Battery-42",
                    "contrasena_nueva": "A-New-Longer-Password-123",
                    "confirmar": "A-New-Longer-Password-123"
                }
            )

        self.assertEqual(response.status_code, 302)
        change_password.assert_called_once()
        self.assertEqual(change_password.call_args.args[0], user["id"])
        with self.client.session_transaction() as current_session:
            self.assertEqual(current_session["user_id"], user["id"])
            self.assertEqual(current_session["session_version"], 2)

    def test_password_change_revokes_existing_session_version(self):
        user = self.authenticate_as("admin")
        user["session_version"] = 2
        with patch.object(application, "obtener_usuario_activo", return_value=user):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/auth/login")
        with self.client.session_transaction() as current_session:
            self.assertNotIn("user_id", current_session)

    def test_password_updates_increment_session_version(self):
        cursor = RecordingCursor(fetchone_values=[(7,)])
        connection = RecordingConnection(cursor)
        with patch("db.obtener_conexion", return_value=connection):
            version = database.cambiar_password_usuario(31, "password-hash")

        self.assertEqual(version, 7)
        self.assertTrue(connection.committed)
        self.assertIn("session_version = session_version + 1", cursor.executed[0][0])
        self.assertIn("RETURNING session_version", cursor.executed[0][0])

    def test_remote_postgres_rejects_unverified_ssl_modes(self):
        configuration = {
            "DB_HOST": "db.example.test",
            "DB_USER": "app",
            "DB_PASS": "secret",
            "DB_SSLMODE": "require"
        }
        with patch.dict(os.environ, configuration, clear=True), \
             patch("db.psycopg2.connect") as connect:
            with self.assertRaisesRegex(RuntimeError, "verify-full"):
                database.obtener_conexion()

        connect.assert_not_called()

    def test_remote_postgres_uses_verified_tls_and_ca(self):
        configuration = {
            "DB_HOST": "db.example.test",
            "DB_USER": "app",
            "DB_PASS": "secret",
            "DB_SSLMODE": "verify-full",
            "DB_SSLROOTCERT": r"C:\certs\postgres-ca.crt"
        }
        with patch.dict(os.environ, configuration, clear=True), \
             patch("db.psycopg2.connect") as connect:
            database.obtener_conexion()

        self.assertEqual(connect.call_args.kwargs["sslmode"], "verify-full")
        self.assertEqual(
            connect.call_args.kwargs["sslrootcert"],
            r"C:\certs\postgres-ca.crt"
        )

    def test_local_postgres_defaults_to_disabled_tls(self):
        configuration = {
            "DB_HOST": "localhost",
            "DB_USER": "app",
            "DB_PASS": "secret"
        }
        with patch.dict(os.environ, configuration, clear=True), \
             patch("db.psycopg2.connect") as connect:
            database.obtener_conexion()

        self.assertEqual(connect.call_args.kwargs["sslmode"], "disable")

    def test_password_change_page_renders_for_forced_change(self):
        user = self.authenticate_as("mecanico", must_change_password=True)
        with patch.object(application, "obtener_usuario_activo", return_value=user):
            response = self.client.get("/auth/cambiar-contrasena")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Debes establecer una contrase\xc3\xb1a personal", response.data)

    def test_mechanic_dashboard_is_scoped_to_assigned_orders(self):
        user = self.authenticate_as("mecanico", user_id=42)
        cursor = RecordingCursor(
            fetchone_values=[{
                "activas": 0,
                "pendientes": 0,
                "en_proceso": 0,
                "finalizadas": 0
            }],
            fetchall_values=[[]]
        )
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.main.obtener_conexion", return_value=RecordingConnection(cursor)):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("o.mecanico_id = %s", cursor.executed[0][0])
        self.assertEqual(cursor.executed[0][1], [42])
        self.assertIn("WHERE mecanico_id = %s", cursor.executed[1][0])
        self.assertEqual(cursor.executed[1][1], (42,))

    def test_admin_dashboard_renders_compact_order_controls(self):
        user = self.authenticate_as("admin")
        cursor = RecordingCursor(
            fetchone_values=[{
                "activas": 0,
                "pendientes": 0,
                "en_proceso": 0,
                "finalizadas": 0
            }],
            fetchall_values=[[]]
        )
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.main.obtener_conexion", return_value=RecordingConnection(cursor)), \
             patch("blueprints.main.obtener_mecanicos", return_value=[]):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Personal", response.data)
        self.assertIn(b"Cliente / veh\xc3\xadculo", response.data)
        self.assertIn(b"Listo para retirar", response.data)

    def test_cashier_can_render_order_form_with_mechanics(self):
        user = self.authenticate_as("cajero")
        form_data = {
            "vehiculos": [],
            "repuestos": [],
            "mecanicos": [{"id": 8, "nombre_completo": "Mecánico Ocho"}],
            "cliente_inicial": None,
            "vehiculo_inicial": None
        }
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes._cargar_datos_formulario_orden", return_value=form_data):
            response = self.client.get("/ordenes/nueva")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Mec\xc3\xa1nico asignado", response.data)
        self.assertIn(b"Mec\xc3\xa1nico Ocho", response.data)

    def test_new_order_has_inline_vehicle_registration_action(self):
        user = self.authenticate_as("cajero")
        form_data = {
            "vehiculos": [],
            "repuestos": [],
            "mecanicos": [],
            "cliente_inicial": None,
            "vehiculo_inicial": None
        }
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes._cargar_datos_formulario_orden", return_value=form_data):
            response = self.client.get("/ordenes/nueva")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Guardar y seleccionar veh\xc3\xadculo", response.data)

    def test_mechanic_cannot_read_another_mechanics_order_details(self):
        user = self.authenticate_as("mecanico", user_id=42)
        order = {
            "id": 17,
            "mecanico_id": 88,
            "fecha_ingreso": None
        }
        cursor = RecordingCursor(fetchone_values=[order])
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes.obtener_conexion", return_value=RecordingConnection(cursor)):
            response = self.client.get("/ordenes/detalle/17")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(len(cursor.executed), 1)

    def test_cashier_can_print_nonfiscal_receipt_with_calculated_total(self):
        user = self.authenticate_as("cajero")
        order = {
            "id": 17,
            "estado": "Finalizado",
            "fecha_ingreso": None,
            "sintoma": "Cambio de aceite",
            "kilometraje_ingreso": 120000,
            "marca": "Toyota",
            "modelo": "Yaris",
            "chapa": "ABC123",
            "anio": 2020,
            "cliente_nombre": "Ana",
            "cliente_apellido": "Gómez",
            "cliente_cedula": "1234567",
            "cliente_tel": "0981000000"
        }
        lines = [
            {
                "repuesto_nombre": "Aceite",
                "repuesto_descripcion": "",
                "cantidad": 2,
                "precio_unitario": Decimal("125000")
            },
            {
                "repuesto_nombre": "Mano de obra",
                "repuesto_descripcion": "",
                "cantidad": 1,
                "precio_unitario": Decimal("75000")
            }
        ]
        cursor = RecordingCursor(fetchone_values=[order], fetchall_values=[lines])
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes.obtener_conexion", return_value=RecordingConnection(cursor)):
            response = self.client.get("/ordenes/comprobante/17")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"no tiene validez fiscal", response.data)
        self.assertIn(b"no acredita pago", response.data)
        self.assertIn(b"250.000 Gs.", response.data)
        self.assertIn(b"325.000 Gs.", response.data)
        self.assertIn(b"Imprimir comprobante", response.data)

    def test_receipt_is_not_available_for_unfinished_orders(self):
        user = self.authenticate_as("cajero")
        cursor = RecordingCursor(fetchone_values=[{"estado": "En Proceso"}])
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes.obtener_conexion", return_value=RecordingConnection(cursor)):
            response = self.client.get("/ordenes/comprobante/17")

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Solo se pueden imprimir comprobantes", response.data)

    def test_mechanic_cannot_print_customer_receipts(self):
        user = self.authenticate_as("mecanico")
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes.obtener_conexion") as get_connection:
            response = self.client.get("/ordenes/comprobante/17")

        self.assertEqual(response.status_code, 403)
        get_connection.assert_not_called()

    def test_mechanic_can_change_status_of_assigned_order_only(self):
        user = self.authenticate_as("mecanico", user_id=42)
        cursor = RecordingCursor(fetchone_values=[(False, 42)])
        connection = RecordingConnection(cursor)
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes.obtener_conexion", return_value=connection):
            response = self.client.post(
                "/ordenes/estado/17",
                data={"csrf_token": "test-csrf-token", "nuevo_estado": "En Proceso"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(connection.committed)
        self.assertTrue(any("UPDATE ordenes_trabajo SET estado" in query for query, _ in cursor.executed))

    def test_mechanic_cannot_change_status_of_unassigned_order(self):
        user = self.authenticate_as("mecanico", user_id=42)
        cursor = RecordingCursor(fetchone_values=[(False, None)])
        connection = RecordingConnection(cursor)
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.ordenes.obtener_conexion", return_value=connection):
            response = self.client.post(
                "/ordenes/estado/17",
                data={"csrf_token": "test-csrf-token", "nuevo_estado": "En Proceso"}
            )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(connection.committed)
        self.assertFalse(any("UPDATE ordenes_trabajo SET estado" in query for query, _ in cursor.executed))

    def test_read_only_inventory_does_not_render_purchase_controls(self):
        user = self.authenticate_as("cajero")
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch(
                 "blueprints.repuestos._cargar_catalogo_lectura",
                 return_value=[(1, "Filtro", 2, 40000, "Aceite")]
             ):
            response = self.client.get("/repuestos")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Cat\xc3\xa1logo y existencias actuales", response.data)
        self.assertNotIn(b"Nuevo proveedor", response.data)
        self.assertNotIn(b"Costo unitario", response.data)

    def test_mechanic_cannot_open_cash_register(self):
        user = self.authenticate_as("mecanico")
        with patch.object(application, "obtener_usuario_activo", return_value=user), \
             patch("blueprints.caja.obtener_conexion") as get_connection:
            response = self.client.get("/caja")

        self.assertEqual(response.status_code, 403)
        get_connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
