def upgrade(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS intentos_acceso (
            clave CHAR(64) PRIMARY KEY,
            inicio_ventana TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            fallos INTEGER NOT NULL CHECK (fallos > 0)
        )
    """)
