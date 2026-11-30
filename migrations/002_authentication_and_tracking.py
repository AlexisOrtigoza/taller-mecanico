import secrets


def upgrade(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id BIGSERIAL PRIMARY KEY,
            nombre_usuario VARCHAR(80) NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            activo BOOLEAN NOT NULL DEFAULT TRUE,
            creado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        ALTER TABLE ordenes_trabajo
        ADD COLUMN IF NOT EXISTS tracking_token VARCHAR(64)
    """)
    cursor.execute("""
        SELECT id
        FROM ordenes_trabajo
        WHERE tracking_token IS NULL
        ORDER BY id
    """)
    for (orden_id,) in cursor.fetchall():
        cursor.execute(
            "UPDATE ordenes_trabajo SET tracking_token = %s WHERE id = %s",
            (secrets.token_urlsafe(32), orden_id)
        )
    cursor.execute("""
        ALTER TABLE ordenes_trabajo
        ALTER COLUMN tracking_token SET NOT NULL
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_ordenes_tracking_token
        ON ordenes_trabajo (tracking_token)
    """)
