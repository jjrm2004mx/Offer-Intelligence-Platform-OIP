"""T73: ``0011_busqueda`` (MIG-0011), TAB-30 y TAB-31 de la parte D (design.md §5).

Sin base: el SQL de la migración crea lo mismo que el modelo, la copia congelada de los
catálogos coincide (DEC-179), de lo anterior solo amplía ``crawl_job``, los permisos son solo
los suyos (``oip_ingesta`` sin el alias del cliente) y la bajada limpia lo que no cabe en 0010.
Con base (``OIP_TEST_DATABASE_URL``): sube, baja y vuelve a subir y coincide con el modelo;
privilegios de cada rol, también por columna.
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
from oip.busqueda.modelos import MarcaOpcion, MotivoOpcion, Resultado
from oip.catalogos import CalidadPrecio, Condicion, Confianza, EstadoDisponibilidad, ModoCompra
from oip.entradas.capturas import Modalidad
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import tablas as tablas_a
from oip.persistencia.busqueda import tablas

RAIZ = Path(__file__).resolve().parent.parent
DIALECTO = postgresql.dialect()
_0011 = "0010_descubiertos:0011_busqueda"
T0 = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.UTC)


@pytest.fixture(scope="module")
def sql_0011() -> str:
    return tm._sql(command.upgrade, _0011)


def _migracion():
    from importlib import util

    ruta = RAIZ / "migrations" / "versions" / "0011_busqueda.py"
    spec = util.spec_from_file_location("m0011", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


# --- Sin base ------------------------------------------------------------------------------


def test_0011_crea_las_mismas_tablas_e_indices_que_el_modelo(sql_0011):
    generadas = tm._create_tables(sql_0011)
    assert set(generadas) == set(tablas.TABLAS)
    for nombre in tablas.TABLAS:
        _, esperado = tm._cuerpo(
            str(CreateTable(tablas.metadata.tables[nombre]).compile(dialect=DIALECTO))
        )
        # MIG-0014 agregó POR_ELEGIR (DEC-366); la copia de 0011 queda como estaba.
        esperado = frozenset(x.replace("'POR_ELEGIR', ", "") for x in esperado)
        esperado -= {"extra BOOLEAN DEFAULT false NOT NULL"}  # MIG-0021 (T102)
        assert generadas[nombre] == esperado, nombre
    generados = {s for s in tm._sentencias(sql_0011) if s.startswith("CREATE ") and "INDEX" in s}
    assert generados == {
        str(CreateIndex(i).compile(dialect=DIALECTO)).strip()
        for n in tablas.TABLAS
        for i in tablas.metadata.tables[n].indexes
    }
    assert _migracion().TABLAS == tablas.TABLAS


def test_0011_la_copia_congelada_coincide_con_los_catalogos():
    m = _migracion()
    assert m.ESTADOS == tuple(c.value for c in tablas.EstadoBusqueda)
    assert {*m.RESULTADOS, "POR_ELEGIR"} == {c.value for c in Resultado}  # MIG-0014
    assert m.MODALIDADES == tuple(c.value for c in Modalidad)
    assert m.GRUPOS == tuple(c.value for c in tablas.GrupoGuardado)
    assert m.CONDICIONES == tuple(c.value for c in Condicion)
    assert m.MODOS_COMPRA == tuple(c.value for c in ModoCompra)
    assert m.DISPONIBILIDADES == tuple(c.value for c in EstadoDisponibilidad)
    assert m.CONFIANZAS == tuple(c.value for c in Confianza)
    assert m.CALIDADES == tuple(c.value for c in CalidadPrecio)
    assert m.MOTIVOS == tuple(c.value for c in MotivoOpcion)
    assert m.MARCAS == tuple(c.value for c in MarcaOpcion)


def test_0011_oip_ingesta_lee_la_solicitud_sin_el_alias():
    columnas = [c.name for c in tablas_b.metadata.tables["client_request"].columns]
    sin_alias = _migracion().SOLICITUD_SIN_ALIAS
    assert "client_alias" in columnas
    assert set(sin_alias) == set(columnas) - {"client_alias"}


def test_0011_de_lo_anterior_solo_amplia_crawl_job(sql_0011):
    sentencias = tm._sentencias(sql_0011)
    alter = [s for s in sentencias if s.startswith("ALTER TABLE")]
    assert {re.match(r"ALTER TABLE (\w+)", s).group(1) for s in alter} == {"crawl_job"}
    agregadas = {
        m.group(1) for s in alter if (m := re.match(r"ALTER TABLE crawl_job ADD COLUMN (\w+)", s))
    }
    assert agregadas == set(tablas_a.COLUMNAS_0011)
    checks = {m.group(1) for s in alter if (m := re.search(r"ADD CONSTRAINT (\w+) CHECK", s))}
    assert checks == set(tablas_a.CHECKS_0011)
    # Sin FOREIGN KEY hacia TAB-30: la parte D se baja sin tocar la cola.
    assert not any("FOREIGN KEY" in s for s in alter)
    assert not any(s.startswith(("DROP TABLE", "DELETE ")) for s in sentencias)


def test_0011_da_a_cada_rol_solo_lo_suyo(sql_0011):
    grants = [s for s in tm._sentencias(sql_0011) if s.startswith("GRANT ")]
    columnas = ", ".join(_migracion().SOLICITUD_SIN_ALIAS)
    assert grants == [
        "GRANT SELECT, INSERT, UPDATE ON client_search TO oip_ingesta",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON client_search_option TO oip_ingesta",
        f"GRANT SELECT ({columnas}) ON client_request TO oip_ingesta",
        "GRANT SELECT ON client_search, client_search_option TO oip_avisos",
        "GRANT UPDATE (late_notified_at, ready_notified_at) ON client_search TO oip_avisos",
        "GRANT SELECT ON client_search, client_search_option TO oip_lector",
    ]
    texto = "\n".join(grants)
    assert "client_alias" not in texto
    for prohibida in ("TRUNCATE", "PASSWORD", " LOGIN", "CREATE ROLE"):
        assert prohibida not in texto


def test_0011_baja_quita_permisos_limpia_y_borra():
    sql = tm._sql(command.downgrade, "0011_busqueda:0010_descubiertos")
    sentencias = tm._sentencias(sql)
    assert re.findall(r"^DROP TABLE (\w+)", sql, flags=re.MULTILINE) == list(
        reversed(tablas.TABLAS)
    )
    borrar = [s for s in sentencias if s.startswith("DELETE ")]
    assert [re.match(r"DELETE FROM (\w+)", s).group(1) for s in borrar] == [
        "worker_receipt",
        "crawl_log",
        "crawl_job",
    ]
    assert all("search_id IS NOT NULL" in s for s in borrar)
    revocados = [s for s in sentencias if s.startswith("REVOKE ")]
    assert len(revocados) == 4
    primer_drop = next(i for i, s in enumerate(sentencias) if s.startswith("DROP TABLE"))
    assert all(sentencias.index(s) < primer_drop for s in revocados)
    quitadas = re.findall(r"ALTER TABLE crawl_job DROP COLUMN (\w+)", sql)
    assert set(quitadas) == set(tablas_a.COLUMNAS_0011)
    assert "DROP ROLE" not in sql


# --- Con base ------------------------------------------------------------------------------

motor = ti.motor


def _de_la_parte_d(diferencia) -> bool:
    if isinstance(diferencia, list):
        return any(_de_la_parte_d(d) for d in diferencia)
    for parte in diferencia[1:]:
        tabla = getattr(parte, "table", parte)
        if getattr(tabla, "name", tabla) in tablas.TABLAS:
            return True
    return False


def _columna(motor, rol: str, tabla: str, columna: str, privilegio: str) -> bool:
    with motor.connect() as conexion:
        return conexion.execute(
            text("SELECT has_column_privilege(:r, :t, :c, :p)"),
            {"r": rol, "t": tabla, "c": columna, "p": privilegio},
        ).scalar_one()


@pytest.mark.integracion
def test_0011_sube_baja_y_vuelve_a_subir_y_coincide_con_el_modelo(motor):
    from alembic.autogenerate import compare_metadata

    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "0011_busqueda")
    assert ti._revision(motor) == "0011_busqueda"
    with motor.connect() as conexion:
        contexto = MigrationContext.configure(conexion)
        diferencias = compare_metadata(contexto, tablas.metadata)
        de_a = compare_metadata(contexto, tablas_a.metadata)
    # ``extra`` llega en MIG-0021 (T102).
    assert {d[2] for d in (*diferencias, *de_a) if _es_extra(d)} == {"client_search", "crawl_job"}
    diferencias, de_a = ([d for d in ds if not _es_extra(d)] for ds in (diferencias, de_a))
    assert [d for d in diferencias if _de_la_parte_d(d)] == []
    assert [d for d in de_a if ti_crawl_job(d)] == []

    # Un REQUEST de una búsqueda con su bitácora: la bajada los borra; un TRACK se queda.
    with motor.begin() as c:
        for i, (tipo, busqueda, consulta) in enumerate(
            (("REQUEST", 1, "042100005264"), ("TRACK", None, None)), start=1
        ):
            c.execute(
                text(
                    "INSERT INTO crawl_job (id, retailer, kind, priority, target, state, attempts,"
                    " created_at, search_id, query) VALUES (:i, 'homedepot', :k, 20, 'x', 'HECHO',"
                    " 1, :t, :s, :q)"
                ),
                {"i": UUID(int=i), "k": tipo, "t": T0, "s": busqueda, "q": consulta},
            )
        c.execute(
            text(
                "INSERT INTO crawl_log (id, crawl_job_id, retailer, at, outcome, phase,"
                " access_mode) VALUES (:i, :j, 'homedepot', :t, 'OK', 1, 'api')"
            ),
            {"i": UUID(int=9), "j": UUID(int=1), "t": T0},
        )
    ti._alembic(motor, command.downgrade, "0010_descubiertos")
    assert ti._revision(motor) == "0010_descubiertos"
    assert not set(tablas.TABLAS) & set(inspect(motor).get_table_names())
    with motor.connect() as c:
        assert c.execute(text("SELECT count(*) FROM crawl_log")).scalar_one() == 0
        assert c.execute(text("SELECT kind FROM crawl_job")).scalars().all() == ["TRACK"]
        columnas = {col["name"] for col in inspect(c).get_columns("crawl_job")}
        assert not columnas & set(tablas_a.COLUMNAS_0011)
    with motor.begin() as c:
        c.execute(text("DELETE FROM crawl_job"))
    ti._alembic(motor, command.upgrade, "head")
    assert ti._revision(motor) == ti._HEAD


def _es_extra(diferencia) -> bool:
    return diferencia[0] == "add_column" and diferencia[3].name == "extra"


def ti_crawl_job(diferencia) -> bool:
    """Una diferencia de ``compare_metadata`` en ``crawl_job`` (lo que 0011 le agrega)."""
    if isinstance(diferencia, list):
        return any(ti_crawl_job(d) for d in diferencia)
    for parte in diferencia[1:]:
        tabla = getattr(parte, "table", parte)
        if getattr(tabla, "name", tabla) == "crawl_job":
            return True
    return False


@pytest.mark.integracion
def test_0011_privilegios_de_cada_rol(motor):
    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "head")
    for privilegio in ("SELECT", "INSERT", "UPDATE"):
        assert ti._privilegio(motor, "oip_ingesta", "client_search", privilegio), privilegio
        assert ti._privilegio(motor, "oip_ingesta", "client_search_option", privilegio)
    assert not ti._privilegio(motor, "oip_ingesta", "client_search", "DELETE")
    assert ti._privilegio(motor, "oip_ingesta", "client_search_option", "DELETE")
    for tabla in tablas.TABLAS:
        assert not ti._privilegio(motor, "oip_ingesta", tabla, "TRUNCATE"), tabla
        assert ti._privilegio(motor, "oip_avisos", tabla, "SELECT"), tabla
        assert not ti._privilegio(motor, "oip_avisos", tabla, "INSERT"), tabla
        assert not ti._privilegio(motor, "oip_avisos", tabla, "DELETE"), tabla
        assert ti._privilegio(motor, "oip_lector", tabla, "SELECT"), tabla
        for privilegio in ("INSERT", "UPDATE", "DELETE"):
            assert not ti._privilegio(motor, "oip_lector", tabla, privilegio), tabla
    # oip-avisos solo marca cuándo avisó.
    for columna in ("late_notified_at", "ready_notified_at"):
        assert _columna(motor, "oip_avisos", "client_search", columna, "UPDATE"), columna
    for columna in ("state", "outcome", "retailer_states"):
        assert not _columna(motor, "oip_avisos", "client_search", columna, "UPDATE"), columna
    # oip-ingesta lee la solicitud, pero nunca el alias del cliente.
    for columna in _migracion().SOLICITUD_SIN_ALIAS:
        assert _columna(motor, "oip_ingesta", "client_request", columna, "SELECT"), columna
    assert not _columna(motor, "oip_ingesta", "client_request", "client_alias", "SELECT")
    assert not ti._privilegio(motor, "oip_ingesta", "client_request", "SELECT")
