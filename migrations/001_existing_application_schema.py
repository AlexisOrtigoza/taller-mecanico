import logging


def upgrade(cursor):
    cursor.execute("ALTER TABLE vehiculos ALTER COLUMN cliente_id DROP NOT NULL")
    cursor.execute("""
        ALTER TABLE ordenes_trabajo
        ADD COLUMN IF NOT EXISTS kilometraje_ingreso INTEGER
    """)
    cursor.execute("""
        ALTER TABLE ordenes_trabajo
        ADD COLUMN IF NOT EXISTS cliente_id INTEGER
            REFERENCES clientes(id) ON DELETE SET NULL
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS vehiculo_clientes (
            vehiculo_id INTEGER NOT NULL REFERENCES vehiculos(id) ON DELETE CASCADE,
            cliente_id INTEGER NOT NULL REFERENCES clientes(id) ON DELETE CASCADE,
            PRIMARY KEY (vehiculo_id, cliente_id)
        )
    """)
    cursor.execute("""
        INSERT INTO vehiculo_clientes (vehiculo_id, cliente_id)
        SELECT id, cliente_id
        FROM vehiculos
        WHERE cliente_id IS NOT NULL
        ON CONFLICT (vehiculo_id, cliente_id) DO NOTHING
    """)
    cursor.execute("""
        UPDATE ordenes_trabajo o
        SET cliente_id = v.cliente_id
        FROM vehiculos v
        WHERE o.vehiculo_id = v.id
          AND o.cliente_id IS NULL
          AND v.cliente_id IS NOT NULL
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_ordenes_trabajo_cliente_id
        ON ordenes_trabajo (cliente_id)
    """)
    cursor.execute("""
        ALTER TABLE repuestos
        ADD COLUMN IF NOT EXISTS descripcion TEXT
    """)
    cursor.execute("""
        ALTER TABLE detalle_orden
        ADD COLUMN IF NOT EXISTS repuesto_nombre TEXT
    """)
    cursor.execute("""
        ALTER TABLE detalle_orden
        ADD COLUMN IF NOT EXISTS repuesto_descripcion TEXT
    """)
    cursor.execute("""
        UPDATE detalle_orden d
        SET repuesto_nombre = COALESCE(d.repuesto_nombre, r.nombre),
            repuesto_descripcion = COALESCE(d.repuesto_descripcion, r.descripcion, '')
        FROM repuestos r
        WHERE d.repuesto_id = r.id
          AND (d.repuesto_nombre IS NULL OR d.repuesto_descripcion IS NULL)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS proveedores (
            id SERIAL PRIMARY KEY,
            nombre VARCHAR(150) NOT NULL,
            telefono VARCHAR(40),
            ruc VARCHAR(40)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS entradas_stock (
            id SERIAL PRIMARY KEY,
            proveedor_id INTEGER NOT NULL REFERENCES proveedores(id),
            fecha TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            referencia VARCHAR(120)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS detalle_entrada_stock (
            id SERIAL PRIMARY KEY,
            entrada_stock_id INTEGER NOT NULL
                REFERENCES entradas_stock(id) ON DELETE CASCADE,
            repuesto_id INTEGER NOT NULL REFERENCES repuestos(id),
            repuesto_nombre TEXT,
            cantidad INTEGER NOT NULL CHECK (cantidad > 0),
            costo_unitario NUMERIC(12, 2)
                CHECK (costo_unitario IS NULL OR costo_unitario >= 0)
        )
    """)
    cursor.execute("""
        ALTER TABLE detalle_entrada_stock
        ADD COLUMN IF NOT EXISTS repuesto_nombre TEXT
    """)
    cursor.execute("""
        UPDATE detalle_entrada_stock d
        SET repuesto_nombre = r.nombre
        FROM repuestos r
        WHERE d.repuesto_id = r.id AND d.repuesto_nombre IS NULL
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS movimientos_stock (
            id SERIAL PRIMARY KEY,
            repuesto_id INTEGER NOT NULL REFERENCES repuestos(id),
            repuesto_nombre TEXT,
            tipo VARCHAR(12) NOT NULL
                CHECK (tipo IN ('INICIAL', 'ENTRADA', 'SALIDA', 'AJUSTE')),
            cantidad INTEGER NOT NULL,
            fecha TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            motivo VARCHAR(200),
            entrada_stock_id INTEGER REFERENCES entradas_stock(id),
            orden_id INTEGER REFERENCES ordenes_trabajo(id),
            CHECK (
                (tipo = 'INICIAL' AND cantidad >= 0) OR
                (tipo = 'ENTRADA' AND cantidad > 0) OR
                (tipo = 'SALIDA' AND cantidad < 0) OR
                (tipo = 'AJUSTE' AND cantidad <> 0)
            )
        )
    """)
    cursor.execute("""
        ALTER TABLE movimientos_stock
        ADD COLUMN IF NOT EXISTS repuesto_nombre TEXT
    """)
    cursor.execute("""
        UPDATE movimientos_stock m
        SET repuesto_nombre = r.nombre
        FROM repuestos r
        WHERE m.repuesto_id = r.id AND m.repuesto_nombre IS NULL
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_movimientos_stock_saldo_inicial
        ON movimientos_stock (repuesto_id)
        WHERE tipo = 'INICIAL'
    """)
    cursor.execute("""
        INSERT INTO movimientos_stock
            (repuesto_id, repuesto_nombre, tipo, cantidad, motivo)
        SELECT r.id, r.nombre, 'INICIAL', r.stock_actual,
               'Saldo inicial al habilitar el historial'
        FROM repuestos r
        WHERE NOT EXISTS (
            SELECT 1
            FROM movimientos_stock m
            WHERE m.repuesto_id = r.id AND m.tipo = 'INICIAL'
        )
        ON CONFLICT DO NOTHING
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_entradas_stock_proveedor_fecha
        ON entradas_stock (proveedor_id, fecha DESC)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_detalle_entrada_stock_entrada
        ON detalle_entrada_stock (entrada_stock_id)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_movimientos_stock_fecha
        ON movimientos_stock (fecha DESC, id DESC)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_movimientos_stock_repuesto_fecha
        ON movimientos_stock (repuesto_id, fecha)
    """)
    cursor.execute("SELECT pg_advisory_xact_lock(%s)", (591837462,))
    cursor.execute("""
        SELECT LOWER(BTRIM(nombre)), ARRAY_AGG(id ORDER BY id)
        FROM repuestos
        GROUP BY LOWER(BTRIM(nombre))
        HAVING COUNT(*) > 1
    """)
    duplicados = cursor.fetchall()
    if duplicados:
        logging.getLogger(__name__).warning(
            "No se creó el índice único de repuestos: hay nombres duplicados (%s)",
            "; ".join(str(ids) for _, ids in duplicados)
        )
    else:
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_repuestos_nombre_normalizado
            ON repuestos (LOWER(BTRIM(nombre)))
        """)
