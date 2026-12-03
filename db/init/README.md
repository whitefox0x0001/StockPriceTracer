MySQL image runs SQL files in this directory only when its data directory is first initialized.
Application schema lifecycle is managed idempotently by `python -m app.database.init_db`.
For future ALTER TABLE changes, introduce Alembic migrations; do not rely on re-running init SQL on an existing volume.
