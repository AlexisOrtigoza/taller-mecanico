from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, current_app, g, redirect, render_template, request, url_for, flash

from db import obtener_conexion
from psycopg2.extras import RealDictCursor

caja_bp = Blueprint("caja", __name__)
METODOS = ("EFECTIVO", "TRANSFERENCIA", "TARJETA", "OTRO")


def _decimal(valor, campo):
    try:
        numero = Decimal(str(valor).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"{campo} no es válido.")
    if not numero.is_finite() or numero <= 0:
        raise ValueError(f"{campo} debe ser mayor a cero.")
    return numero


def _decimal_no_negativo(valor, campo):
    try:
        numero = Decimal(str(valor).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"{campo} no es válido.")
    if not numero.is_finite() or numero < 0:
        raise ValueError(f"{campo} no puede ser negativo.")
    return numero


def _formatear_guaranies(importe):
    return f"{format(Decimal(importe), ',f').replace(',', '.')} Gs."


def _sesion_abierta(cursor):
    cursor.execute("""
        SELECT s.*, u.nombre_completo AS usuario_apertura
        FROM sesiones_caja s
        JOIN usuarios u ON u.id = s.usuario_apertura_id
        WHERE s.estado = 'ABIERTA'
        LIMIT 1
        FOR UPDATE
    """)
    return cursor.fetchone()


def _resumen_caja(cursor, sesion_id):
    cursor.execute("""
        SELECT
            COALESCE(SUM(m.monto) FILTER (
                WHERE m.tipo = 'INGRESO' AND m.medio = 'EFECTIVO'
            ), 0) AS efectivo_ingresos,
            COALESCE(SUM(m.monto) FILTER (
                WHERE m.tipo = 'EGRESO' AND m.medio = 'EFECTIVO'
            ), 0) AS efectivo_egresos
        FROM movimientos_caja m
        WHERE m.sesion_caja_id = %s
    """, (sesion_id,))
    return cursor.fetchone()


def _cargar_saldo_orden(cursor, orden_id):
    cursor.execute("""
        SELECT o.id, o.estado, o.costo_total,
               v.marca, v.modelo, v.chapa,
               COALESCE(c.nombre || ' ' || c.apellido, 'Sin cliente registrado') AS cliente_nombre
        FROM ordenes_trabajo o
        JOIN vehiculos v ON v.id = o.vehiculo_id
        LEFT JOIN clientes c ON c.id = o.cliente_id
        WHERE o.id = %s
    """, (orden_id,))
    orden = cursor.fetchone()
    if not orden:
        return None
    cursor.execute("""
        SELECT COALESCE(SUM(monto), 0) AS pagado
        FROM pagos
        WHERE orden_id = %s AND estado = 'ACTIVO'
    """, (orden_id,))
    pagado = Decimal(str(cursor.fetchone()["pagado"]))
    total = Decimal(str(orden["costo_total"] or 0))
    return orden, pagado, total - pagado


@caja_bp.route("")
def panel():
    orden_id = request.args.get("orden_id", "").strip()
    orden_seleccionada = None
    saldo_orden = None
    conn = obtener_conexion()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT s.*, u.nombre_completo AS usuario_apertura,
                   uc.nombre_completo AS usuario_cierre
            FROM sesiones_caja s
            JOIN usuarios u ON u.id = s.usuario_apertura_id
            LEFT JOIN usuarios uc ON uc.id = s.usuario_cierre_id
            WHERE s.estado = 'ABIERTA'
            LIMIT 1
        """)
        sesion = cursor.fetchone()
        resumen = None
        movimientos = []
        if sesion:
            resumen = _resumen_caja(cursor, sesion["id"])
            cursor.execute("""
                SELECT m.*, u.nombre_completo AS registrado_por
                FROM movimientos_caja m
                JOIN usuarios u ON u.id = m.registrado_por_id
                WHERE m.sesion_caja_id = %s
                ORDER BY m.fecha DESC, m.id DESC
                LIMIT 100
            """, (sesion["id"],))
            movimientos = cursor.fetchall()

        cursor.execute("""
            SELECT s.*, ua.nombre_completo AS usuario_apertura,
                   uc.nombre_completo AS usuario_cierre
            FROM sesiones_caja s
            JOIN usuarios ua ON ua.id = s.usuario_apertura_id
            LEFT JOIN usuarios uc ON uc.id = s.usuario_cierre_id
            WHERE s.estado = 'CERRADA'
            ORDER BY s.fecha_cierre DESC
            LIMIT 20
        """)
        historial = cursor.fetchall()

        if orden_id:
            try:
                orden_id_numero = int(orden_id)
            except ValueError:
                abort(400, "La orden seleccionada no es válida.")
            resultado = _cargar_saldo_orden(cursor, orden_id_numero)
            if not resultado:
                abort(404)
            orden_seleccionada, pagado, saldo_orden = resultado
            if orden_seleccionada["estado"] not in {"Listo para retirar", "Entregado", "Finalizado"}:
                abort(400, "Solo se pueden cobrar órdenes finalizadas.")

        cursor.execute("""
            SELECT o.id, o.estado, o.costo_total, v.marca, v.modelo, v.chapa,
                   COALESCE(c.nombre || ' ' || c.apellido, 'Sin cliente registrado') AS cliente_nombre,
                   COALESCE(SUM(p.monto) FILTER (WHERE p.estado = 'ACTIVO'), 0) AS pagado
            FROM ordenes_trabajo o
            JOIN vehiculos v ON v.id = o.vehiculo_id
            LEFT JOIN clientes c ON c.id = o.cliente_id
            LEFT JOIN pagos p ON p.orden_id = o.id
            WHERE o.estado IN ('Listo para retirar', 'Entregado', 'Finalizado') AND o.oculto = FALSE
            GROUP BY o.id, v.marca, v.modelo, v.chapa, c.nombre, c.apellido
            HAVING o.costo_total > COALESCE(SUM(p.monto) FILTER (WHERE p.estado = 'ACTIVO'), 0)
            ORDER BY o.id DESC
        """)
        pendientes = cursor.fetchall()
        return render_template(
            "caja.html",
            sesion=sesion,
            resumen=resumen,
            movimientos=movimientos,
            historial=historial,
            pendientes=pendientes,
            orden_seleccionada=orden_seleccionada,
            pagado=pagado if orden_seleccionada else None,
            saldo_orden=saldo_orden,
            metodos=METODOS,
            decimal=_formatear_guaranies
        )
    except Exception:
        if not isinstance(current_app, type(None)):
            current_app.logger.exception("No se pudo cargar el módulo de caja")
        raise
    finally:
        cursor.close()
        conn.close()


@caja_bp.route("/abrir", methods=["POST"])
def abrir():
    try:
        fondo = _decimal_no_negativo(request.form.get("fondo_inicial", "0"), "El fondo inicial")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("caja.panel"))
    observaciones = request.form.get("observaciones", "").strip() or None
    conn = obtener_conexion()
    cursor = conn.cursor()
    try:
        cursor.execute("LOCK TABLE sesiones_caja IN EXCLUSIVE MODE")
        cursor.execute("SELECT id FROM sesiones_caja WHERE estado = 'ABIERTA'")
        if cursor.fetchone():
            flash("Ya existe una sesión de caja abierta.", "error")
            return redirect(url_for("caja.panel"))
        cursor.execute("""
            INSERT INTO sesiones_caja
                (usuario_apertura_id, fondo_inicial, observaciones_apertura)
            VALUES (%s, %s, %s)
        """, (g.current_user["id"], fondo, observaciones))
        conn.commit()
        flash("Caja abierta correctamente.", "success")
    except Exception:
        conn.rollback()
        current_app.logger.exception("No se pudo abrir la caja")
        flash("No se pudo abrir la caja.", "error")
    finally:
        cursor.close()
        conn.close()
    return redirect(url_for("caja.panel"))


@caja_bp.route("/movimiento", methods=["POST"])
def movimiento():
    tipo = request.form.get("tipo", "")
    medio = request.form.get("medio", "")
    concepto = request.form.get("concepto", "").strip()
    if tipo not in {"INGRESO", "EGRESO"}:
        flash("Selecciona un tipo de movimiento válido.", "error")
        return redirect(url_for("caja.panel"))
    if medio not in METODOS:
        flash("Selecciona un medio de pago válido.", "error")
        return redirect(url_for("caja.panel"))
    if not concepto or len(concepto) > 200:
        flash("Indica un concepto de hasta 200 caracteres.", "error")
        return redirect(url_for("caja.panel"))
    try:
        monto = _decimal(request.form.get("monto", ""), "El monto")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("caja.panel"))

    conn = obtener_conexion()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            SELECT id FROM sesiones_caja WHERE estado = 'ABIERTA' LIMIT 1 FOR UPDATE
        """)
        sesion = cursor.fetchone()
        if not sesion:
            flash("Abre una sesión de caja antes de registrar movimientos.", "error")
            return redirect(url_for("caja.panel"))
        cursor.execute("""
            INSERT INTO movimientos_caja
                (sesion_caja_id, registrado_por_id, tipo, medio, monto, concepto)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (sesion[0], g.current_user["id"], tipo, medio, monto, concepto))
        conn.commit()
        flash("Movimiento registrado correctamente.", "success")
    except Exception:
        conn.rollback()
        current_app.logger.exception("No se pudo registrar el movimiento de caja")
        flash("No se pudo registrar el movimiento.", "error")
    finally:
        cursor.close()
        conn.close()
    return redirect(url_for("caja.panel"))


@caja_bp.route("/cobrar/<int:orden_id>", methods=["POST"])
def cobrar(orden_id):
    metodo = request.form.get("metodo", "")
    referencia = request.form.get("referencia", "").strip() or None
    destino = "dashboard" if request.form.get("next") == "dashboard" else "caja"
    destino_cobro = (
        redirect(url_for("main.dashboard"))
        if destino == "dashboard"
        else redirect(url_for("caja.panel", orden_id=orden_id))
    )
    if metodo not in METODOS:
        flash("Selecciona un método de pago válido.", "error")
        return destino_cobro
    if referencia and len(referencia) > 120:
        flash("La referencia no puede superar los 120 caracteres.", "error")
        return destino_cobro
    try:
        monto = _decimal(request.form.get("monto", ""), "El monto cobrado")
    except ValueError as error:
        flash(str(error), "error")
        return destino_cobro

    conn = obtener_conexion()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT id FROM sesiones_caja WHERE estado = 'ABIERTA' LIMIT 1 FOR UPDATE
        """)
        sesion = cursor.fetchone()
        if not sesion:
            flash("Abre una sesión de caja antes de cobrar.", "error")
            return redirect(url_for("caja.panel", orden_id=orden_id))

        resultado = _cargar_saldo_orden(cursor, orden_id)
        if not resultado:
            abort(404)
        orden, pagado, saldo = resultado
        if orden["estado"] not in {"Listo para retirar", "Entregado", "Finalizado"}:
            abort(400, "Solo se pueden cobrar órdenes finalizadas.")
        if monto > saldo:
            flash(f"El cobro excede el saldo pendiente de {_formatear_guaranies(saldo)}.", "error")
            return destino_cobro

        cursor.execute("""
            INSERT INTO pagos
                (orden_id, sesion_caja_id, registrado_por_id, metodo, monto, referencia)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (orden_id, sesion["id"], g.current_user["id"], metodo, monto, referencia))
        pago_id = cursor.fetchone()["id"]
        cursor.execute("""
            INSERT INTO movimientos_caja
                (sesion_caja_id, registrado_por_id, pago_id, tipo, medio, monto, concepto)
            VALUES (%s, %s, %s, 'INGRESO', %s, %s, %s)
        """, (
            sesion["id"], g.current_user["id"], pago_id, metodo, monto,
            f"Cobro de orden #{orden_id}"
        ))
        conn.commit()
        flash("Cobro registrado correctamente.", "success")
    except Exception as error:
        conn.rollback()
        if getattr(error, "code", None) is not None:
            raise
        current_app.logger.exception("No se pudo registrar el cobro")
        flash("No se pudo registrar el cobro.", "error")
    finally:
        cursor.close()
        conn.close()
    return destino_cobro


@caja_bp.route("/cerrar", methods=["POST"])
def cerrar():
    try:
        contado = _decimal_no_negativo(
            request.form.get("efectivo_contado", ""),
            "El efectivo contado"
        )
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("caja.panel"))
    observaciones = request.form.get("observaciones", "").strip() or None

    conn = obtener_conexion()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT id, fondo_inicial
            FROM sesiones_caja
            WHERE estado = 'ABIERTA'
            LIMIT 1
            FOR UPDATE
        """)
        sesion = cursor.fetchone()
        if not sesion:
            flash("No hay una sesión de caja abierta.", "error")
            return redirect(url_for("caja.panel"))
        resumen = _resumen_caja(cursor, sesion["id"])
        esperado = (
            Decimal(str(sesion["fondo_inicial"]))
            + Decimal(str(resumen["efectivo_ingresos"]))
            - Decimal(str(resumen["efectivo_egresos"]))
        )
        diferencia = contado - esperado
        cursor.execute("""
            UPDATE sesiones_caja
            SET estado = 'CERRADA',
                usuario_cierre_id = %s,
                efectivo_contado = %s,
                diferencia = %s,
                fecha_cierre = CURRENT_TIMESTAMP,
                observaciones_cierre = %s
            WHERE id = %s
        """, (
            g.current_user["id"], contado, diferencia, observaciones, sesion["id"]
        ))
        conn.commit()
        flash(
            f"Caja cerrada. Diferencia: {_formatear_guaranies(diferencia)}.",
            "success"
        )
    except Exception:
        conn.rollback()
        current_app.logger.exception("No se pudo cerrar la caja")
        flash("No se pudo cerrar la caja.", "error")
    finally:
        cursor.close()
        conn.close()
    return redirect(url_for("caja.panel"))
