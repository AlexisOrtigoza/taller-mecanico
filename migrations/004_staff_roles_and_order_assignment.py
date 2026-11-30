def upgrade(cursor):
    cursor.execute("""
        ALTER TABLE usuarios
        ADD COLUMN IF NOT EXISTS nombre_completo VARCHAR(120)
    """)
    cursor.execute("""
        UPDATE usuarios
        SET nombre_completo = nombre_usuario
        WHERE nombre_completo IS NULL
    """)
    cursor.execute("""
        ALTER TABLE usuarios
        ALTER COLUMN nombre_completo SET NOT NULL
    """)
    cursor.execute("""
        ALTER TABLE usuarios
        ADD COLUMN IF NOT EXISTS rol VARCHAR(20) NOT NULL DEFAULT 'admin'
        CHECK (rol IN ('admin', 'cajero', 'mecanico'))
    """)
    cursor.execute("""
        ALTER TABLE usuarios
        ADD COLUMN IF NOT EXISTS debe_cambiar_password BOOLEAN NOT NULL DEFAULT FALSE
    """)
    cursor.execute("""
        ALTER TABLE ordenes_trabajo
        ADD COLUMN IF NOT EXISTS mecanico_id BIGINT
            REFERENCES usuarios(id) ON DELETE SET NULL
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_ordenes_trabajo_mecanico_id
        ON ordenes_trabajo (mecanico_id)
    """)
