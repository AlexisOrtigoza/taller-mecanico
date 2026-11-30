from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

from db import obtener_conexion

repuestos_bp = Blueprint('repuestos', __name__)
_BLOQUEO_CATALOGO_REPUESTOS = 591837462


def _precio_no_negativo(valor, campo):
    try:
        precio = Decimal(valor)
    except (InvalidOperation, TypeError):
        raise ValueError(f'El valor de {campo} no es válido.')
    if not precio.is_finite() or precio < 0:
        raise ValueError(f'El valor de {campo} debe ser igual o mayor a cero.')
    return precio


def _url_inventario():
    busqueda = request.form.get('buscar', '').strip()
    return redirect(url_for('repuestos.gestionar_repuestos', buscar=busqueda or None))


def _bloquear_catalogo_repuestos(cursor):
    cursor.execute("SELECT pg_advisory_xact_lock(%s)", (_BLOQUEO_CATALOGO_REPUESTOS,))


def _validar_nombre_unico(cursor, nombre, repuesto_id=None):
    query = "SELECT id FROM repuestos WHERE LOWER(BTRIM(nombre)) = LOWER(BTRIM(%s))"
    parametros = [nombre]
    if repuesto_id is not None:
        query += " AND id <> %s"
        parametros.append(repuesto_id)
    query += " LIMIT 1"
    cursor.execute(query, parametros)
    if cursor.fetchone():
        raise ValueError('Ya existe un producto con ese nombre; modifica el existente.')


def _crear_indice_unico_si_corresponde(cursor):
    cursor.execute("SELECT to_regclass('idx_repuestos_nombre_normalizado')")
    if cursor.fetchone()[0] is not None:
        return
    cursor.execute("""
        SELECT 1
        FROM repuestos
        GROUP BY LOWER(BTRIM(nombre))
        HAVING COUNT(*) > 1
        LIMIT 1
    """)
    if not cursor.fetchone():
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_repuestos_nombre_normalizado
            ON repuestos (LOWER(BTRIM(nombre)))
        """)


def _cargar_inventario(busqueda=''):
    conn = obtener_conexion()
    cursor = conn.cursor()
    try:
        if busqueda:
            cursor.execute(
                "SELECT id, nombre, stock_actual, precio_unitario, COALESCE(descripcion, '') "
                "FROM repuestos "
                "WHERE nombre ILIKE %s ORDER BY id DESC",
                (f"%{busqueda}%",)
            )
        else:
            cursor.execute(
                "SELECT id, nombre, stock_actual, precio_unitario, COALESCE(descripcion, '') "
                "FROM repuestos ORDER BY id DESC"
            )
        repuestos = cursor.fetchall()

        cursor.execute(
            "SELECT id, nombre, stock_actual, precio_unitario "
            "FROM repuestos ORDER BY nombre"
        )
        repuestos_para_entrada = cursor.fetchall()

        cursor.execute("SELECT id, nombre FROM proveedores ORDER BY nombre")
        proveedores = cursor.fetchall()

        cursor.execute("""
            SELECT MIN(nombre), ARRAY_AGG(id ORDER BY id)
            FROM repuestos
            GROUP BY LOWER(BTRIM(nombre))
            HAVING COUNT(*) > 1
            ORDER BY MIN(nombre)
        """)
        nombres_duplicados = cursor.fetchall()

        cursor.execute("""
            SELECT e.id, e.fecha, p.nombre, COALESCE(e.referencia, ''),
                   COUNT(d.id), COALESCE(SUM(d.cantidad), 0),
                   COALESCE(
                       string_agg(
                           COALESCE(d.repuesto_nombre, r.nombre) || ' x ' || d.cantidad::text,
                           ', ' ORDER BY COALESCE(d.repuesto_nombre, r.nombre)
                       ),
                       ''
                   )
            FROM entradas_stock e
            JOIN proveedores p ON p.id = e.proveedor_id
            LEFT JOIN detalle_entrada_stock d ON d.entrada_stock_id = e.id
            LEFT JOIN repuestos r ON r.id = d.repuesto_id
            GROUP BY e.id, e.fecha, p.nombre, e.referencia
            ORDER BY e.fecha DESC, e.id DESC
            LIMIT 20
        """)
        entradas_stock = cursor.fetchall()
        return repuestos, repuestos_para_entrada, proveedores, entradas_stock, nombres_duplicados
    finally:
        cursor.close()
        conn.close()


def _cargar_catalogo_lectura(busqueda=''):
    conn = obtener_conexion()
    cursor = conn.cursor()
    try:
        consulta = """
            SELECT id, nombre, stock_actual, precio_unitario, COALESCE(descripcion, '')
            FROM repuestos
        """
        parametros = []
        if busqueda:
            consulta += " WHERE nombre ILIKE %s"
            parametros.append(f"%{busqueda}%")
        consulta += " ORDER BY id DESC"
        cursor.execute(consulta, parametros)
        return cursor.fetchall()
    finally:
        cursor.close()
        conn.close()


def _cargar_reporte_stock(desde, hasta, repuesto_id=None):
    conn = obtener_conexion()
    cursor = conn.cursor()
    try:
        filtro_repuesto = " AND r.id = %s" if repuesto_id else ""
        cursor.execute("""
            SELECT r.id, r.nombre,
                   COALESCE(SUM(m.cantidad) FILTER (WHERE m.fecha < %s), 0),
                   COALESCE(SUM(m.cantidad) FILTER (
                       WHERE m.fecha >= %s AND m.fecha < %s AND m.tipo = 'ENTRADA'
                   ), 0),
                   COALESCE(-SUM(m.cantidad) FILTER (
                       WHERE m.fecha >= %s AND m.fecha < %s AND m.tipo = 'SALIDA'
                   ), 0),
                   COALESCE(SUM(m.cantidad) FILTER (
                       WHERE m.fecha >= %s AND m.fecha < %s AND m.tipo = 'AJUSTE'
                   ), 0),
                   COALESCE(SUM(m.cantidad) FILTER (
                       WHERE m.fecha >= %s AND m.fecha < %s AND m.tipo = 'INICIAL'
                   ), 0),
                   COALESCE(SUM(m.cantidad) FILTER (WHERE m.fecha < %s), 0)
            FROM repuestos r
            LEFT JOIN movimientos_stock m ON m.repuesto_id = r.id
            WHERE TRUE""" + filtro_repuesto + """
            GROUP BY r.id, r.nombre
            ORDER BY r.nombre
        """, (
            desde,
            desde, hasta,
            desde, hasta,
            desde, hasta,
            desde, hasta,
            hasta,
            *([repuesto_id] if repuesto_id else [])
        ))
        resumen = cursor.fetchall()

        filtro_repuesto_movimientos = " AND m.repuesto_id = %s" if repuesto_id else ""
        parametros_movimientos = [desde, hasta]
        if repuesto_id:
            parametros_movimientos.append(repuesto_id)
        cursor.execute("""
            SELECT m.fecha, COALESCE(m.repuesto_nombre, r.nombre), m.tipo, m.cantidad, m.motivo,
                   m.entrada_stock_id, m.orden_id, e.referencia
            FROM movimientos_stock m
            JOIN repuestos r ON r.id = m.repuesto_id
            LEFT JOIN entradas_stock e ON e.id = m.entrada_stock_id
            WHERE m.fecha >= %s AND m.fecha < %s""" + filtro_repuesto_movimientos + """
            ORDER BY m.fecha DESC, m.id DESC
        """, parametros_movimientos)
        movimientos = cursor.fetchall()
        return resumen, movimientos
    finally:
        cursor.close()
        conn.close()


def _mostrar_inventario(error=None):
    busqueda = request.args.get('buscar', '').strip()
    solo_lectura = g.current_user["rol"] != "admin"
    desde_formulario = request.args.get('desde', '').strip()
    hasta_formulario = request.args.get('hasta', '').strip()
    repuesto_formulario = request.args.get('repuesto_id', '').strip()
    desde = None
    hasta = None
    repuesto_id = None
    resumen_stock = []
    movimientos = []

    if bool(desde_formulario) != bool(hasta_formulario):
        error = 'Indica fecha y hora de inicio y de fin para consultar el período.'
    elif desde_formulario and hasta_formulario:
        try:
            desde = datetime.strptime(desde_formulario, '%Y-%m-%dT%H:%M')
            hasta = datetime.strptime(hasta_formulario, '%Y-%m-%dT%H:%M')
            if desde >= hasta:
                raise ValueError
        except ValueError:
            desde = hasta = None
            error = 'El rango de fechas no es válido: el inicio debe ser anterior al fin.'

    if repuesto_formulario:
        try:
            repuesto_id = int(repuesto_formulario)
            if repuesto_id <= 0:
                raise ValueError
        except ValueError:
            repuesto_id = None
            error = 'Selecciona un repuesto válido para el reporte.'

    historial_desde = None
    try:
        if solo_lectura:
            repuestos = _cargar_catalogo_lectura(busqueda)
            repuestos_para_entrada = []
            proveedores = []
            entradas_stock = []
            nombres_duplicados = []
        else:
            (
                repuestos,
                repuestos_para_entrada,
                proveedores,
                entradas_stock,
                nombres_duplicados
            ) = _cargar_inventario(busqueda)
            conn = obtener_conexion()
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    SELECT MIN(fecha) FROM movimientos_stock WHERE tipo = 'INICIAL'
                """)
                historial_desde = cursor.fetchone()[0]
            finally:
                cursor.close()
                conn.close()
            if desde and hasta and not error:
                resumen_stock, movimientos = _cargar_reporte_stock(desde, hasta, repuesto_id)
    except Exception:
        current_app.logger.exception('No se pudo cargar el inventario o el reporte')
        repuestos, repuestos_para_entrada, proveedores, entradas_stock = [], [], [], []
        nombres_duplicados = []
        resumen_stock, movimientos = [], []
        error = error or 'No se pudo cargar el inventario o el reporte.'
    return render_template(
        'repuestos.html',
        repuestos=repuestos,
        repuestos_para_entrada=repuestos_para_entrada,
        proveedores=proveedores,
        entradas_stock=entradas_stock,
        nombres_duplicados=nombres_duplicados,
        busqueda=busqueda,
        error=error,
        desde=desde_formulario,
        hasta=hasta_formulario,
        repuesto_id_reportado=repuesto_formulario,
        resumen_stock=resumen_stock,
        movimientos=movimientos,
        historial_desde=historial_desde,
        solo_lectura=solo_lectura
    )


@repuestos_bp.route('', methods=['GET', 'POST'])
def gestionar_repuestos():
    if request.method == 'POST':
        nombre = request.form.get('nombre', '').strip()
        descripcion = request.form.get('descripcion', '').strip() or None
        precio_formulario = request.form.get('precio_unitario', '').strip()
        if not nombre or not precio_formulario:
            flash('Indica el nombre y el precio de venta del repuesto.', 'danger')
            return _url_inventario()
        if len(nombre) > 150 or (descripcion and len(descripcion) > 500):
            flash('El nombre admite hasta 150 caracteres y los detalles hasta 500.', 'danger')
            return _url_inventario()
        try:
            precio = _precio_no_negativo(precio_formulario, 'precio de venta')
        except ValueError as error:
            flash(str(error), 'danger')
            return _url_inventario()

        conn = None
        cursor = None
        try:
            conn = obtener_conexion()
            cursor = conn.cursor()
            _bloquear_catalogo_repuestos(cursor)
            _validar_nombre_unico(cursor, nombre)
            cursor.execute(
                "INSERT INTO repuestos (nombre, descripcion, precio_unitario, stock_actual) "
                "VALUES (%s, %s, %s, 0)",
                (nombre, descripcion, precio)
            )
            _crear_indice_unico_si_corresponde(cursor)
            conn.commit()
            flash('Producto registrado. Carga su stock desde una entrada de compra.', 'success')
        except ValueError as error:
            if conn:
                conn.rollback()
            flash(str(error), 'danger')
        except Exception:
            if conn:
                conn.rollback()
            current_app.logger.exception('No se pudo registrar el repuesto')
            flash('No se pudo registrar el repuesto.', 'danger')
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()
        return _url_inventario()

    return _mostrar_inventario()


@repuestos_bp.route('/proveedores', methods=['POST'])
def registrar_proveedor():
    nombre = request.form.get('nombre', '').strip()
    telefono = request.form.get('telefono', '').strip() or None
    ruc = request.form.get('ruc', '').strip() or None
    if not nombre:
        flash('El nombre del proveedor es obligatorio.', 'danger')
        return _url_inventario()
    if len(nombre) > 150 or (telefono and len(telefono) > 40) or (ruc and len(ruc) > 40):
        flash('Revisa la longitud de los datos del proveedor.', 'danger')
        return _url_inventario()

    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO proveedores (nombre, telefono, ruc) VALUES (%s, %s, %s)",
            (nombre, telefono, ruc)
        )
        conn.commit()
        flash('Proveedor registrado correctamente.', 'success')
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo registrar el proveedor')
        flash('No se pudo registrar el proveedor.', 'danger')
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return _url_inventario()


@repuestos_bp.route('/entradas', methods=['POST'])
def registrar_entrada_stock():
    proveedor_formulario = request.form.get('proveedor_id', '')
    referencia = request.form.get('referencia', '').strip() or None
    fecha_formulario = request.form.get('fecha', '').strip()
    repuesto_ids = request.form.getlist('repuesto_id[]')
    cantidades = request.form.getlist('cantidad[]')
    costos = request.form.getlist('costo_unitario[]')

    try:
        proveedor_id = int(proveedor_formulario)
        if proveedor_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        flash('Selecciona un proveedor válido.', 'danger')
        return _url_inventario()
    if not repuesto_ids or len(repuesto_ids) != len(cantidades) or len(repuesto_ids) != len(costos):
        flash('Agrega al menos un repuesto y revisa las líneas de la compra.', 'danger')
        return _url_inventario()
    if referencia and len(referencia) > 120:
        flash('La referencia no puede superar los 120 caracteres.', 'danger')
        return _url_inventario()
    try:
        fecha = None
        if fecha_formulario:
            try:
                fecha = datetime.strptime(fecha_formulario, '%Y-%m-%dT%H:%M')
            except ValueError:
                fecha = datetime.strptime(fecha_formulario, '%Y-%m-%d')
    except ValueError:
        flash('La fecha y hora de la compra no son válidas.', 'danger')
        return _url_inventario()

    lineas = []
    try:
        for repuesto_formulario, cantidad_formulario, costo_formulario in zip(
            repuesto_ids, cantidades, costos
        ):
            repuesto_id = int(repuesto_formulario)
            cantidad = int(cantidad_formulario)
            if repuesto_id <= 0 or cantidad <= 0:
                raise ValueError('Cada repuesto debe tener una cantidad mayor a cero.')
            costo = _precio_no_negativo(costo_formulario, 'costo de compra') if costo_formulario.strip() else None
            lineas.append((repuesto_id, cantidad, costo))
    except (TypeError, ValueError) as error:
        flash(str(error) or 'Revisa los repuestos, cantidades y costos de compra.', 'danger')
        return _url_inventario()

    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM proveedores WHERE id = %s", (proveedor_id,))
        if not cursor.fetchone():
            raise ValueError('El proveedor seleccionado ya no existe.')

        cantidades_por_repuesto = {}
        for repuesto_id, cantidad, _ in lineas:
            cantidades_por_repuesto[repuesto_id] = cantidades_por_repuesto.get(repuesto_id, 0) + cantidad
        nombres_por_repuesto = {}
        for repuesto_id in sorted(cantidades_por_repuesto):
            cursor.execute(
                "SELECT id, nombre FROM repuestos WHERE id = %s FOR UPDATE",
                (repuesto_id,)
            )
            repuesto = cursor.fetchone()
            if not repuesto:
                raise ValueError('Uno de los repuestos seleccionados ya no existe.')
            nombres_por_repuesto[repuesto_id] = repuesto[1]

        if fecha:
            cursor.execute("""
                INSERT INTO entradas_stock (proveedor_id, fecha, referencia)
                VALUES (%s, %s, %s)
                RETURNING id
            """, (proveedor_id, fecha, referencia))
        else:
            cursor.execute("""
                INSERT INTO entradas_stock (proveedor_id, referencia)
                VALUES (%s, %s)
                RETURNING id
            """, (proveedor_id, referencia))
        entrada_id = cursor.fetchone()[0]

        for repuesto_id, cantidad, costo in lineas:
            cursor.execute("""
                INSERT INTO detalle_entrada_stock
                    (entrada_stock_id, repuesto_id, repuesto_nombre, cantidad, costo_unitario)
                VALUES (%s, %s, %s, %s, %s)
            """, (
                entrada_id, repuesto_id, nombres_por_repuesto[repuesto_id], cantidad, costo
            ))
            cursor.execute("""
                INSERT INTO movimientos_stock
                    (repuesto_id, repuesto_nombre, tipo, cantidad, motivo, entrada_stock_id)
                VALUES (%s, %s, 'ENTRADA', %s, %s, %s)
            """, (
                repuesto_id, nombres_por_repuesto[repuesto_id], cantidad,
                f'Compra {referencia}' if referencia else 'Compra a proveedor',
                entrada_id
            ))
        for repuesto_id, cantidad in cantidades_por_repuesto.items():
            cursor.execute(
                "UPDATE repuestos SET stock_actual = stock_actual + %s WHERE id = %s",
                (cantidad, repuesto_id)
            )

        conn.commit()
        flash('Entrada de stock registrada y existencias actualizadas.', 'success')
    except ValueError as error:
        if conn:
            conn.rollback()
        flash(str(error), 'danger')
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo registrar la entrada de stock')
        flash('No se pudo registrar la entrada de stock; no se modificaron las existencias.', 'danger')
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return _url_inventario()


@repuestos_bp.route('/ajustes', methods=['POST'])
def ajustar_stock():
    repuesto_formulario = request.form.get('repuesto_id', '')
    operacion = request.form.get('operacion', '')
    motivo = request.form.get('motivo', '').strip()
    try:
        repuesto_id = int(repuesto_formulario)
        if repuesto_id <= 0 or operacion not in {'sumar', 'restar'}:
            raise ValueError
        cantidad = int(request.form.get('cantidad', ''))
        if cantidad <= 0:
            raise ValueError
    except (TypeError, ValueError):
        flash('Selecciona un repuesto, una operación y una cantidad válida.', 'danger')
        return _url_inventario()
    if not motivo or len(motivo) > 200:
        flash('Indica un motivo de hasta 200 caracteres para el ajuste.', 'danger')
        return _url_inventario()

    delta = cantidad if operacion == 'sumar' else -cantidad
    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT nombre, stock_actual FROM repuestos WHERE id = %s FOR UPDATE",
            (repuesto_id,)
        )
        repuesto = cursor.fetchone()
        if not repuesto:
            raise ValueError('El repuesto seleccionado ya no existe.')
        if repuesto[1] + delta < 0:
            raise ValueError('El ajuste no puede dejar el stock por debajo de cero.')
        cursor.execute(
            "UPDATE repuestos SET stock_actual = stock_actual + %s WHERE id = %s",
            (delta, repuesto_id)
        )
        cursor.execute("""
            INSERT INTO movimientos_stock
                (repuesto_id, repuesto_nombre, tipo, cantidad, motivo)
            VALUES (%s, %s, 'AJUSTE', %s, %s)
        """, (repuesto_id, repuesto[0], delta, motivo))
        conn.commit()
        flash('Ajuste de stock registrado.', 'success')
    except ValueError as error:
        if conn:
            conn.rollback()
        flash(str(error), 'danger')
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo ajustar el stock')
        flash('No se pudo ajustar el stock; no se modificaron las existencias.', 'danger')
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return _url_inventario()


@repuestos_bp.route('/<int:repuesto_id>/actualizar', methods=['POST'])
def actualizar_repuesto(repuesto_id):
    nombre = request.form.get('nombre', '').strip()
    descripcion = request.form.get('descripcion', '').strip() or None
    precio_formulario = request.form.get('precio_unitario', '').strip()
    stock_formulario = request.form.get('stock_actual', '').strip()
    motivo_ajuste = request.form.get('motivo_ajuste', '').strip()

    if not nombre or len(nombre) > 150:
        flash('El nombre del producto es obligatorio y admite hasta 150 caracteres.', 'danger')
        return _url_inventario()
    if descripcion and len(descripcion) > 500:
        flash('Los detalles admiten hasta 500 caracteres.', 'danger')
        return _url_inventario()
    try:
        precio = _precio_no_negativo(precio_formulario, 'precio de venta')
    except ValueError as error:
        flash(str(error), 'danger')
        return _url_inventario()
    try:
        stock_nuevo = int(stock_formulario)
        if stock_nuevo < 0:
            raise ValueError
    except (TypeError, ValueError):
        flash('El stock debe ser un número entero igual o mayor a cero.', 'danger')
        return _url_inventario()
    if motivo_ajuste and len(motivo_ajuste) > 200:
        flash('El motivo del ajuste admite hasta 200 caracteres.', 'danger')
        return _url_inventario()

    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        _bloquear_catalogo_repuestos(cursor)
        cursor.execute(
            "SELECT nombre, stock_actual FROM repuestos WHERE id = %s FOR UPDATE",
            (repuesto_id,)
        )
        repuesto = cursor.fetchone()
        if not repuesto:
            raise ValueError('El producto ya no existe.')
        if nombre.lower() != repuesto[0].strip().lower():
            _validar_nombre_unico(cursor, nombre, repuesto_id)
        delta_stock = stock_nuevo - repuesto[1]
        if delta_stock and not motivo_ajuste:
            raise ValueError('Indica el motivo para registrar el cambio de stock.')

        cursor.execute("""
            UPDATE repuestos
            SET nombre = %s, descripcion = %s, precio_unitario = %s, stock_actual = %s
            WHERE id = %s
        """, (nombre, descripcion, precio, stock_nuevo, repuesto_id))
        if delta_stock:
            cursor.execute("""
                INSERT INTO movimientos_stock
                    (repuesto_id, repuesto_nombre, tipo, cantidad, motivo)
                VALUES (%s, %s, 'AJUSTE', %s, %s)
            """, (repuesto_id, nombre, delta_stock, motivo_ajuste))
        _crear_indice_unico_si_corresponde(cursor)
        conn.commit()
        flash('Producto actualizado. Las órdenes existentes conservan sus datos históricos.', 'success')
    except ValueError as error:
        if conn:
            conn.rollback()
        flash(str(error), 'danger')
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo actualizar el producto')
        flash('No se pudo actualizar el producto.', 'danger')
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return _url_inventario()


@repuestos_bp.route('/<int:repuesto_id>/precio', methods=['POST'])
def actualizar_precio_repuesto(repuesto_id):
    precio_formulario = request.form.get('precio_unitario', '').strip()
    try:
        precio = _precio_no_negativo(precio_formulario, 'precio de venta')
    except ValueError as error:
        flash(str(error), 'danger')
        return _url_inventario()

    conn = None
    cursor = None
    try:
        conn = obtener_conexion()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE repuestos SET precio_unitario = %s WHERE id = %s RETURNING id",
            (precio, repuesto_id)
        )
        if not cursor.fetchone():
            conn.rollback()
            flash('El repuesto no existe.', 'danger')
            return _url_inventario()
        conn.commit()
        flash('Precio de venta actualizado. Las órdenes existentes conservan su precio.', 'success')
    except Exception:
        if conn:
            conn.rollback()
        current_app.logger.exception('No se pudo actualizar el precio del repuesto')
        flash('No se pudo actualizar el precio del repuesto.', 'danger')
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return _url_inventario()
