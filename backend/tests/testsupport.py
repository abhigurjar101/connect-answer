"""Database helpers shared by integration, migration, and isolation tests."""

from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True, slots=True)
class DatabaseUrls:
    admin: str
    app: str


def psycopg_url(url: str) -> str:
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql+psycopg2://")
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    return url


def app_url_for(admin_url: str) -> str:
    url = make_url(admin_url).set(username="connect_app", password="connect_app")
    return url.render_as_string(hide_password=False)


def _escaped(path: Path) -> str:
    return str(path).replace("%", "%%")


def run_alembic(url: str, revision: str, *, downgrade: bool = False) -> None:
    # `backend/alembic.ini` builds its paths from `%(here)s`, which fails when the checkout
    # path holds a `%` (a folder named `My%20Repo`, say). So the tests configure Alembic
    # in memory, with `%` escaped, and do not read the file.
    cfg = Config()
    cfg.set_main_option("script_location", _escaped(ROOT / "database" / "migrations"))
    cfg.set_main_option("prepend_sys_path", _escaped(ROOT / "backend" / "src"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    if downgrade:
        command.downgrade(cfg, revision)
    else:
        command.upgrade(cfg, revision)
