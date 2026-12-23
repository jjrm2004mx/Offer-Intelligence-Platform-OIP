"""Pruebas de T27: oportunidad abierta y reevaluación, orden y disparo (DEC-291; TAB-12,
CMP-18, CMP-21; REQ §3.1 punto 10 y §3.2.5; T22-tester-2, 3 y 4 del #34).

- **TAB-12 por la observación de la oferta** (DEC-291 1): una observación vieja de la
  publicación evaluada después (por DEC-284, en un archivo posterior o al mismo instante) no
  cierra la oportunidad.
- **La reevaluación gana a su anterior** (DEC-291 2): con el mismo instante, siempre, sin
  desempate por id (prueba repetida 30 veces con ids ``uuid4`` y un caso con el id de la
  reevaluación menor que el de la anterior); también una cadena de dos reevaluaciones.
- **Las pendientes de DEC-284 disparan la reevaluación** (DEC-291 3): una pendiente que cambia
  el precio de mercado hoy reevalúa B1 y, si pierde el nivel con aviso, sale "ya no
  recomendado"; si no lo pierde, no.
- **Migración 0005** (CMP-19): solo vuelve a crear la vista, sube y baja; las copias
  congeladas coinciden con ``oip.persistencia.tablas``.

Usa los fixtures sintéticos de ``test_t22_reevaluacion`` (comercios ficticios con dominios de
example.com y example.net; ninguna prueba abre una URL). Instante explícito, sin reloj. Las
pruebas con ``integracion`` corren contra PostgreSQL + TimescaleDB y se saltan sin
``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import importlib.util
import io
import json
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

import test_t22_reevaluacion as t22
from oip.catalogos import Canal, Nivel, ReferenciaPrecio, Resultado
from oip.entradas.cargador import cargar
from oip.persistencia import tablas
from oip.persistencia.ensamblador import (
    evaluar_observacion,
    reevaluar_carga,
    reevaluar_por_observacion,
)
from oip.persistencia.repositorios import RepositorioMemoria

D = Decimal
RAIZ = Path(__file__).resolve().parent.parent
VERSIONES = RAIZ / "migrations" / "versions"
_0005 = "0005_tab12_por_observacion"
_0004 = "0004_price_usd_sin_escala"


# --- Repositorio: memoria y PostgreSQL ------------------------------------------------------


class Base:
    """El repositorio y, en PostgreSQL, la lectura de la vista ``open_opportunity``."""

    def __init__(self, repo, motor_db=None) -> None:
        self.repo = repo
        self._motor = motor_db

    def vista(self) -> set[UUID] | None:
        """Los ids de la vista TAB-12 (sin instante); ``None`` en memoria (no hay vista)."""
        if self._motor is None:
            return None
        from sqlalchemy import text

        with self._motor.connect() as c:
            return set(c.execute(text("SELECT id FROM open_opportunity")).scalars())


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def base(request):
    if request.param == "memoria":
        yield Base(RepositorioMemoria())
        return
    from oip.persistencia.repositorios import RepositorioPostgres, crear_motor

    motor_db = crear_motor(t22._url())
    t22._limpiar(motor_db)
    try:
        with motor_db.begin() as conexion:
            config = Config(str(RAIZ / "alembic.ini"))
            config.attributes["connection"] = conexion
            command.upgrade(config, "head")
        yield Base(RepositorioPostgres(motor_db), motor_db)
    finally:
        t22._limpiar(motor_db)
        motor_db.dispose()


def _abiertas(esc, instante=t22.T1) -> set[UUID]:
    return {
        a.id for a in esc.repo.oportunidades_abiertas(instante=instante, id_producto=t22.PRODUCTO)
    }


def _afirmar_abierta(b: Base, esc, id_: UUID, instante=t22.T1) -> None:
    assert _abiertas(esc, instante) == {id_}
    vista = b.vista()
    if vista is not None:
        assert vista == {id_}


def _vieja_de_la_tienda(esc, *, momento=None, precio: str = "119.00"):
    """Una observación de la misma publicación de la tienda de B1, por omisión **vieja** (de
    ayer)."""
    return esc.obs(
        precio,
        comercio=t22.TIENDA_PRUEBA,
        publicacion=t22.PUB_OFERTA,
        momento=t22._momento(-1) if momento is None else momento,
        producto=t22._SIERRA,
        storeCode=t22.SUCURSAL_PRUEBA,
        price={"current": precio, "currency": "USD"},
        availability={"state": "in_stock", "quantity": 3},
        purchaseMode="tienda",
        taxLocation="tienda_prueba",
    )


# --- DEC-291 (1): una observación vieja evaluada después no cierra la oportunidad -----------


def test_dec_291_una_vieja_evaluada_por_dec_284_no_cierra_b1(base):
    """T22-tester-2: B1 abierta (Muy recomendable); una observación de **ayer** de la misma
    publicación quedó guardada sin evaluación. La reevaluación de la carga siguiente la evalúa
    (DEC-284) al instante de ahora y no da ``NIVEL_ASIGNADO``, pero su oferta es más vieja que
    la de B1: B1 sigue abierta. No hay reevaluación de B1 (es su misma publicación)."""
    esc = t22.Escenario(repo=base.repo)
    anterior = t22._abrir_b1(esc)
    vieja = _vieja_de_la_tienda(esc)
    esc.guardar(vieja)

    registros = reevaluar_carga(esc.repo, [], t22.T1, esc.version, nuevo_id=esc.ids)

    (de_la_vieja,) = [r for r in registros if r.id_observacion_oferta == vieja.id]
    assert de_la_vieja.id_publicacion == t22.PUB_OFERTA
    assert de_la_vieja.evaluado_en == t22.T1 > anterior.evaluado_en
    assert de_la_vieja.resultado is not Resultado.NIVEL_ASIGNADO
    assert all(r.id_evaluacion_anterior is None for r in registros)
    _afirmar_abierta(base, esc, anterior.id)


def test_dec_291_una_vieja_en_un_archivo_posterior_no_cierra_b1():
    """T22-tester-2 (respaldo cargado tarde): la observación de ayer llega en un archivo
    posterior y ``oip cargar`` la evalúa como nueva al instante de la carga. B1 sigue abierta."""
    esc = t22.Escenario()
    anterior = t22._abrir_b1(esc)
    renglon = {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": t22.TIENDA_PRUEBA,
        "productUrl": t22._URL[t22.TIENDA_PRUEBA],
        "storeCode": t22.SUCURSAL_PRUEBA,
        "gtin": t22._GTIN_SIERRA,
        "category": "tools",
        "price": {"current": "119.00", "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock", "quantity": 3},
        "purchaseMode": "tienda",
        "taxLocation": "tienda_prueba",
        "extractedAt": t22._momento(-1).isoformat(),
        "blocked": False,
        **t22._SIERRA,
    }
    contenido = json.dumps(renglon).encode("utf-8") + b"\n"

    reporte = cargar("respaldo.jsonl", contenido, esc.repo, esc.version, t22.T1, nuevo_id=esc.ids)

    assert reporte.cargados == 1
    (evaluacion,) = [esc.repo.leer_evaluacion(i) for i in reporte.evaluaciones]
    assert evaluacion.id_publicacion == t22.PUB_OFERTA
    assert evaluacion.evaluado_en == t22.T1
    assert evaluacion.resultado is not Resultado.NIVEL_ASIGNADO
    assert _abiertas(esc) == {anterior.id}


def test_dec_291_al_mismo_instante_gana_la_oferta_mas_reciente(base):
    """T22-tester-2 (empate de ``evaluated_at``): la observación vieja se evalúa al **mismo**
    instante que B1 con un id mayor. Antes desempataba el id; ahora gana la oferta observada
    más reciente (B1)."""
    esc = t22.Escenario(repo=base.repo)
    anterior = t22._abrir_b1(esc)
    vieja = _vieja_de_la_tienda(esc)
    esc.guardar(vieja)

    registro = evaluar_observacion(esc.repo, vieja.id, t22.T0, esc.version, nuevo_id=esc.ids)

    assert registro.evaluado_en == anterior.evaluado_en and registro.id > anterior.id
    assert registro.resultado is not Resultado.NIVEL_ASIGNADO
    _afirmar_abierta(base, esc, anterior.id, t22.T0)


def test_dec_291_una_oferta_mas_nueva_si_reemplaza_a_la_anterior():
    """Control: una observación **más nueva** de la misma publicación (10 min después de abrir
    B1, a $119) sí es la más reciente: si no da ``NIVEL_ASIGNADO``, cierra la oportunidad."""
    esc = t22.Escenario()
    t22._abrir_b1(esc)
    nueva = _vieja_de_la_tienda(esc, momento=t22._momento(minutos=10))
    esc.guardar(nueva)

    registro = evaluar_observacion(esc.repo, nueva.id, t22.T1, esc.version, nuevo_id=esc.ids)

    assert registro.resultado is not Resultado.NIVEL_ASIGNADO
    assert _abiertas(esc) == set()


# --- DEC-291 (2): la reevaluación gana siempre a su anterior --------------------------------


def test_dec_291_con_el_mismo_instante_la_reevaluacion_gana_aunque_su_id_sea_menor(base):
    """T22-tester-3: B1 se abre al instante T1 y B9 (b) se reevalúa al **mismo** T1 con un id
    menor que el de la anterior. La anterior tiene reevaluación: ya no cuenta, y la
    oportunidad queda cerrada (``SIN_NIVEL``, "ya no recomendado")."""
    esc = t22.Escenario(repo=base.repo)
    anterior = esc.abrir(
        t22._oferta_b1(esc), t22._historial_b1(esc), t22._fichas_b1(esc), instante=t22.T1
    )
    t22._afirmar_b1_abierta(anterior)
    ficha = t22._ficha_b9_b(esc)
    esc.guardar(ficha)
    menor = UUID(int=1)
    assert menor < anterior.id

    (nueva,) = reevaluar_por_observacion(
        esc.repo, ficha.id, t22.T1, esc.version, nuevo_id=lambda: menor
    )

    assert (nueva.id, nueva.id_evaluacion_anterior) == (menor, anterior.id)
    assert nueva.evaluado_en == anterior.evaluado_en == t22.T1
    assert nueva.resultado is Resultado.SIN_NIVEL and nueva.ya_no_recomendado is True
    assert _abiertas(esc) == set()
    vista = base.vista()
    if vista is not None:
        assert vista == set()


@pytest.mark.scenario("B9 (b)")
def test_dec_291_dos_cargas_con_el_mismo_instante_30_veces():
    """T22-tester-3 (13 de 30 corridas dejaban B1 abierta): 30 veces, B1 abierta al instante
    T1 y B9 (b) reevaluada al mismo T1, con ids ``uuid4`` en las dos. Siempre queda la
    reevaluación como la más reciente: B1 cerrada."""
    for _ in range(30):
        esc = t22.Escenario()
        esc.ids = uuid4
        anterior = esc.abrir(
            t22._oferta_b1(esc), t22._historial_b1(esc), t22._fichas_b1(esc), instante=t22.T1
        )
        ficha = t22._ficha_b9_b(esc)
        esc.guardar(ficha)

        (nueva,) = reevaluar_por_observacion(esc.repo, ficha.id, t22.T1, esc.version)

        assert nueva.id_evaluacion_anterior == anterior.id
        assert nueva.ya_no_recomendado is True
        assert _abiertas(esc) == set()


def _cadena_al_mismo_instante(repo) -> None:
    esc = t22.Escenario(repo=repo)
    esc.ids = uuid4
    anterior = esc.abrir(
        t22._oferta_b1(esc), t22._historial_b1(esc), t22._fichas_b1(esc), instante=t22.T1
    )
    target = t22._target_b9(esc)
    esc.guardar(target)

    (primera,) = reevaluar_por_observacion(esc.repo, target.id, t22.T1, esc.version)
    assert primera.id_evaluacion_anterior == anterior.id
    assert primera.resultado is Resultado.NIVEL_ASIGNADO
    assert _abiertas(esc) == {primera.id}

    ficha = t22._ficha_b9_b(esc)
    esc.guardar(ficha)
    (segunda,) = reevaluar_por_observacion(esc.repo, ficha.id, t22.T1, esc.version)
    assert segunda.id_evaluacion_anterior == primera.id
    assert segunda.ya_no_recomendado is True  # la primera seguía con aviso (B9)
    assert _abiertas(esc) == set()


def test_dec_291_una_cadena_de_reevaluaciones_al_mismo_instante(base):
    """Dos observaciones al mismo instante T1 (otra cadena a $99, B9; después la ficha de
    B9 b): la primera reevalúa B1 y la segunda reevalúa **esa** reevaluación, no a B1. Con
    ids ``uuid4``; en memoria, 10 veces."""
    if isinstance(base.repo, RepositorioMemoria):
        for _ in range(10):
            _cadena_al_mismo_instante(RepositorioMemoria())
        return
    _cadena_al_mismo_instante(base.repo)
    assert base.vista() == set()


# --- DEC-291 (3): las pendientes de DEC-284 disparan la reevaluación ------------------------


def _pendiente_walmart(esc, precio: str):
    """La segunda cadena (Walmart) a ``precio``, 10 min después de abrir B1: queda guardada
    sin evaluación (su carga falló a la mitad, DEC-284)."""
    pendiente = esc.obs(
        precio,
        comercio=t22.TIENDA_PRUEBA_2,
        publicacion=t22.PUB_OTRA,
        momento=t22._momento(minutos=10),
        producto=t22._SIERRA,
    )
    esc.guardar(pendiente)
    return pendiente


def test_dec_291_una_pendiente_que_cambia_el_mercado_reevalua_b1_ya_no_recomendado(base):
    """REQ §3.1 punto 10 y §3.2.5 (T22-tester-4): B1 con la marca restringida en Amazon
    (Amazon cerrado, venta local Muy recomendable). Una pendiente de la segunda cadena a $60
    cambia el precio de mercado hoy → la reevaluación de la carga siguiente la evalúa
    (DEC-284) **y** reevalúa B1: local pedido $60 → venta $45.90, neto $5.15 → sin nivel;
    ``SIN_NIVEL`` y "ya no recomendado". B1 queda cerrada."""
    esc = t22.Escenario(t22.CONFIG_RESTRINGIDA, repo=base.repo)
    anterior = t22._abrir_b1(esc)
    assert (anterior.canal_elegido, anterior.nivel_aviso) == (Canal.LOCAL, Nivel.MUY_RECOMENDABLE)
    pendiente = _pendiente_walmart(esc, "60.00")

    registros = reevaluar_carga(esc.repo, [], t22.T1, esc.version, nuevo_id=esc.ids)

    evaluada = [r for r in registros if r.id_observacion_oferta == pendiente.id]
    assert len(evaluada) == 1 and evaluada[0].id_evaluacion_anterior is None
    (nueva,) = [r for r in registros if r.id_evaluacion_anterior is not None]
    assert registros.index(nueva) > registros.index(evaluada[0])
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.id_observacion_oferta == anterior.id_observacion_oferta
    assert nueva.referencias_cambiadas == (ReferenciaPrecio.PRECIO_MERCADO_HOY,)
    assert nueva.referencias.precio_mercado_hoy == D("60")
    local = t22._canal(nueva, Canal.LOCAL)
    assert (local.precio_venta, local.margen_neto, local.nivel) == (D("45.90"), D("5.15"), None)
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert esc.repo.leer_evaluacion(nueva.id) == nueva
    assert t22.recalcular(esc.repo, nueva.id).coincide is True
    assert anterior.id not in _abiertas(esc)


def test_dec_291_una_pendiente_que_no_quita_el_aviso_no_es_ya_no_recomendado():
    """Control ("cuando aplica"): la misma pendiente a $99 reevalúa B1 (cambia el mercado
    hoy), local $75.74, neto $34.99, sigue Muy recomendable: no es "ya no recomendado" y la
    oportunidad sigue abierta con la reevaluación."""
    esc = t22.Escenario(t22.CONFIG_RESTRINGIDA)
    anterior = t22._abrir_b1(esc)
    _pendiente_walmart(esc, "99.00")

    registros = reevaluar_carga(esc.repo, [], t22.T1, esc.version, nuevo_id=esc.ids)

    (nueva,) = [r for r in registros if r.id_evaluacion_anterior is not None]
    assert nueva.id_evaluacion_anterior == anterior.id
    local = t22._canal(nueva, Canal.LOCAL)
    assert (local.precio_venta, local.margen_neto) == (D("75.74"), D("34.99"))
    assert (nueva.resultado, nueva.nivel_aviso) == (
        Resultado.NIVEL_ASIGNADO,
        Nivel.MUY_RECOMENDABLE,
    )
    assert nueva.ya_no_recomendado is False
    assert _abiertas(esc) == {nueva.id}


def test_dec_291_una_pendiente_que_no_cambia_referencias_no_reevalua():
    """Una pendiente que no cambia ninguna referencia (otra cadena agotada, que DEC-261 saca
    del mercado hoy, igual que si no estuviera) se evalúa, pero no reevalúa B1."""
    esc = t22.Escenario()
    anterior = t22._abrir_b1(esc)
    pendiente = esc.obs(
        "20.00",
        comercio="tienda-b",
        publicacion=t22.PUB_TERCERA,
        momento=t22._momento(minutos=10),
        producto=t22._SIERRA,
        availability={"state": "out_of_stock"},
    )
    esc.guardar(pendiente)

    registros = reevaluar_carga(esc.repo, [], t22.T1, esc.version, nuevo_id=esc.ids)

    assert pendiente.id in {r.id_observacion_oferta for r in registros}
    assert all(r.id_evaluacion_anterior is None for r in registros)
    assert anterior.id in _abiertas(esc)


# --- Migración 0005 -------------------------------------------------------------------------


def _modulo(nombre: str):
    spec = importlib.util.spec_from_file_location(nombre, VERSIONES / f"{nombre}.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _sql(accion, rango: str) -> str:
    salida = io.StringIO()
    config = Config(str(RAIZ / "alembic.ini"), output_buffer=salida)
    accion(config, rango, sql=True)
    return salida.getvalue()


def _sentencias(sql: str) -> list[str]:
    salida = []
    for bruto in sql.split(";\n"):
        renglones = [r for r in bruto.strip().splitlines() if not r.startswith("-- ")]
        sentencia = "\n".join(renglones).strip()
        if sentencia and sentencia not in {"BEGIN", "COMMIT"}:
            if not sentencia.startswith("UPDATE alembic_version"):
                salida.append(sentencia)
    return salida


def test_0005_va_despues_de_la_0004_y_la_0006_sigue():
    guion = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))
    assert guion.get_heads() == ["0015_descubiertos_comercios"]
    assert guion.get_revision("0006_rol_lector").down_revision == _0005
    assert guion.get_revision(_0005).down_revision == _0004
    # alembic_version.version_num es varchar(32).
    assert len(_0005) <= 32


def test_las_copias_congeladas_de_tab12_coinciden_con_el_modelo():
    m0001, m0003, m0005 = (
        _modulo("0001_esquema"),
        _modulo("0003_registro_de_rechazo"),
        _modulo(_0005),
    )
    assert m0005.SQL_OPEN_OPPORTUNITY == tablas.SQL_OPEN_OPPORTUNITY
    assert m0005.SQL_OPEN_OPPORTUNITY_ANTERIOR == tablas.SQL_OPEN_OPPORTUNITY_0001
    assert m0001.SQL_OPEN_OPPORTUNITY == tablas.SQL_OPEN_OPPORTUNITY_0001
    assert m0003.SQL_OPEN_OPPORTUNITY == tablas.SQL_OPEN_OPPORTUNITY_0001


def test_tab12_con_dec_291():
    sql = tablas.SQL_OPEN_OPPORTUNITY
    assert "DISTINCT ON (e.listing_id) e.* FROM evaluation AS e" in sql
    assert "NOT EXISTS (SELECT 1 FROM evaluation AS r WHERE r.previous_evaluation_id = e.id)" in sql
    assert (
        "ORDER BY e.listing_id, (SELECT min(p.observed_at) FROM price_observation AS p"
        " WHERE p.observation_id = e.offer_observation_id) DESC NULLS LAST,"
        " e.evaluated_at DESC, e.id DESC"
    ) in sql
    assert sql.endswith("AS latest WHERE latest.result = 'NIVEL_ASIGNADO'")
    assert f"'{Resultado.NIVEL_ASIGNADO.value}'" in sql
    # La vista conserva las columnas de TAB-10.
    vista = tablas.metadata_vistas.tables["open_opportunity"]
    assert [c.name for c in vista.columns] == [c.name for c in tablas.evaluation.columns]


def test_0005_solo_vuelve_a_crear_la_vista():
    sentencias = _sentencias(_sql(command.upgrade, f"{_0004}:{_0005}"))
    assert sentencias == [
        "DROP VIEW open_opportunity",
        f"CREATE VIEW open_opportunity AS {tablas.SQL_OPEN_OPPORTUNITY}",
    ]


def test_0005_se_revierte_a_la_vista_anterior():
    sentencias = _sentencias(_sql(command.downgrade, f"{_0005}:{_0004}"))
    assert sentencias == [
        "DROP VIEW open_opportunity",
        f"CREATE VIEW open_opportunity AS {tablas.SQL_OPEN_OPPORTUNITY_0001}",
    ]


@pytest.mark.integracion
def test_0005_sube_y_baja_contra_postgres():
    """Contra PostgreSQL + TimescaleDB: ``0004`` → ``0005`` → ``0004`` → ``0005``; la vista
    cambia su definición y conserva las columnas."""
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import inspect, text
    from sqlalchemy.engine import create_engine

    motor_db = create_engine(t22._url())
    t22._limpiar(motor_db)

    def alembic(accion, revision):
        with motor_db.begin() as conexion:
            config = Config(str(RAIZ / "alembic.ini"))
            config.attributes["connection"] = conexion
            accion(config, revision)

    def estado():
        with motor_db.connect() as c:
            revision = MigrationContext.configure(c).get_current_revision()
            definicion = c.execute(
                text("SELECT pg_get_viewdef('open_opportunity'::regclass)")
            ).scalar_one()
        columnas = [col["name"] for col in inspect(motor_db).get_columns("open_opportunity")]
        return revision, definicion, columnas

    try:
        esperadas = [c.name for c in tablas.evaluation.columns]
        alembic(command.upgrade, _0004)
        revision, definicion, columnas = estado()
        assert revision == _0004 and "price_observation" not in definicion
        assert columnas == esperadas
        alembic(command.upgrade, _0005)
        revision, definicion, columnas = estado()
        assert revision == _0005
        assert "previous_evaluation_id" in definicion and "price_observation" in definicion
        assert columnas == esperadas
        alembic(command.downgrade, _0004)
        revision, definicion, columnas = estado()
        assert revision == _0004 and "price_observation" not in definicion
        assert columnas == esperadas
        alembic(command.upgrade, _0005)
        assert estado()[0] == _0005
        # Bajar todo pasa por 0005 antes de 0002 (la vista ya no depende de TAB-05).
        alembic(command.downgrade, "base")
        with motor_db.connect() as c:
            assert MigrationContext.configure(c).get_current_revision() is None
    finally:
        t22._limpiar(motor_db)
        motor_db.dispose()
