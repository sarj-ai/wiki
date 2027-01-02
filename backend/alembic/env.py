import asyncio
from importlib import import_module
from pkgutil import iter_modules
from typing import TYPE_CHECKING

from alembic import context

from app import models
from app.database import Base, build_engine, close_connector
from app.database_config import database_settings


if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

config = context.config

for module in iter_modules(models.__path__):
    import_module(f"{models.__name__}.{module.name}")
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    if database_settings.DATABASE_URL is None:
        raise RuntimeError("Offline migrations require DATABASE_URL")
    context.configure(
        url=str(database_settings.DATABASE_URL),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = build_engine()
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()
    await close_connector()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
