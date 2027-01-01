"""T65 (65.1): MIG-0009 ``0009_adquisicion`` (TAB-21 a TAB-26, rol ``oip_ingesta``; CTR-26).

Sin base: el SQL de ``alembic upgrade --sql`` coincide con el modelo de
``oip.persistencia.adquisicion.tablas`` (copia congelada, DEC-179), no toca otra cosa que el
catálogo de ``alert.kind`` y da a cada rol solo lo suyo. Con base (``integracion``, la base
desechable de ``OIP_TEST_DATABASE_URL``): sube y baja limpia, y cada rol hace lo que necesita
con ``SET ROLE`` (``oip_ingesta`` carga un archivo de la parte B y usa la cola; ``oip_avisos``
solo lee y marca TAB-24; ``oip_lector`` solo lee TAB-21 a TAB-23). Ninguna prueba abre la red.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import re
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.migration import MigrationContext
from sqlalchemy import event, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError
from sqlalchemy.schema import CreateIndex, CreateTable

import test_migraciones as tm
import test_migraciones_integracion as ti
from config_tienda_prueba import configuracion_con_sucursales_prueba
from oip import cli
from oip.adquisicion import EstadoTrabajo, SiguienteIntento, TipoTrabajo, Trabajo
from oip.adquisicion.tipos import Resultado
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    Recibo,
    RepositorioAdquisicionPostgres,
    tablas,
)
from oip.persistencia.repositorios import ErrorRepositorio, RepositorioPostgres, crear_motor

RAIZ = Path(__file__).resolve().parent.parent
DIALECTO = postgresql.dialect()
_0009 = "0008_bitacora_bot:0009_adquisicion"
T0 = dt.datetime(2026, 11, 18, 18, 0, tzinfo=dt.UTC)


@pytest.fixture(scope="module")
def sql_0009() -> str:
    return tm._sql(command.upgrade, _0009)


def _migracion():
    from importlib import util

    ruta = RAIZ / "migrations" / "versions" / "0009_adquisicion.py"
    spec = util.spec_from_file_location("m0009", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


# --- Sin base ------------------------------------------------------------------------------


#: Lo que ``0010_descubiertos`` (T77) cambió en TAB-21, TAB-22 y TAB-24: renglones del modelo
#: vigente que 0009 no crea y su forma en 0009.
_DE_0010 = {
    # 0011_busqueda (T73) también agrega dos columnas a TAB-21.
    "crawl_job": (  # y 0021_consultas_extra (T102), otra
        {
            "category TEXT",
            "search_id BIGINT",
            "query TEXT",
            "extra BOOLEAN DEFAULT false NOT NULL",
        },
        {},
    ),
    "crawl_log": (set(), {"crawl_job_id UUID": "crawl_job_id UUID NOT NULL"}),
    "acquisition_notice": ({"reason TEXT"}, {}),
}
_CHECKS_DE_0010 = (
    *tablas.CHECKS_0011,
    "ck_crawl_job_category_catalogo",
    "ck_crawl_job_extra_solo_busqueda",  # MIG-0021
    "ck_crawl_log_sin_trabajo_solo_navegador",
    "ck_acquisition_notice_reason_catalogo",
    "ck_acquisition_notice_motivo_solo_alto",
)


def _como_en_0009(nombre: str, renglones: frozenset[str]) -> frozenset[str]:
    """El ``CREATE TABLE`` del modelo vigente como lo dejaba 0009 (antes de 0010, T77)."""
    quitar, cambiar = _DE_0010.get(nombre, (set(), {}))
    salida = set()
    for r in renglones:
        if r in quitar or any(f"CONSTRAINT {c} " in r for c in _CHECKS_DE_0010):
            continue
        r = cambiar.get(r, r)
        r = r.replace(
            "CONSTRAINT ck_acquisition_notice_comercio_pausa_o_alto CHECK ((kind IN ('PAUSA',"
            " 'DESCUBRIMIENTO_ALTO')) = (retailer IS NOT NULL))",
            "CONSTRAINT ck_acquisition_notice_comercio_solo_pausa CHECK ((kind = 'PAUSA') ="
            " (retailer IS NOT NULL))",
        )
        r = r.replace(", 'api', ", ", ").replace(", 'navegador')", ")")
        r = r.replace(", 'DESCUBRIMIENTO_ALTO')", ")")
        salida.add(r)
    return frozenset(salida)


def test_0009_crea_las_mismas_tablas_e_indices_que_el_modelo(sql_0009):
    generadas = tm._create_tables(sql_0009)
    assert set(generadas) == set(tablas.TABLAS)
    assert set(tablas.metadata.tables) == {
        *tablas.TABLAS,
        *tablas.TABLAS_0010,
        *tablas.TABLAS_0019,
    }
    for nombre in tablas.TABLAS:
        _, esperado = tm._cuerpo(
            str(CreateTable(tablas.metadata.tables[nombre]).compile(dialect=DIALECTO))
        )
        assert generadas[nombre] == _como_en_0009(nombre, esperado), nombre
    generados = {s for s in tm._sentencias(sql_0009) if s.startswith("CREATE ") and "INDEX" in s}
    assert generados == {
        str(CreateIndex(i).compile(dialect=DIALECTO)).strip()
        for n in tablas.TABLAS
        for i in tablas.metadata.tables[n].indexes
    }
    assert _migracion().TABLAS == tablas.TABLAS


def test_0009_de_lo_anterior_solo_amplia_el_catalogo_de_alert_kind(sql_0009):
    from oip.persistencia.avisos.protocolo import ClaseAviso

    sentencias = tm._sentencias(sql_0009)
    alter = [s for s in sentencias if s.startswith("ALTER TABLE")]
    assert alter == [
        "ALTER TABLE alert DROP CONSTRAINT ck_alert_kind_catalogo",
        "ALTER TABLE alert ADD CONSTRAINT ck_alert_kind_catalogo CHECK (kind IN"
        " ('INMEDIATO', 'AGRUPADO', 'RESUMEN', 'TIENDA', 'OPERATIVO'))",
    ]
    assert _migracion().CLASES_AVISO == tuple(c.value for c in ClaseAviso)
    assert not any(s.startswith("DROP ") for s in sentencias)


def test_0009_da_a_cada_rol_solo_lo_suyo(sql_0009):
    m = _migracion()
    grants = [s for s in tm._sentencias(sql_0009) if s.startswith("GRANT ")]
    propias = ", ".join(tablas.TABLAS)
    assert grants == [
        "GRANT USAGE ON SCHEMA public TO oip_ingesta",
        f"GRANT SELECT ON {', '.join(m.LECTURAS_CARGADOR)} TO oip_ingesta",
        f"GRANT INSERT ON {', '.join(m.ESCRITURAS_CARGADOR)} TO oip_ingesta",
        "GRANT UPDATE ON load_run TO oip_ingesta",
        f"GRANT SELECT, INSERT, UPDATE ON {propias} TO oip_ingesta",
        "GRANT SELECT, UPDATE ON acquisition_notice TO oip_avisos",
        "GRANT SELECT ON crawl_job, crawl_log, retailer_pause TO oip_lector",
    ]
    m0006 = tm._migracion("0006_rol_lector")
    assert m.LECTURAS_CARGADOR[: len(m0006.LECTURAS)] == m0006.LECTURAS
    todo = "\n".join(grants)
    for prohibida in ("client_request", "DELETE", "TRUNCATE", "PASSWORD", " LOGIN"):
        assert prohibida not in todo
    assert "config_version" not in f"{m.ESCRITURAS_CARGADOR}"
    assert "CONNECTION LIMIT 3" in sql_0009
    assert "current_database()" in sql_0009


def test_0009_baja_quita_permisos_limpia_los_operativos_y_borra_sin_borrar_el_rol():
    sql = tm._sql(command.downgrade, "0009_adquisicion:0008_bitacora_bot")
    sentencias = tm._sentencias(sql)
    assert re.findall(r"^DROP TABLE (\w+)", sql, flags=re.MULTILINE) == list(
        reversed(tablas.TABLAS)
    )
    assert "DROP ROLE" not in sql
    borrar = [s for s in sentencias if s.startswith("DELETE ")]
    assert borrar == [
        "DELETE FROM alert_attempt WHERE alert_id IN"
        " (SELECT id FROM alert WHERE kind = 'OPERATIVO')",
        "DELETE FROM alert WHERE kind = 'OPERATIVO'",
    ]
    restaura = next(s for s in sentencias if s.startswith("ALTER TABLE alert ADD"))
    assert "'OPERATIVO'" not in restaura
    revocados = [s for s in sentencias if s.startswith("REVOKE ")]
    assert len(revocados) == 7
    primer_drop = next(i for i, s in enumerate(sentencias) if s.startswith("DROP TABLE"))
    assert all(sentencias.index(s) < primer_drop for s in revocados)


# --- Con base ------------------------------------------------------------------------------

motor = ti.motor


def _como_rol(base, rol: str):
    """Un motor cuyas conexiones son de ``rol`` (``SET ROLE``, sin LOGIN ni contraseña)."""
    otro = crear_motor(base.url)

    @event.listens_for(otro, "connect")
    def _rol(conexion_dbapi, _registro):
        with conexion_dbapi.cursor() as cursor:
            cursor.execute(f"SET ROLE {rol}")
        conexion_dbapi.commit()

    return otro


def _de_la_parte_a(diferencia) -> bool:
    """``True`` si una diferencia de ``compare_metadata`` es de TAB-21 a TAB-26 (las demás
    tablas no están en este ``MetaData`` y salen como "sobran")."""
    if isinstance(diferencia, list):
        return any(_de_la_parte_a(d) for d in diferencia)
    for parte in diferencia[1:]:
        tabla = getattr(parte, "table", parte)
        if getattr(tabla, "name", tabla) in tablas.TABLAS:
            return True
    return False


@pytest.mark.integracion
def test_0009_sube_baja_y_vuelve_a_subir_y_coincide_con_el_modelo(motor):
    from alembic.autogenerate import compare_metadata

    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "head")
    assert ti._revision(motor) == ti._HEAD
    with motor.connect() as conexion:
        diferencias = compare_metadata(MigrationContext.configure(conexion), tablas.metadata)
    assert set(tablas.TABLAS) <= set(inspect(motor).get_table_names())
    assert [d for d in diferencias if _de_la_parte_a(d)] == []

    # Un mensaje OPERATIVO con su intento: la bajada lo borra para regresar el CHECK.
    with motor.begin() as c:
        c.execute(
            text(
                "INSERT INTO alert (id, kind, decided_at, attempts) VALUES (:i, 'OPERATIVO', :t, 1)"
            ),
            {"i": UUID(int=1), "t": T0},
        )
        c.execute(
            text("INSERT INTO alert_attempt (alert_id, attempted_at, ok) VALUES (:i, :t, true)"),
            {"i": UUID(int=1), "t": T0},
        )
    ti._alembic(motor, command.downgrade, "0008_bitacora_bot")
    assert ti._revision(motor) == "0008_bitacora_bot"
    assert not set(tablas.TABLAS) & set(inspect(motor).get_table_names())
    with motor.connect() as c:
        assert c.execute(text("SELECT count(*) FROM alert")).scalar_one() == 0
        existe = c.execute(text("SELECT count(*) FROM pg_roles WHERE rolname = 'oip_ingesta'"))
        assert existe.scalar_one() == 1  # los roles son de todo el servidor
    assert not ti._privilegio(motor, "oip_ingesta", "load_run", "SELECT")
    ti._alembic(motor, command.upgrade, "head")
    assert ti._revision(motor) == ti._HEAD


@pytest.mark.integracion
def test_0009_privilegios_de_cada_rol(motor):
    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "head")
    m = _migracion()
    for tabla in tablas.TABLAS:
        for privilegio in ("SELECT", "INSERT", "UPDATE"):
            assert ti._privilegio(motor, "oip_ingesta", tabla, privilegio), (tabla, privilegio)
        for privilegio in ("DELETE", "TRUNCATE"):
            assert not ti._privilegio(motor, "oip_ingesta", tabla, privilegio), tabla
    for tabla in tablas_b.metadata.tables:
        escribe = tabla in m.ESCRITURAS_CARGADOR
        assert ti._privilegio(motor, "oip_ingesta", tabla, "INSERT") is escribe, tabla
        assert ti._privilegio(motor, "oip_ingesta", tabla, "UPDATE") is (tabla == "load_run")
        assert not ti._privilegio(motor, "oip_ingesta", tabla, "DELETE"), tabla
    assert not ti._privilegio(motor, "oip_ingesta", "client_request", "SELECT")
    for tabla in ("alert", "bot_event", "trip"):
        assert not ti._privilegio(motor, "oip_ingesta", tabla, "SELECT"), tabla
    assert ti._privilegio(motor, "oip_avisos", "acquisition_notice", "UPDATE")
    for tabla in tablas.TABLAS:
        if tabla != "acquisition_notice":
            assert not ti._privilegio(motor, "oip_avisos", tabla, "SELECT"), tabla
    for tabla in tablas.TABLAS:
        # El latido del Worker lo lee desde MIG-0013 (pantalla Inicio) y los recibos, desde
        # MIG-0020 (Artículos separa lo de clientes).
        lee = tabla != "acquisition_notice"
        assert ti._privilegio(motor, "oip_lector", tabla, "SELECT") is lee, tabla
        assert not ti._privilegio(motor, "oip_lector", tabla, "INSERT"), tabla
    with motor.connect() as c:
        fila = c.execute(
            text(
                "SELECT rolcanlogin, rolconnlimit, rolsuper FROM pg_roles"
                " WHERE rolname = 'oip_ingesta'"
            )
        ).one()
    assert (fila.rolcanlogin, fila.rolconnlimit, fila.rolsuper) == (False, 3, False)


@pytest.mark.integracion
def test_0009_oip_ingesta_carga_un_archivo_de_la_parte_b_y_usa_la_cola(motor):
    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "head")
    RepositorioPostgres(motor).guardar_version_configuracion(
        configuracion_con_sucursales_prueba(), cargada_en=T0 - dt.timedelta(days=1)
    )
    ingesta = _como_rol(motor, "oip_ingesta")
    try:
        salida, errores = io.StringIO(), io.StringIO()
        codigo = cli.main(
            [
                "cargar",
                str(RAIZ / "tests" / "fixtures" / "archivos" / "b34c_vps.jsonl"),
                "--instante",
                T0.isoformat(),
            ],
            repositorio=lambda: RepositorioPostgres(ingesta),
            salida=salida,
            errores=errores,
        )
        assert codigo == 0, errores.getvalue()
        assert json.loads(salida.getvalue())["loaded"] == 1
        with motor.connect() as c:  # y la evaluó al final de la carga (TAB-10)
            assert c.execute(text("SELECT count(*) FROM evaluation")).scalar_one() == 1

        repo = RepositorioAdquisicionPostgres(ingesta)
        trabajo = Trabajo(
            id=str(UUID(int=0x65)),
            comercio="homedepot",
            tipo=TipoTrabajo.DISCOVER,
            objetivo="tools",
            estado=EstadoTrabajo.PENDIENTE,
            creado_en=T0,
        )
        repo.crear_trabajos([trabajo])
        assert repo.tomar(["homedepot"], T0, T0 + dt.timedelta(minutes=30)).id == trabajo.id
        consulta = ConsultaRegistrada(
            UUID(int=0x66), trabajo.id, "homedepot", T0, Resultado.OK, fase=1
        )
        assert repo.cerrar(0, consulta, SiguienteIntento(EstadoTrabajo.HECHO))
        assert repo.barrer(T0) == 0
        aviso = AvisoAdquisicion(UUID(int=0x67), ClaseAvisoAdquisicion.WORKER_CAIDO, T0)
        repo.avisar(aviso)
        repo.latido(Latido(True, 1, T0))
        repo.guardar_recibo(Recibo(trabajo.id, "clave", T0))
        assert repo.catalogo(T0).publicaciones  # lee la parte B
        assert repo.ultimo_latido(aceptado=True) == Latido(True, 1, T0)
        with pytest.raises(DBAPIError, match=ti._SIN_PERMISO), ingesta.begin() as c:
            c.execute(text("DELETE FROM crawl_log"))
        with pytest.raises(DBAPIError, match=ti._SIN_PERMISO), ingesta.begin() as c:
            c.execute(text("SELECT * FROM client_request"))
    finally:
        ingesta.dispose()

    avisos = _como_rol(motor, "oip_avisos")
    try:
        fuente = RepositorioAdquisicionPostgres(avisos)
        assert [a.id for a in fuente.avisos(pendientes=True)] == [UUID(int=0x67)]
        assert fuente.marcar_aviso(UUID(int=0x67), UUID(int=0x68))
        with pytest.raises(ErrorRepositorio):
            fuente.trabajos_abiertos()  # TAB-21 no es suya
    finally:
        avisos.dispose()


@pytest.mark.integracion
def test_0009_oip_avisos_manda_un_operativo_con_sus_permisos(motor):
    from config_v3 import configuracion_v3
    from oip.avisos.servicio import Servicio
    from oip.avisos.telegram import EmisorFalso
    from oip.persistencia.avisos import ClaseAviso, RepositorioAvisosPostgres
    from oip.viajes.reconsulta import ReConsultaSinParteA

    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "head")
    RepositorioAdquisicionPostgres(motor).avisar(
        AvisoAdquisicion(UUID(int=0x69), ClaseAvisoAdquisicion.IDENTIDAD, T0)
    )
    rol = _como_rol(motor, "oip_avisos")
    try:
        avisos = RepositorioAvisosPostgres(rol)
        emisor = EmisorFalso([True], reloj=lambda: T0)
        Servicio(
            avisos.base,
            avisos,
            configuracion_v3(),
            emisor,
            ReConsultaSinParteA(),
            "America/Tijuana",
            url_tablero="https://oip.ejemplo.test",
            desde=T0,
            operativos=RepositorioAdquisicionPostgres(rol),
        ).tick(T0)
        assert len(emisor.enviados) == 1
        mensaje = avisos.leer_aviso(UUID(int=0x69))
        assert mensaje.clase is ClaseAviso.OPERATIVO and mensaje.entregado_en == T0
        assert RepositorioAdquisicionPostgres(rol).avisos(pendientes=True) == ()
    finally:
        rol.dispose()
