"""T77: ``0010_descubiertos`` (MIG-0010), TAB-28 y TAB-29 de la parte A (design.md §13.5).

Sin base: el SQL de la migración crea lo mismo que el modelo, la copia congelada de los
catálogos coincide (DEC-179), los permisos son solo los suyos y la bajada limpia lo que no cabe
en 0009. Con base (``OIP_TEST_DATABASE_URL``): sube, baja y vuelve a subir y coincide con el
modelo; privilegios de ``oip_ingesta`` y ``oip_lector``.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

import test_migraciones as tm
import test_migraciones_integracion as ti
from oip.adquisicion.tipos import MotivoAlto
from oip.catalogos import Categoria
from oip.configuracion import ModoAcceso
from oip.persistencia.adquisicion import tablas
from oip.persistencia.adquisicion.protocolo import ClaseAvisoAdquisicion

RAIZ = Path(__file__).resolve().parent.parent
DIALECTO = postgresql.dialect()
_0010 = "0009_adquisicion:0010_descubiertos"
T0 = dt.datetime(2026, 12, 17, 18, 0, tzinfo=dt.UTC)


@pytest.fixture(scope="module")
def sql_0010() -> str:
    return tm._sql(command.upgrade, _0010)


def _migracion():
    from importlib import util

    ruta = RAIZ / "migrations" / "versions" / "0010_descubiertos.py"
    spec = util.spec_from_file_location("m0010", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


# --- Sin base ------------------------------------------------------------------------------


def test_0010_crea_las_mismas_tablas_e_indices_que_el_modelo(sql_0010):
    # 0010 solo crea TAB-28 y TAB-29; lo que 0011 agrega a TAB-21 lo prueba test_t73_migracion.
    generadas = tm._create_tables(sql_0010)
    assert set(generadas) == set(tablas.TABLAS_0010)
    for nombre in tablas.TABLAS_0010:
        _, esperado = tm._cuerpo(
            str(CreateTable(tablas.metadata.tables[nombre]).compile(dialect=DIALECTO))
        )
        # 0020 quita el CHECK de la categoría (T97).
        if nombre == "discovered_item":
            esperado = {
                *esperado,
                "CONSTRAINT ck_discovered_item_filtro_con_categoria"
                " CHECK (NOT passes_prefilter OR oip_category IS NOT NULL)",
            }
        # El CHECK del itemId lo amplía 0015 (T81; test_t81_otros_comercios).
        antes = {c.replace("item_id_digitos", "item_id_9_digitos").replace("{5,15}", "{9}")
                 for c in esperado}  # fmt: skip
        assert generadas[nombre] == antes, nombre
    generados = {s for s in tm._sentencias(sql_0010) if s.startswith("CREATE ") and "INDEX" in s}
    assert generados == {
        str(CreateIndex(i).compile(dialect=DIALECTO)).strip()
        for n in tablas.TABLAS_0010
        for i in tablas.metadata.tables[n].indexes
    }
    assert _migracion().TABLAS == tablas.TABLAS_0010


def test_0010_la_copia_congelada_coincide_con_los_catalogos():
    m = _migracion()
    assert m.CATEGORIAS == tuple(c.value for c in Categoria)
    assert m.MOTIVOS_ALTO == tuple(c.value for c in MotivoAlto)
    assert m.CLASES == tuple(c.value for c in ClaseAvisoAdquisicion)
    assert set(m.MODOS) == {*(c.value for c in ModoAcceso), "navegador"}
    assert set(m.MODOS) - set(m.MODOS_ANTES) == {"api", "navegador"}


def test_0010_de_lo_anterior_solo_amplia_tab_21_22_y_24(sql_0010):
    alter = [s for s in tm._sentencias(sql_0010) if s.startswith("ALTER TABLE")]
    assert {re.match(r"ALTER TABLE (\w+)", s).group(1) for s in alter} == {
        "crawl_job",
        "crawl_log",
        "acquisition_notice",
    }
    assert "ALTER TABLE crawl_log ALTER COLUMN crawl_job_id DROP NOT NULL" in alter
    assert not any(s.startswith(("DROP TABLE", "DELETE ")) for s in tm._sentencias(sql_0010))


def test_0010_da_a_cada_rol_solo_lo_suyo(sql_0010):
    grants = [s for s in tm._sentencias(sql_0010) if s.startswith("GRANT ")]
    assert grants == [
        "GRANT SELECT, INSERT, UPDATE ON discovery_page, discovered_item TO oip_ingesta",
        "GRANT SELECT ON discovery_page, discovered_item TO oip_lector",
    ]
    for prohibida in ("DELETE", "TRUNCATE", "PASSWORD", " LOGIN", "CREATE ROLE"):
        assert prohibida not in "\n".join(grants)


def test_0010_baja_quita_permisos_limpia_y_borra():
    sql = tm._sql(command.downgrade, "0010_descubiertos:0009_adquisicion")
    sentencias = tm._sentencias(sql)
    assert re.findall(r"^DROP TABLE (\w+)", sql, flags=re.MULTILINE) == list(
        reversed(tablas.TABLAS_0010)
    )
    borrar = [s for s in sentencias if s.startswith("DELETE ")]
    assert borrar == [
        "DELETE FROM acquisition_notice WHERE kind = 'DESCUBRIMIENTO_ALTO'",
        "DELETE FROM crawl_log WHERE crawl_job_id IS NULL OR access_mode NOT IN"
        " ('api_feed', 'http', 'browser', 'browser_stealth')",
    ]
    revocados = [s for s in sentencias if s.startswith("REVOKE ")]
    assert len(revocados) == 2
    primer_drop = next(i for i, s in enumerate(sentencias) if s.startswith("DROP TABLE"))
    assert all(sentencias.index(s) < primer_drop for s in revocados)
    assert "DROP ROLE" not in sql


# --- Con base ------------------------------------------------------------------------------

motor = ti.motor


def _de_la_parte_a(diferencia) -> bool:
    if isinstance(diferencia, list):
        return any(_de_la_parte_a(d) for d in diferencia)
    if _de_0011(diferencia):
        return False
    for parte in diferencia[1:]:
        tabla = getattr(parte, "table", parte)
        if getattr(tabla, "name", tabla) in {*tablas.TABLAS, *tablas.TABLAS_0010}:
            return True
    return False


def _de_0011(diferencia) -> bool:
    """Lo que ``0011_busqueda`` (T73) y ``0021_consultas_extra`` (T102) agregan a TAB-21: en 0010
    todavía no está."""
    if diferencia[0] == "add_column":
        return diferencia[2] == "crawl_job" and diferencia[3].name in (
            *tablas.COLUMNAS_0011,
            "extra",
        )
    if diferencia[0] == "add_constraint":
        return getattr(diferencia[1], "name", None) in tablas.CHECKS_0011
    return False


@pytest.mark.integracion
def test_0010_sube_baja_y_vuelve_a_subir_y_coincide_con_el_modelo(motor):
    from alembic.autogenerate import compare_metadata

    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "0010_descubiertos")
    assert ti._revision(motor) == "0010_descubiertos"
    with motor.connect() as conexion:
        diferencias = compare_metadata(MigrationContext.configure(conexion), tablas.metadata)
    assert [d for d in diferencias if _de_la_parte_a(d)] == []

    # Lo que no cabe en 0009: un ALTO sin trabajo y su aviso. La bajada los borra.
    with motor.begin() as c:
        c.execute(
            text(
                "INSERT INTO crawl_log (id, crawl_job_id, retailer, at, outcome, phase,"
                " access_mode, error_code) VALUES (:i, NULL, 'homedepot', :t, 'BLOQUEADA', 1,"
                " 'navegador', 'CAPTCHA')"
            ),
            {"i": UUID(int=7), "t": T0},
        )
        c.execute(
            text(
                "INSERT INTO acquisition_notice (id, kind, retailer, raised_at, reason)"
                " VALUES (:i, 'DESCUBRIMIENTO_ALTO', 'homedepot', :t, 'CAPTCHA')"
            ),
            {"i": UUID(int=8), "t": T0},
        )
    ti._alembic(motor, command.downgrade, "0009_adquisicion")
    assert ti._revision(motor) == "0009_adquisicion"
    assert not set(tablas.TABLAS_0010) & set(inspect(motor).get_table_names())
    with motor.connect() as c:
        assert c.execute(text("SELECT count(*) FROM crawl_log")).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM acquisition_notice")).scalar_one() == 0
        columnas = {col["name"] for col in inspect(c).get_columns("crawl_job")}
        assert "category" not in columnas
    ti._alembic(motor, command.upgrade, "head")
    assert ti._revision(motor) == ti._HEAD


@pytest.mark.integracion
def test_0010_privilegios_de_cada_rol(motor):
    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "head")
    for tabla in tablas.TABLAS_0010:
        for privilegio in ("SELECT", "INSERT", "UPDATE"):
            assert ti._privilegio(motor, "oip_ingesta", tabla, privilegio), (tabla, privilegio)
        for privilegio in ("DELETE", "TRUNCATE"):
            assert not ti._privilegio(motor, "oip_ingesta", tabla, privilegio), tabla
        assert ti._privilegio(motor, "oip_lector", tabla, "SELECT"), tabla
        for privilegio in ("INSERT", "UPDATE", "DELETE"):
            assert not ti._privilegio(motor, "oip_lector", tabla, privilegio), tabla
        assert not ti._privilegio(motor, "oip_avisos", tabla, "SELECT"), tabla
