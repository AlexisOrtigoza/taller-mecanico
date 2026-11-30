def upgrade(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sesiones_caja (
            id SERIAL PRIMARY KEY,
            usuario_apertura_id INTEGER NOT NULL REFERENCES usuarios(id),
            usuario_cierre_id INTEGER REFERENCES usuarios(id),
            estado VARCHAR(10) NOT NULL DEFAULT 'ABIERTA'
                CHECK (estado IN ('ABIERTA', 'CERRADA')),
            fondo_inicial NUMERIC(14, 2) NOT NULL DEFAULT 0
                CHECK (fondo_inicial >= 0),
            efectivo_contado NUMERIC(14, 2)
                CHECK (efectivo_contado IS NULL OR efectivo_contado >= 0),
            diferencia NUMERIC(14, 2),
            fecha_apertura TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            fecha_cierre TIMESTAMP,
            observaciones_apertura TEXT,
            observaciones_cierre TEXT
        )
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_sesiones_caja_abierta
        ON sesiones_caja ((1))
        WHERE estado = 'ABIERTA'
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pagos (
            id SERIAL PRIMARY KEY,
            orden_id INTEGER NOT NULL REFERENCES ordenes_trabajo(id),
            sesion_caja_id INTEGER NOT NULL REFERENCES sesiones_caja(id),
            registrado_por_id INTEGER NOT NULL REFERENCES usuarios(id),
            metodo VARCHAR(20) NOT NULL
                CHECK (metodo IN ('EFECTIVO', 'TRANSFERENCIA', 'TARJETA', 'OTRO')),
            monto NUMERIC(14, 2) NOT NULL CHECK (monto > 0),
            referencia VARCHAR(120),
            estado VARCHAR(10) NOT NULL DEFAULT 'ACTIVO'
                CHECK (estado IN ('ACTIVO', 'ANULADO')),
            fecha TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_pagos_orden_estado
        ON pagos (orden_id, estado)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_pagos_sesion
        ON pagos (sesion_caja_id, fecha DESC)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS movimientos_caja (
            id SERIAL PRIMARY KEY,
            sesion_caja_id INTEGER NOT NULL REFERENCES sesiones_caja(id),
            registrado_por_id INTEGER NOT NULL REFERENCES usuarios(id),
            pago_id INTEGER REFERENCES pagos(id),
            tipo VARCHAR(10) NOT NULL
                CHECK (tipo IN ('INGRESO', 'EGRESO')),
            medio VARCHAR(20) NOT NULL
                CHECK (medio IN ('EFECTIVO', 'TRANSFERENCIA', 'TARJETA', 'OTRO')),
            monto NUMERIC(14, 2) NOT NULL CHECK (monto > 0),
            concepto VARCHAR(200) NOT NULL,
            fecha TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_movimientos_caja_pago
        ON movimientos_caja (pago_id)
        WHERE pago_id IS NOT NULL
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_movimientos_caja_sesion_fecha
        ON movimientos_caja (sesion_caja_id, fecha DESC)
    """)
