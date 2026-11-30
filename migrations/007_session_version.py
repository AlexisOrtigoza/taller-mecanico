def upgrade(cursor):
    cursor.execute("""
        ALTER TABLE usuarios
        ADD COLUMN IF NOT EXISTS session_version BIGINT NOT NULL DEFAULT 1
        CHECK (session_version > 0)
    """)
