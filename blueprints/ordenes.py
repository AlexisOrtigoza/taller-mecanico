from decimal import Decimal, InvalidOperation
import secrets

from flask import Blueprint, current_app, g, make_response, render_template, request, redirect, url_for, abort, flash
from db import obtener_conexion
from psycopg2.extras import RealDictCursor
from werkzeug.exceptions import HTTPException

ordenes_bp = Blueprint('ordenes', __name__)


def _id_opcional(valor):
    try:
        return int(valor) if valor else None
    except (TypeError, ValueError):
        return None


def _formatear_guaranies(importe):
    texto = format(importe, ",f")
    if "." in texto:
        entero, decimales = texto.rsplit(".", 1)
        decimales = decimales.rstrip("0")
        if decimales:
            return f"{entero.replace(',', '.')},{decimales}"
        texto = entero
    return texto.replace(",", ".")


def _cargar_datos_formulario_orden(cliente_id=None, vehiculo_id=None):
    conn = obtener_conexion()
    cursor = conn.cursor()
    cursor_detalle = None
    try:
        cursor.execute("""
            SELECT v.id, v.marca, v.modelo, v.chapa,
                   COALESCE(
                       (SELECT string_agg(c.nombre || ' ' || c.apellido, ', ')
                        FROM vehiculo_clientes vc JOIN clientes c ON c.id = vc.cliente_id
                        WHERE vc.vehiculo_id = v.id),
                       'Sin cliente registrado'
                   )
            FROM vehiculos v
            ORDER BY v.id DESC
        """)
        vehiculos = cursor.fetchall()
        cursor.execute("""
            SELECT id, nombre, stock_actual, precio_unitario, COALESCE(descripcion, '')
            FROM repuestos
            ORDER BY nombre
        """)
        repuestos = cursor.fetchall()

        cursor_detalle = conn.cursor(cursor_factory=RealDictCursor)
        cursor_detalle.execute("""
            SELECT id, nombre_completo
            FROM usuarios
            WHERE rol = 'mecanico' AND activo = TRUE
            ORDER BY nombre_completo
        """)
        mecanicos = cursor_detalle.fetchall()
        cliente_inicial = None
        vehiculo_inicial = None
        if cliente_id:
            cursor_detalle.execute(
                "SELECT id, cedula, nombre, apellido FROM clientes WHERE id = %s",
                (cliente_id,)
            )
            cliente_inicial = cursor_detalle.fetchone()
        if vehiculo_id:
            cursor_detalle.execute("""
                SELECT id, marca, modelo, chapa, kilometraje
                FROM vehiculos WHERE id = %s
            """, (vehiculo_id,))
            vehiculo_inicial = cursor_detalle.fetchone()
        return {
            'vehiculos': vehiculos,
            'repuestos': repuestos,
            'mecanicos': mecanicos,
            'cliente_inicial': cliente_inicial,
            'vehiculo_inicial': vehiculo_inicial
        }
    finally:
        if cursor_detalle:
            cursor_detalle.close()
        cursor.close()
        conn.close()


def _renderizar_orden_con_error(mensaje):
    form = request.form
    cliente_id = form.get('cliente_id', '')
    vehiculo_id = form.get('vehiculo_id', '')
    try:
        datos = _cargar_datos_formulario_orden(
            _id_opcional(cliente_id),
            _id_opcional(vehiculo_id)
        )
    except Exception:
        current_app.logger.exception('No se pudo recargar el formulario de orden')
        datos = {
            'vehiculos': [],
            'repuestos': [],
            'mecanicos': [],
            'cliente_inicial': None,
            'vehiculo_inicial': None
        }

    repuesto_ids = form.getlist('repuesto_id[]')
    cantidades = form.getlist('cantidad[]')
    precios = form.getlist('precio_unitario[]')
    cantidad_lineas = max(len(repuesto_ids), len(cantidades), len(precios), 1)
    lineas_orden = [
        {
            'repuesto_id': repuesto_ids[i] if i < len(repuesto_ids) else '',
            'cantidad': cantidades[i] if i < len(cantidades) else '1',
            'precio_unitario': precios[i] if i < len(precios) else '0'
        }
        for i in range(cantidad_lineas)
    ]
    vehiculo_nuevo_inicial = {
        'chapa': form.get('chapa', ''),
        'marca': form.get('marca', ''),
        'modelo': form.get('modelo', ''),
        'anio': form.get('anio', ''),
        'kilometraje': form.get('kilometraje', '')
    }
    return render_template(
        'nueva_orden.html',
        **datos,
        error=mensaje,
        sintoma_inicial=form.get('sintoma', ''),
        mecanico_id_inicial=form.get('mecanico_id', ''),
        lineas_orden=lineas_orden,
        cliente_id_inicial=cliente_id,
        vehiculo_id_inicial=vehiculo_id,
        kilometraje_ingreso_inicial=form.get('kilometraje_ingreso', ''),
        modo_busqueda_inicial='ci',
        chapa_inicial=form.get('busqueda_chapa', '') or form.get('chapa', ''),
        busqueda_inicial=form.get('busqueda_ingreso', ''),
        vehiculo_nuevo_inicial=not vehiculo_id and any(vehiculo_nuevo_inicial.values()),
        vehiculo_nuevo=vehiculo_nuevo_inicial
    )


@ordenes_bp.route('/nueva', methods=['GET', 'POST'])
def nueva_orden():
    if request.method == 'POST':
        vehiculo_id = request.form.get('vehiculo_id') or None
        cliente_id_registro = request.form.get('cliente_id') or None
        mecanico_formulario = request.form.get('mecanico_id', '').strip()
        sintoma = request.form.get('sintoma')
        lista_repuestos = request.form.getlist('repuesto_id[]')
        lista_cantidades = request.form.getlist('cantidad[]')
        lista_precios = request.form.getlist('precio_unitario[]')

        if not sintoma or not sintoma.strip():
            return _renderizar_orden_con_error('Debe indicar el síntoma.')
        if (
            len(lista_repuestos) != len(lista_cantidades)
            or len(lista_repuestos) != len(lista_precios)
        ):
            return _renderizar_orden_con_error('Los datos de repuestos no son válidos.')
        if not lista_repuestos:
            return _renderizar_orden_con_error('Debe agregar al menos un repuesto o servicio.')

        kilometraje_formulario = request.form.get(
            'kilometraje_ingreso' if vehiculo_id else 'kilometraje'
        )
        try:
            kilometraje_ingreso = int(kilometraje_formulario)
        except (TypeError, ValueError):
            return _renderizar_orden_con_error('Debe indicar el kilometraje actual del vehículo.')
        if kilometraje_ingreso < 0:
            return _renderizar_orden_con_error('El kilometraje no puede ser negativo.')

        conn = None
        cursor = None
        try:
            conn = obtener_conexion()
            cursor = conn.cursor()
            vehiculo_nuevo = False
            mecanico_id = None
            if mecanico_formulario:
                try:
                    mecanico_id = int(mecanico_formulario)
                    if mecanico_id <= 0:
                        raise ValueError
                except ValueError:
                    abort(400, 'El mecánico asignado no es válido.')
                cursor.execute("""
                    SELECT id FROM usuarios
                    WHERE id = %s AND rol = 'mecanico' AND activo = TRUE
                """, (mecanico_id,))
                if not cursor.fetchone():
                    abort(400, 'El mecánico seleccionado no está activo.')

            if cliente_id_registro:
                try:
                    cliente_id_registro = int(cliente_id_registro)
                    if cliente_id_registro <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    abort(400, 'El cliente seleccionado no es válido.')
                cursor.execute("SELECT id FROM clientes WHERE id = %s", (cliente_id_registro,))
                if not cursor.fetchone():
                    abort(400, 'El cliente seleccionado ya no existe.')

            if vehiculo_id:
                try:
                    vehiculo_id = int(vehiculo_id)
                    if vehiculo_id <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    abort(400, 'El vehículo seleccionado no es válido.')

            if not vehiculo_id:
                marca = request.form.get('marca', '').strip()
                modelo = request.form.get('modelo', '').strip()
                chapa = request.form.get('chapa', '').strip()
                anio = request.form.get('anio') or None
                if not marca or not modelo or not chapa:
                    abort(400, 'Debe indicar marca, modelo y chapa del vehiculo')

                cursor.execute("""
                    SELECT id FROM vehiculos
                    WHERE UPPER(REPLACE(REPLACE(chapa, ' ', ''), '-', '')) =
                          UPPER(REPLACE(REPLACE(%s, ' ', ''), '-', ''))
                    LIMIT 1
                """, (chapa,))
                existente = cursor.fetchone()
                if existente:
                    vehiculo_id = existente[0]
                else:
                    cursor.execute(
                        "INSERT INTO vehiculos (cliente_id, marca, modelo, anio, chapa, kilometraje) "
                        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                        (None, marca, modelo, anio, chapa, kilometraje_ingreso)
                    )
                    vehiculo_id = cursor.fetchone()[0]
                    vehiculo_nuevo = True

            if not vehiculo_nuevo:
                cursor.execute("SELECT kilometraje FROM vehiculos WHERE id = %s FOR UPDATE", (vehiculo_id,))
                lectura_anterior = cursor.fetchone()
                if not lectura_anterior:
                    abort(400, 'El vehículo seleccionado ya no existe.')
                if lectura_anterior[0] is not None and kilometraje_ingreso < lectura_anterior[0]:
                    abort(400, 'El kilometraje nuevo no puede ser menor al último registrado.')
                cursor.execute(
                    "UPDATE vehiculos SET kilometraje = %s WHERE id = %s",
                    (kilometraje_ingreso, vehiculo_id)
                )

            if cliente_id_registro:
                cursor.execute("""
                    INSERT INTO vehiculo_clientes (vehiculo_id, cliente_id)
                    VALUES (%s, %s)
                    ON CONFLICT (vehiculo_id, cliente_id) DO NOTHING
                """, (vehiculo_id, cliente_id_registro))

            tracking_token = secrets.token_urlsafe(32)
            query_ot = """
                INSERT INTO ordenes_trabajo
                    (vehiculo_id, cliente_id, sintoma, estado, kilometraje_ingreso,
                     tracking_token, mecanico_id)
                VALUES (%s, %s, %s, 'Pendiente', %s, %s, %s)
                RETURNING id
            """
            cursor.execute(
                query_ot,
                (
                    vehiculo_id, cliente_id_registro, sintoma, kilometraje_ingreso,
                    tracking_token, mecanico_id
                )
            )
            orden_id = cursor.fetchone()[0]
            
            costo_acumulado = Decimal('0')
            for i in range(len(lista_repuestos)):
                repuesto_id = lista_repuestos[i]
                try:
                    cantidad = int(lista_cantidades[i])
                except (TypeError, ValueError):
                    abort(400, 'Cantidad inválida')
                if cantidad <= 0:
                    abort(400, 'La cantidad debe ser mayor a cero')

                cursor.execute(
                    "SELECT nombre, stock_actual, precio_unitario, COALESCE(descripcion, '') "
                    "FROM repuestos WHERE id = %s FOR UPDATE",
                    (repuesto_id,)
                )
                repuesto = cursor.fetchone()
                if not repuesto:
                    abort(400, 'El repuesto seleccionado ya no existe')
                try:
                    precio_unitario = Decimal(str(repuesto[2]))
                except (InvalidOperation, TypeError):
                    abort(400, 'El precio del repuesto en el catálogo no es válido')
                if not precio_unitario.is_finite() or precio_unitario < 0:
                    abort(400, 'El precio del repuesto en el catálogo no es válido')
                es_servicio = 'servicio' in repuesto[0].lower() or 'mano de obra' in repuesto[0].lower()
                if es_servicio:
                    try:
                        precio_unitario = Decimal(str(lista_precios[i]))
                    except (InvalidOperation, TypeError):
                        abort(400, 'El precio del servicio no es válido')
                    if not precio_unitario.is_finite() or precio_unitario < 0:
                        abort(400, 'El precio del servicio no puede ser negativo')
                if not es_servicio and repuesto[1] < cantidad:
                    abort(400, f"Stock insuficiente para {repuesto[0]}: disponible {repuesto[1]}")

                subtotal = cantidad * precio_unitario
                costo_acumulado += subtotal
                cursor.execute("""
                    INSERT INTO detalle_orden
                        (orden_id, repuesto_id, repuesto_nombre, repuesto_descripcion,
                         cantidad, precio_unitario)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """, (
                    orden_id, repuesto_id, repuesto[0], repuesto[3], cantidad, precio_unitario
                ))
                if not es_servicio:
                    cursor.execute("UPDATE repuestos SET stock_actual = stock_actual - %s WHERE id = %s", (cantidad, repuesto_id))
                    cursor.execute("""
                        INSERT INTO movimientos_stock
                            (repuesto_id, repuesto_nombre, tipo, cantidad, motivo, orden_id)
                        VALUES (%s, %s, 'SALIDA', %s, %s, %s)
                    """, (
                        repuesto_id, repuesto[0], -cantidad,
                        f'Consumo por orden #{orden_id}', orden_id
                    ))
            
            cursor.execute("UPDATE ordenes_trabajo SET costo_total = %s WHERE id = %s", (costo_acumulado, orden_id))
            conn.commit()
            flash(f'Orden #{orden_id} creada correctamente.', 'success')
            return redirect(url_for('main.dashboard'))
        except HTTPException as error:
            if conn:
                conn.rollback()
            return _renderizar_orden_con_error(error.description)
        except Exception:
            if conn:
                conn.rollback()
            current_app.logger.exception('Error al registrar la orden')
            return _renderizar_orden_con_error(
                'No se pudo registrar la orden. Revisa los datos e intenta nuevamente.'
            )
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    cliente_id_inicial = _id_opcional(request.args.get('cliente_id'))
    vehiculo_id_inicial = _id_opcional(request.args.get('vehiculo_id'))
    try:
        datos = _cargar_datos_formulario_orden(cliente_id_inicial, vehiculo_id_inicial)
    except Exception:
        current_app.logger.exception('No se pudo cargar el formulario de orden')
        datos = {
            'vehiculos': [],
            'repuestos': [],
            'mecanicos': [],
            'cliente_inicial': None,
            'vehiculo_inicial': None
        }
    return render_template(
        'nueva_orden.html',
        **datos,
        error=None,
        sintoma_inicial='',
        lineas_orden=[{'repuesto_id': '', 'cantidad': '1', 'precio_unitario': '0'}],
        cliente_id_inicial=request.args.get('cliente_id', ''),
        vehiculo_id_inicial=request.args.get('vehiculo_id', ''),
        kilometraje_ingreso_inicial='',
        modo_busqueda_inicial=request.args.get('modo_busqueda', 'ci'),
        chapa_inicial=request.args.get('chapa', ''),
        busqueda_inicial=request.args.get('busqueda', ''),
        mecanico_id_inicial=request.args.get('mecanico_id', ''),
        vehiculo_nuevo_inicial=False,
        vehiculo_nuevo={'chapa': '', 'marca': '', 'modelo': '', 'anio': '', 'kilometraje': ''}
    )


@ordenes_bp.route('/buscar-clientes')
def buscar_clientes():
    termino = request.args.get('q', '').strip()
    if len(termino) < 1:
        return {"clientes": []}
    try:
        conn = obtener_conexion()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("""
            SELECT id, cedula, nombre, apellido, telefono
            FROM clientes
            WHERE cedula ILIKE %s OR nombre ILIKE %s OR apellido ILIKE %s
            ORDER BY apellido, nombre
            LIMIT 10
        """, (f"%{termino}%", f"%{termino}%", f"%{termino}%"))
        clientes = cursor.fetchall()
        cursor.close()
        conn.close()
        return {"clientes": clientes}
    except Exception:
        current_app.logger.exception('No se pudo buscar clientes')
        return {"error": "No se pudo realizar la búsqueda.", "clientes": []}, 500


@ordenes_bp.route('/buscar-vehiculos')
def buscar_vehiculos():
    termino = request.args.get('q', '').strip()
    if len(termino) < 1:
        return {"vehiculos": []}
    try:
        conn = obtener_conexion()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("""
            SELECT v.id, v.marca, v.modelo, v.chapa, v.anio, v.kilometraje,
                   COALESCE(string_agg(DISTINCT c.nombre || ' ' || c.apellido, ', '), 'Sin cliente registrado') AS clientes
            FROM vehiculos v
            LEFT JOIN vehiculo_clientes vc ON vc.vehiculo_id = v.id
            LEFT JOIN clientes c ON c.id = vc.cliente_id
            WHERE v.chapa ILIKE %s OR v.marca ILIKE %s OR v.modelo ILIKE %s
            GROUP BY v.id
            ORDER BY v.id DESC
            LIMIT 10
        """, (f"%{termino}%", f"%{termino}%", f"%{termino}%"))
        vehiculos = cursor.fetchall()
        cursor.close()
        conn.close()
        return {"vehiculos": vehiculos}
    except Exception:
        current_app.logger.exception('No se pudo buscar vehículos')
        return {"error": "No se pudo realizar la búsqueda.", "vehiculos": []}, 500


@ordenes_bp.route('/vehiculos-cliente/<int:cliente_id>')
def vehiculos_cliente(cliente_id):
    try:
        conn = obtener_conexion()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("""
            SELECT v.id, v.marca, v.modelo, v.chapa, v.anio, v.kilometraje
            FROM vehiculos v
            JOIN vehiculo_clientes vc ON vc.vehiculo_id = v.id
            WHERE vc.cliente_id = %s
            ORDER BY v.id DESC
        """, (cliente_id,))
        vehiculos = cursor.fetchall()
        cursor.close()
        conn.close()
        return {"vehiculos": vehiculos}
    except Exception:
        current_app.logger.exception('No se pudieron cargar los vehículos del cliente')
        return {"error": "No se pudieron cargar los vehículos.", "vehiculos": []}, 500


@ordenes_bp.route('/asignar/<int:orden_id>', methods=['POST'])
def asignar_mecanico(orden_id):
    mecanico_formulario = request.form.get('mecanico_id', '').strip()
    mecanico_id = None
    if mecanico_formulario:
        try:
            mecanico_id = int(mecanico_formulario)
            if mecanico_id <= 0:
                raise ValueError
        except ValueError:
            abort(400, 'El mecánico asignado no es válido.')

    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT oculto, mecanico_id FROM ordenes_trabajo WHERE id = %s FOR UPDATE",
            (orden_id,)
        )
        orden = cursor.fetchone()
        if not orden:
            abort(404)
        if orden[0]:
            abort(400, 'No se puede cambiar la asignación de una orden archivada.')
        if mecanico_id is not None:
            cursor.execute("""
                SELECT id FROM usuarios
                WHERE id = %s AND rol = 'mecanico'
                  AND (activo = TRUE OR id = %s)
            """, (mecanico_id, orden[1]))
            if not cursor.fetchone():
                abort(400, 'El mecánico seleccionado no está activo.')
        cursor.execute(
            "UPDATE ordenes_trabajo SET mecanico_id = %s WHERE id = %s",
            (mecanico_id, orden_id)
        )
        conn.commit()
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo asignar el mecánico a la orden')
        flash('No se pudo guardar la asignación.', 'error')
        return redirect(url_for('main.dashboard'))
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    flash('Asignación de mecánico guardada.', 'success')
    return redirect(url_for('main.dashboard'))


@ordenes_bp.route('/estado/<int:orden_id>', methods=['POST'])
def cambiar_estado_orden(orden_id):
    nuevo_estado = request.form.get('nuevo_estado')
    estados_validos = {
        'Pendiente', 'En Proceso', 'Listo para retirar', 'Entregado', 'Finalizado'
    }
    if nuevo_estado not in estados_validos:
        abort(400, 'Estado invalido')
    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT oculto, mecanico_id FROM ordenes_trabajo WHERE id = %s FOR UPDATE",
            (orden_id,)
        )
        orden = cursor.fetchone()
        if not orden:
            abort(404)
        if g.current_user["rol"] == "mecanico" and orden[1] != g.current_user["id"]:
            abort(404)
        if orden[0]:
            abort(403, "No se puede modificar una orden archivada.")
        cursor.execute("UPDATE ordenes_trabajo SET estado = %s WHERE id = %s", (nuevo_estado, orden_id))
        conn.commit()
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo cambiar el estado de la orden')
        flash('No se pudo actualizar el estado de la orden.', 'error')
        return redirect(url_for('main.dashboard'))
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return redirect(url_for('main.dashboard'))

@ordenes_bp.route('/ocultar/<int:id>', methods=['POST'])
def ocultar_orden(id):
    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        cursor.execute("SELECT estado FROM ordenes_trabajo WHERE id = %s", (id,))
        orden = cursor.fetchone()
        if not orden or orden[0] not in {'Entregado', 'Listo para retirar', 'Finalizado'}:
            return "Solo se pueden archivar órdenes entregadas o listas para retirar", 400
        cursor.execute("UPDATE ordenes_trabajo SET oculto = TRUE WHERE id = %s", (id,))
        conn.commit()
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo archivar la orden')
        flash('No se pudo archivar la orden.', 'error')
        return redirect(url_for('main.dashboard'))
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return redirect(url_for('main.dashboard'))

@ordenes_bp.route('/detalle/<int:id>')
def obtener_detalle_orden(id):
    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        query_cabecera = """
            SELECT o.*, v.marca, v.modelo, v.chapa, v.anio, v.kilometraje,
                   COALESCE(c.nombre, 'Sin cliente registrado') AS cliente_nombre,
                   COALESCE(c.apellido, '') AS cliente_apellido,
                   c.telefono AS cliente_tel,
                   COALESCE((
                       SELECT SUM(p.monto)
                       FROM pagos p
                       WHERE p.orden_id = o.id AND p.estado = 'ACTIVO'
                   ), 0) AS pagado
            FROM ordenes_trabajo o
            JOIN vehiculos v ON o.vehiculo_id = v.id
            LEFT JOIN clientes c ON c.id = o.cliente_id
            WHERE o.id = %s
        """
        cursor.execute(query_cabecera, (id,))
        orden = cursor.fetchone()
        if not orden:
            return {"error": "Orden no encontrada"}, 404
        if (
            g.current_user["rol"] == "mecanico"
            and orden["mecanico_id"] != g.current_user["id"]
        ):
            return {"error": "Orden no encontrada"}, 404
        cursor.execute("""
            SELECT d.id, d.orden_id, d.repuesto_id, d.cantidad, d.precio_unitario,
                   COALESCE(d.repuesto_descripcion, '') AS repuesto_descripcion,
                   COALESCE(d.repuesto_nombre, r.nombre) AS repuesto_nombre
            FROM detalle_orden d
            JOIN repuestos r ON d.repuesto_id = r.id
            WHERE d.orden_id = %s
        """, (id,))
        repuestos = cursor.fetchall()
        if orden['fecha_ingreso']:
            orden['fecha_ingreso'] = orden['fecha_ingreso'].strftime('%d/%m/%Y %H:%M')
        return {"orden": orden, "repuestos": repuestos}
    except Exception:
        current_app.logger.exception('No se pudo cargar el detalle de la orden')
        return {"error": "No se pudo cargar el detalle de la orden."}, 500
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


@ordenes_bp.route('/comprobante/<int:orden_id>')
def imprimir_comprobante(orden_id):
    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("""
            SELECT o.id, o.estado, o.fecha_ingreso, o.sintoma,
                   o.kilometraje_ingreso,
                   v.marca, v.modelo, v.chapa, v.anio,
                   COALESCE(c.nombre, 'Sin cliente registrado') AS cliente_nombre,
                   COALESCE(c.apellido, '') AS cliente_apellido,
                   c.cedula AS cliente_cedula,
                   c.telefono AS cliente_tel
            FROM ordenes_trabajo o
            JOIN vehiculos v ON v.id = o.vehiculo_id
            LEFT JOIN clientes c ON c.id = o.cliente_id
            WHERE o.id = %s
        """, (orden_id,))
        orden = cursor.fetchone()
        if not orden:
            abort(404)
        if orden["estado"] not in {"Listo para retirar", "Entregado", "Finalizado"}:
            abort(400, "Solo se pueden imprimir comprobantes de órdenes terminadas.")

        cursor.execute("""
            SELECT COALESCE(d.repuesto_nombre, r.nombre) AS repuesto_nombre,
                   COALESCE(d.repuesto_descripcion, '') AS repuesto_descripcion,
                   d.cantidad, d.precio_unitario
            FROM detalle_orden d
            LEFT JOIN repuestos r ON r.id = d.repuesto_id
            WHERE d.orden_id = %s
            ORDER BY d.id
        """, (orden_id,))
        lineas = cursor.fetchall()
        total = Decimal("0")
        for linea in lineas:
            cantidad = int(linea["cantidad"])
            precio_unitario = Decimal(str(linea["precio_unitario"]))
            if cantidad <= 0 or not precio_unitario.is_finite() or precio_unitario < 0:
                raise ValueError("Los importes del detalle de la orden no son válidos.")
            subtotal = cantidad * precio_unitario
            total += subtotal
            linea["subtotal_formateado"] = _formatear_guaranies(subtotal)
            linea["precio_unitario_formateado"] = _formatear_guaranies(precio_unitario)

        return render_template(
            "comprobante_orden.html",
            orden=orden,
            lineas=lineas,
            total_formateado=_formatear_guaranies(total)
        )
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("No se pudo generar el comprobante de la orden")
        abort(500, "No se pudo generar el comprobante.")
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


@ordenes_bp.route('/seguimiento/<token>')
def seguimiento_orden(token):
    if len(token) != 43 or any(
        caracter not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-'
        for caracter in token
    ):
        return render_template('seguimiento.html', orden=None), 404

    try:
        conn = obtener_conexion()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("""
            SELECT o.id, o.estado, v.marca, v.modelo, v.chapa
            FROM ordenes_trabajo o
            JOIN vehiculos v ON o.vehiculo_id = v.id
            WHERE o.tracking_token = %s AND o.oculto = FALSE
        """, (token,))
        orden = cursor.fetchone()
        cursor.close()
        conn.close()
        if not orden:
            response = make_response(render_template('seguimiento.html', orden=None), 404)
        else:
            response = make_response(render_template('seguimiento.html', orden=orden))
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        return response
    except Exception:
        current_app.logger.exception('No se pudo cargar el seguimiento de la orden')
        return render_template(
            'seguimiento.html',
            orden=None,
            error='No se pudo cargar el seguimiento. Intenta nuevamente.'
        ), 500
