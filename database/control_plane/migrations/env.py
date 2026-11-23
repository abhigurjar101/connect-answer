"""Alembic environment for the control_plane database line.

The one shared control-plane database: tenant registry, routing, lifecycle, and (until the identity move) people, memberships and billing.

The URL comes from `sqlalchemy.url` (the migration runner always sets it), else the `control_plane_migration_url` setting.
Each revision runs in its own transaction.
"""

from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url
    from connect.platform.config.settings import load_settings

    return load_settings().control_plane_migration_url



def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=None,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=None, transaction_per_migration=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
