"""Entorno de Alembic de OIP (CMP-19; design.md §4, §5 y RNF-8).

- **Conexión:** la que pasa quien llama en ``config.attributes["connection"]`` (las pruebas
  de integración, con ``OIP_TEST_DATABASE_URL``); si no hay, la de ``url_de_conexion`` (T06,
  T23): ``OIP_DATABASE_URL`` **sin** contraseña y la contraseña del archivo del ``podman
  secret`` (``/run/secrets/oip_db_password``), como en el contenedor ``oip-migraciones``.
  La URL nunca está en el repo ni se escribe en los logs; un error de la URL sale sin ella.
- **Logs:** al arrancar se fija el logger ``psycopg`` en WARNING (T23; RNF-8).
- **Modo sin conexión** (``alembic upgrade head --sql``): solo genera el SQL de PostgreSQL;
  no necesita URL.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from oip.persistencia.repositorios import ErrorRepositorio
from oip.persistencia.repositorios.conexion import fijar_log_de_psycopg, url_de_conexion
from oip.persistencia.tablas import metadata

fijar_log_de_psycopg()

config = context.config
target_metadata = metadata


def _sin_conexion() -> None:
    context.configure(
        dialect_name="postgresql",
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _migrar(conexion) -> None:
    context.configure(connection=conexion, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


def _con_conexion() -> None:
    conexion = config.attributes.get("connection")
    if conexion is not None:
        _migrar(conexion)
        return
    error: RuntimeError | None = None
    try:
        url = url_de_conexion()
    except ErrorRepositorio as causa:
        # Sin encadenar: el mensaje ya viene sin la URL ni la contraseña (RNF-8).
        error = RuntimeError(str(causa))
    if error is not None:
        raise error
    motor = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        with motor.connect() as conexion:
            _migrar(conexion)
    finally:
        motor.dispose()


if context.is_offline_mode():
    _sin_conexion()
else:
    _con_conexion()
