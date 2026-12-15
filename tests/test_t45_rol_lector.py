"""T45 (45.1): MIG-0006 y el rol ``oip_lector`` contra PostgreSQL + TimescaleDB.

Se saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233; las corre el bloque 2 en Rocky). Reusan el
fixture de base desechable de ``test_migraciones_integracion``. El rol ``oip_lector`` es de todo
el servidor: la prueba nunca le toca ``LOGIN`` ni contraseña y deja la base en ``head``, de modo
que sus ajustes de rol quedan puestos. Los roles de prueba se borran al final.
"""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import test_migraciones_integracion as base
from test_migraciones_integracion import _alembic, _con_timescale, _revision

pytestmark = pytest.mark.integracion

motor = base.motor

LECTURAS = (
    "config_version",
    "load_run",
    "load_rejection",
    "product",
    "product_identifier",
    "listing",
    "price_observation",
    "availability_observation",
    "amazon_listing_observation",
    "local_comparable",
    "local_estimate",
    "msrp_capture",
    "local_demand",
    "evaluation",
    "evaluation_channel",
    "open_opportunity",
)
#: MIG-0007 (T57) da al lector ``store_visit`` y ``opportunity_outcome`` (decisión de Jesús del
#: 2026-12-14); estas dos le siguen prohibidas.
PROHIBIDAS = ("client_request", "ingest_receipt")
SIN_PERMISOS = "oip_t45_sin_permisos"
_RECHAZO = r"permission denied|read-only"


def _como_lector(motor, sentencia: str):
    """Corre una sentencia como ``oip_lector`` (SET ROLE, sin LOGIN) en una transacción."""
    with motor.connect() as conexion, conexion.begin():
        conexion.execute(text("SET LOCAL ROLE oip_lector"))
        return conexion.execute(text(sentencia)).fetchall()


def _fila_del_rol(motor, rol: str):
    with motor.connect() as conexion:
        return conexion.execute(
            text(
                "SELECT rolcanlogin, rolconnlimit, rolsuper, rolcreatedb, rolcreaterole, "
                "rolreplication, rolbypassrls, rolconfig FROM pg_roles WHERE rolname = :r"
            ),
            {"r": rol},
        ).first()


def _privilegios_de_base(motor, rol: str) -> tuple[bool, bool]:
    with motor.connect() as conexion:
        return tuple(
            conexion.execute(
                text("SELECT has_database_privilege(:r, current_database(), :p)"),
                {"r": rol, "p": privilegio},
            ).scalar_one()
            for privilegio in ("CONNECT", "TEMPORARY")
        )


@pytest.fixture
def rol_sin_permisos(motor):
    """Un rol nuevo sin permisos propios: lo que tenga lo hereda de ``PUBLIC``."""
    with motor.begin() as conexion:
        conexion.execute(text(f"DROP ROLE IF EXISTS {SIN_PERMISOS}"))
        conexion.execute(text(f"CREATE ROLE {SIN_PERMISOS} NOLOGIN"))
    try:
        yield SIN_PERMISOS
    finally:
        with motor.begin() as conexion:
            conexion.execute(text(f"DROP ROLE IF EXISTS {SIN_PERMISOS}"))


def test_el_lector_lee_las_16_y_no_escribe_ni_lee_lo_demas(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")

    for tabla in LECTURAS:
        assert isinstance(_como_lector(motor, f"SELECT * FROM {tabla} LIMIT 1"), list), tabla  # noqa: S608

    with pytest.raises(DBAPIError, match=_RECHAZO):
        _como_lector(motor, "INSERT INTO evaluation DEFAULT VALUES")
    with pytest.raises(DBAPIError, match=_RECHAZO):
        _como_lector(motor, "CREATE TEMP TABLE t45_temporal (a int)")
    for tabla in PROHIBIDAS:
        with pytest.raises(DBAPIError, match=_RECHAZO):
            _como_lector(motor, f"SELECT * FROM {tabla}")  # noqa: S608


def test_public_ya_no_conecta_y_el_rol_queda_acotado(motor, rol_sin_permisos):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")

    assert _privilegios_de_base(motor, rol_sin_permisos) == (False, False)
    assert _privilegios_de_base(motor, "oip_lector") == (True, False)

    (_, limite, superusuario, crea_bases, crea_roles, replica, salta_rls, config) = _fila_del_rol(
        motor, "oip_lector"
    )
    assert limite == 5
    assert not (superusuario or crea_bases or crea_roles or replica or salta_rls)
    assert "default_transaction_read_only=on" in config
    assert "statement_timeout=5s" in config


def test_la_bajada_quita_lo_del_lector_y_devuelve_public(motor, rol_sin_permisos):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    antes = _fila_del_rol(motor, "oip_lector")

    _alembic(motor, command.downgrade, "0005_tab12_por_observacion")
    assert _revision(motor) == "0005_tab12_por_observacion"

    # El rol sigue (es de todo el servidor) pero ya no lee nada y sin sus dos ajustes.
    despues = _fila_del_rol(motor, "oip_lector")
    assert despues is not None
    assert despues.rolcanlogin == antes.rolcanlogin
    assert not any(
        ajuste.startswith(("default_transaction_read_only", "statement_timeout"))
        for ajuste in despues.rolconfig or ()
    )
    with motor.connect() as conexion:
        for tabla in LECTURAS:
            leible = conexion.execute(
                text("SELECT has_table_privilege('oip_lector', :t, 'SELECT')"), {"t": tabla}
            ).scalar_one()
            assert not leible, tabla
        # PUBLIC conserva USAGE en ``public`` (PostgreSQL 15+): se mira el GRANT directo.
        usa_esquema = conexion.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_namespace n, aclexplode(n.nspacl) a"
                " WHERE n.nspname = 'public' AND a.grantee = 'oip_lector'::regrole"
                " AND a.privilege_type = 'USAGE')"
            )
        ).scalar_one()
    assert not usa_esquema
    assert _privilegios_de_base(motor, "oip_lector") == (True, True)  # solo por PUBLIC
    assert _privilegios_de_base(motor, rol_sin_permisos) == (True, True)

    # Subir otra vez con el rol ya creado: no le cambia LOGIN y repone todo.
    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == base._HEAD
    de_nuevo = _fila_del_rol(motor, "oip_lector")
    assert de_nuevo.rolcanlogin == antes.rolcanlogin
    assert de_nuevo.rolconnlimit == 5
    assert sorted(de_nuevo.rolconfig) == sorted(antes.rolconfig)
    assert isinstance(_como_lector(motor, "SELECT * FROM evaluation LIMIT 1"), list)
