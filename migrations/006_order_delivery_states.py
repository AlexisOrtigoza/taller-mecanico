def upgrade(cursor):
    cursor.execute("""
        UPDATE ordenes_trabajo
        SET estado = 'Listo para retirar'
        WHERE estado = 'Finalizado'
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_ordenes_trabajo_estado_oculto
        ON ordenes_trabajo (estado, oculto)
    """)
