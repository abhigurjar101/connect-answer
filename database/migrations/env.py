"""Alembic environment. Run from the backend directory, or via `uv run alembic`."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from connect.modules.concierge.infrastructure import models as concierge_models
from connect.modules.identity.infrastructure import models as identity_models
from connect.modules.tenants.infrastructure import models as tenant_models
from connect.modules.tenants.infrastructure import staff_repository as staff_models
from connect.platform.messaging import models as messaging_models
from connect.platform.persistence.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _load_model_metadata() -> None:
    """Import models so their tables are attached to metadata."""
    assert tenant_models.TenantRow.__tablename__
    assert messaging_models.OutboxRow.__tablename__
    assert concierge_models.VoiceCallRow.__tablename__
    assert concierge_models.LeadRow.__tablename__
    assert identity_models.UserRow.__tablename__
    assert staff_models.AuditRow.__tablename__


_load_model_metadata()


def _database_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url
    from connect.platform.config.settings import load_settings

    return load_settings().database_migration_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
