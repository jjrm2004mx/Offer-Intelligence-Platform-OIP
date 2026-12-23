"""T79: ``0013_configuracion`` (MIG-0013), TAB-32 y el rol ``oip_config`` (DEC-361, DEC-362).

Sin base: el SQL de la migración crea lo mismo que el modelo, la copia congelada coincide
(DEC-179), nada de lo anterior cambia y cada rol recibe solo lo suyo. Con base
(``OIP_TEST_DATABASE_URL``): sube, baja y vuelve a subir con versiones ya guardadas.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from alembic import command
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

import test_migraciones as tm
import test_migraciones_integracion as ti
from config_v4 import configuracion_v4
from oip.persistencia.configurable import CambioNuevo, RepositorioCambiosPostgres, tablas
from oip.persistencia.configurable._filas import fila_avance
from oip.persistencia.configurable.protocolo import Avance
from oip.persistencia.repositorios import RepositorioPostgres

RAIZ = Path(__file__).resolve().parent.parent
DIALECTO = postgresql.dialect()
SUBIR = "0012_lector_solicitudes:0013_configuracion"
T0 = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.UTC)


@pytest.fixture(scope="module")
def sql() -> str:
    return tm._sql(command.upgrade, SUBIR)


def _migracion():
    from importlib import util

    ruta = RAIZ / "migrations" / "versions" / "0013_configuracion.py"
    spec = util.spec_from_file_location("m0013", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


# --- Sin base ------------------------------------------------------------------------------


def test_0013_crea_la_misma_tabla_que_el_modelo(sql):
    generadas = tm._create_tables(sql)
    assert set(generadas) == set(tablas.TABLAS) == {_migracion().TABLA}
    _, esperado = tm._cuerpo(
        str(CreateTable(tablas.metadata.tables["config_change"]).compile(dialect=DIALECTO))
    )
    assert generadas["config_change"] == esperado


def test_0013_la_copia_congelada_coincide_con_el_codigo():
    m = _migracion()
    assert m.TIPOS == tuple(c.value for c in tablas.TipoCambio)
    assert m.MAX_NOTA == tablas.MAX_NOTA
    # Las columnas que oip-ingesta puede actualizar son las que escribe ``anotar_avance``.
    assert set(m.AVANCE) == set(fila_avance(Avance(1, 1, 0, T0)))


def test_0013_no_cambia_nada_de_lo_anterior(sql):
    sentencias = tm._sentencias(sql)
    assert not [
        s
        for s in sentencias
        if s.startswith(("ALTER TABLE", "DROP", "DELETE", "UPDATE ")) and "alembic_version" not in s
    ]


def test_0013_da_a_cada_rol_solo_lo_suyo(sql):
    grants = [s for s in tm._sentencias(sql) if s.startswith("GRANT ")]
    assert grants == [
        "GRANT USAGE ON SCHEMA public TO oip_config",
        "GRANT SELECT, INSERT ON config_version, config_change TO oip_config",
        "GRANT USAGE ON SEQUENCE config_version_id_seq TO oip_config",
        "GRANT SELECT, UPDATE (recalc_total, recalc_done, recalc_changed, recalc_finished_at)"
        " ON config_change TO oip_ingesta",
        "GRANT SELECT ON config_change, worker_heartbeat TO oip_lector",
    ]
    crear = _migracion().SQL_CREAR_ROL
    assert "NOLOGIN" in crear and "NOSUPERUSER" in crear and "PASSWORD" not in sql.upper()


def test_0013_baja_quita_permisos_y_borra_solo_su_tabla():
    bajada = tm._sql(command.downgrade, "0013_configuracion:0012_lector_solicitudes")
    sentencias = tm._sentencias(bajada)
    assert [s for s in sentencias if s.startswith("DROP ")] == ["DROP TABLE config_change"]
    primer_drop = sentencias.index("DROP TABLE config_change")
    revocados = [i for i, s in enumerate(sentencias) if s.startswith("REVOKE ")]
    assert len(revocados) == 5 and all(i < primer_drop for i in revocados)
    assert not [s for s in sentencias if s.startswith("DELETE ") and "config_version" in s]


# --- Con base ------------------------------------------------------------------------------

motor = ti.motor


def _esquema(m):
    with m.connect() as c:
        inspector = inspect(MigrationContext.configure(c).connection)
        return {
            t: sorted(col["name"] for col in inspector.get_columns(t))
            for t in inspector.get_table_names()
        }


@pytest.mark.integracion
def test_0013_sube_baja_y_vuelve_a_subir_con_versiones_guardadas(motor):
    ti._alembic(motor, command.upgrade, "0012_lector_solicitudes")
    antes = _esquema(motor)
    base = RepositorioPostgres(motor)
    archivo, _ = base.guardar_version_configuracion(configuracion_v4(), cargada_en=T0)
    ti._alembic(motor, command.upgrade, "0013_configuracion")
    assert set(_esquema(motor)) - set(antes) == {"config_change"}
    repo = RepositorioCambiosPostgres(motor, motor)
    nueva = configuracion_v4(version="2026-12-18.T2", levels__min_per_unit__amount=12)
    guardada = repo.guardar(nueva, CambioNuevo(archivo.id, "jesus"), T0 + dt.timedelta(hours=1))
    assert repo.cambio(guardada.id).base == archivo.id
    ti._alembic(motor, command.downgrade, "0012_lector_solicitudes")
    assert _esquema(motor) == antes
    # La versión que se guardó desde el tablero sigue activa: no se pierden sus valores.
    activa = base.version_configuracion_activa(T0 + dt.timedelta(hours=2))
    assert activa.id == guardada.id
    assert activa.configuracion.contenido.levels.min_per_unit.amount == 12
    ti._alembic(motor, command.upgrade, "head")
    assert repo.cambio(guardada.id) is None
    assert repo.historial(T0 + dt.timedelta(hours=2), 5)[0].id == guardada.id


@pytest.mark.integracion
def test_0013_el_rol_queda_sin_login_con_limite_y_con_tiempo_maximo(motor):
    ti._alembic(motor, command.upgrade, "0013_configuracion")
    with motor.connect() as c:
        fila = c.execute(
            text(
                "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolconnlimit, rolconfig"
                " FROM pg_roles WHERE rolname = 'oip_config'"
            )
        ).one()
        assert tuple(fila)[:5] == (False, False, False, False, 2)
        assert "statement_timeout=5s" in fila.rolconfig
        privilegios = {
            (f.table_name, f.privilege_type)
            for f in c.execute(
                text(
                    "SELECT table_name, privilege_type FROM information_schema.role_table_grants"
                    " WHERE grantee = 'oip_config'"
                )
            )
        }
    assert privilegios == {
        (tabla, permiso)
        for tabla in ("config_version", "config_change")
        for permiso in ("SELECT", "INSERT")
    }
