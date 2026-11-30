from flask import Blueprint, abort, current_app, g, render_template, request
from db import obtener_conexion, obtener_mecanicos
from psycopg2.extras import RealDictCursor

main_bp = Blueprint('main', __name__)

@main_bp.route('/')
def dashboard():
    mostrar_ocultos = request.args.get('ver_ocultos', '0') == '1'
    busqueda = request.args.get('buscar', '').strip()
    estado = request.args.get('estado', '').strip()
    usuario = g.current_user
    rol = usuario["rol"]
    mecanico_filtro = request.args.get("mecanico_id", "").strip()
    if rol == "mecanico":
        mecanico_filtro = str(usuario["id"])
    elif mecanico_filtro:
        try:
            mecanico_filtro = str(int(mecanico_filtro))
        except ValueError:
            abort(400, "El mecánico seleccionado no es válido.")
    try:
        conn = obtener_conexion()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        condicion_oculto = "TRUE" if mostrar_ocultos else "FALSE"
        query = f"""
            SELECT o.*, v.marca, v.modelo, v.chapa,
                   COALESCE(c.nombre || ' ' || c.apellido, 'Sin cliente registrado') AS cliente_nombre,
                   m.nombre_completo AS mecanico_nombre,
                   COALESCE((
                       SELECT SUM(p.monto)
                       FROM pagos p
                       WHERE p.orden_id = o.id AND p.estado = 'ACTIVO'
                   ), 0) AS pagado
            FROM ordenes_trabajo o
            JOIN vehiculos v ON o.vehiculo_id = v.id
            LEFT JOIN clientes c ON c.id = o.cliente_id
            LEFT JOIN usuarios m ON m.id = o.mecanico_id
            WHERE o.oculto = {condicion_oculto}
        """
        parametros = []
        if mecanico_filtro:
            query += " AND o.mecanico_id = %s"
            parametros.append(int(mecanico_filtro))
        if estado in ('Pendiente', 'En Proceso', 'Listo para retirar', 'Entregado', 'Finalizado'):
            query += " AND o.estado = %s"
            parametros.append(estado)
        if busqueda:
            query += """
                AND (
                    CAST(o.id AS TEXT) ILIKE %s OR v.chapa ILIKE %s
                    OR v.marca ILIKE %s OR v.modelo ILIKE %s
                    OR c.cedula ILIKE %s OR c.nombre ILIKE %s OR c.apellido ILIKE %s
                )
            """
            patron = f"%{busqueda}%"
            parametros.extend([patron, patron, patron, patron, patron, patron, patron])
        query += " ORDER BY o.id DESC"

        cursor.execute(query, parametros)
        ordenes = cursor.fetchall()

        if rol == "mecanico":
            cursor.execute("""
                SELECT
                    COUNT(*) FILTER (WHERE oculto = FALSE) AS activas,
                    COUNT(*) FILTER (WHERE oculto = FALSE AND estado = 'Pendiente') AS pendientes,
                    COUNT(*) FILTER (WHERE oculto = FALSE AND estado = 'En Proceso') AS en_proceso,
                    COUNT(*) FILTER (WHERE oculto = FALSE AND estado IN ('Listo para retirar', 'Entregado', 'Finalizado')) AS finalizadas
                FROM ordenes_trabajo
                WHERE mecanico_id = %s
            """, (usuario["id"],))
        else:
            cursor.execute("""
                SELECT
                    COUNT(*) FILTER (WHERE oculto = FALSE) AS activas,
                    COUNT(*) FILTER (WHERE oculto = FALSE AND estado = 'Pendiente') AS pendientes,
                    COUNT(*) FILTER (WHERE oculto = FALSE AND estado = 'En Proceso') AS en_proceso,
                    COUNT(*) FILTER (WHERE oculto = FALSE AND estado IN ('Listo para retirar', 'Entregado', 'Finalizado')) AS finalizadas
                FROM ordenes_trabajo
            """)
        metricas = cursor.fetchone()
        
        cursor.close()
        conn.close()
        mecanicos = obtener_mecanicos() if rol in {"admin", "cajero"} else []
        
        return render_template(
            'index.html',
            ordenes=ordenes,
            mostrar_ocultos=mostrar_ocultos,
            busqueda=busqueda,
            estado=estado,
            metricas=metricas,
            rol=rol,
            mecanicos=mecanicos,
            mecanico_filtro=mecanico_filtro
        )
    except Exception:
        current_app.logger.exception('No se pudo cargar el dashboard')
        return "No se pudo cargar el panel. Intenta nuevamente.", 500
