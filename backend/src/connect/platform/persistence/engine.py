"""Engine and session factory for the restricted application role."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from connect.platform.config.settings import Settings

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def get_engine(settings: Settings) -> Engine:
    global _engine, _factory
    if _engine is None:
        _engine = create_engine(
            settings.database_url,
            pool_pre_ping=True,
            connect_args={"options": "-c timezone=utc"},
        )
        _factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def get_sessionmaker(settings: Settings) -> sessionmaker[Session]:
    get_engine(settings)
    if _factory is None:
        raise RuntimeError("database session factory was not created")
    return _factory


def dispose_engine() -> None:
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _factory = None
