"""T70 (Core; DEC-359; design.md §14): la ficha de Amazon por Keepa.

La configuración ``acquisition.amazon.source``, el planificador (``AMAZON`` por API, sin
repetirlo en cada vuelta), CTR-24 v1.2 (``product`` e ``historyDays``), la carga del historial
que manda el Worker y el borrado al cancelar (``oip keepa borrar``), en memoria y en PostgreSQL.

Datos **sintéticos**. ``fixtures/t70/worker-amazon.json`` es la salida guardada del Worker (la
misma de sus pruebas): ninguna prueba abre la red ni consulta Keepa ni un comercio (DEC-194).
"""

from __future__ import annotations

import datetime as dt
import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

import test_migraciones_integracion as ti
import test_t66_ingesta as t66
from config_tienda_prueba import TIENDA_PRUEBA
from config_v3 import configuracion_v3
from oip import cli
from oip.adquisicion import EstadoTrabajo, TipoTrabajo
from oip.adquisicion.planificador import (
    Catalogo,
    ProductoConfirmado,
    Trabajo,
    dias_de_historial,
    planificar,
    via_api,
)
from oip.configuracion import ErrorConfiguracion, cargar_configuracion
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import RepositorioAdquisicionMemoria
from oip.persistencia.borrado import METODO_KEEPA, borrar_fuente
from oip.persistencia.repositorios import RepositorioMemoria

RAIZ = Path(__file__).resolve().parents[1]
FICHA = t66.FICHA
TIJUANA = t66.TIJUANA
HOY = t66.HOY
HORA = dt.timedelta(hours=1)
DIA = dt.timedelta(days=1)
#: Martes 22 de diciembre, 12:00 en Tijuana: una hora después del dato de la ficha.
T = dt.datetime(2026, 12, 22, 12, 0, tzinfo=TIJUANA)
GTIN = "00045242000012"
OBSERVACIONES = json.loads(
    (Path(__file__).parent / "fixtures" / "t70" / "worker-amazon.json").read_text("utf-8")
)
motor = ti.motor


def _config(**cambios: Any):
    base = {
        "acquisition__phase": 1,
        "acquisition__authorized_host": t66.EQUIPO,
        "acquisition__amazon__source": {"via": "keepa", "history_days": 90},
        f"retailers__{TIENDA_PRUEBA}__active": True,
        f"retailers__{TIENDA_PRUEBA}__terms_reviewed_on": HOY,
        f"retailers__{FICHA}__active": True,
        f"retailers__{FICHA}__terms_reviewed_on": HOY,
        f"retailers__{FICHA}__access_mode": "api",
    }
    return configuracion_v3(**{**base, **cambios})


# --- configuración ----------------------------------------------------------------------


def test_la_configuracion_de_produccion_trae_la_fuente_y_amazon_apagado() -> None:
    cfg = cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido
    fuente = cfg.acquisition.amazon.source
    assert (fuente.via, fuente.history_days) == ("keepa", 90)
    amazon = cfg.retailers["amazon"]
    assert amazon.active is False and amazon.terms_reviewed_on is None  # G5 de Jesús


@pytest.mark.parametrize(
    "cambios",
    [
        {"acquisition__amazon__source": None},  # api sin fuente
        {f"retailers__{FICHA}__access_mode": "browser"},  # fuente y activo, sin api
        {"acquisition__amazon__source": {"via": "otra"}},
        {"acquisition__amazon__source": {"via": "keepa", "history_days": 0}},
        {"acquisition__amazon__source": {"via": "keepa", "history_days": 366}},
    ],
)
def test_configuracion_invalida(cambios: dict[str, Any]) -> None:
    with pytest.raises(ErrorConfiguracion):
        _config(**cambios)


def test_sin_fuente_la_configuracion_anterior_sigue_valiendo() -> None:
    cfg = t66._config().contenido
    assert cfg.acquisition.amazon.source is None
    assert via_api(FICHA, cfg) is False
    assert dias_de_historial(None, T, cfg) is None


# --- planificador -----------------------------------------------------------------------


def _planificar(producto: ProductoConfirmado, trabajos=(), cfg=None, ahora=T):
    cfg = _config().contenido if cfg is None else cfg
    catalogo = Catalogo(publicaciones=(), productos=(producto,))
    nuevos = planificar(catalogo, trabajos, {}, ahora, cfg, consultas_hoy={})
    return [n for n in nuevos if n.tipo is TipoTrabajo.AMAZON]


def _hecho(creado: dt.datetime) -> Trabajo:
    return Trabajo(
        id=str(UUID(int=1)),
        comercio=FICHA,
        tipo=TipoTrabajo.AMAZON,
        objetivo="p1",
        estado=EstadoTrabajo.HECHO,
        creado_en=creado,
    )


@pytest.mark.scenario("A10")
def test_a10_sin_coincidencia_no_se_pide_en_cada_vuelta() -> None:
    sin_ficha = ProductoConfirmado("p1", None)
    assert len(_planificar(sin_ficha)) == 1
    assert _planificar(sin_ficha, [_hecho(T - 6 * HORA + dt.timedelta(minutes=1))]) == []
    assert len(_planificar(sin_ficha, [_hecho(T - 6 * HORA)])) == 1


def test_por_api_no_espera_el_horario_de_la_fase_1() -> None:
    madrugada = T.replace(hour=3)
    assert len(_planificar(ProductoConfirmado("p1", None), ahora=madrugada)) == 1


@pytest.mark.scenario("A10")
def test_a10_el_plazo_cruza_la_medianoche() -> None:
    """Un ``AMAZON`` de anoche, hecho y sin ficha, no se repite al empezar el día."""
    ing = _ingesta()
    producto = _confirmado(ing)
    ing.ahora = T.replace(hour=22)
    ing.servicio.tick(ing.ahora)
    ing.latir()
    trabajo = ing.post("/v1/trabajos/tomar", {"retailer": FICHA}).json()
    assert trabajo["target"] == str(producto)
    ing.entregar(trabajo["crawlJobId"], accessMode="api", errorCode="NO_ENCONTRADA")

    def creados() -> int:
        return sum(t.tipo is TipoTrabajo.AMAZON for t in ing.adq.trabajos_creados_desde(T - DIA))

    antes = creados()
    ing.servicio.tick(T.replace(hour=0) + DIA + HORA)
    assert creados() == antes
    ing.servicio.tick(T.replace(hour=4) + DIA)
    assert creados() == antes + 1


@pytest.mark.parametrize(
    ("ultima", "dias"),
    [
        (None, 90),  # nunca se leyó por Keepa
        (T - 6 * HORA, None),
        (T - DIA, None),  # ayer: no falta ningún día
        (T - 2 * DIA, 2),
        (T - 10 * DIA, 10),
        (T - 200 * DIA, 90),
    ],
)
def test_dias_de_historial(ultima: dt.datetime | None, dias: int | None) -> None:
    assert dias_de_historial(ultima, T, _config().contenido) == dias


def test_dias_de_historial_apagado() -> None:
    cfg = _config(acquisition__amazon__source={"via": "keepa", "history_days": None}).contenido
    assert dias_de_historial(None, T, cfg) is None


# --- tomar, cargar y evaluar ------------------------------------------------------------


def _ingesta(base=None, adq=None) -> t66.Ingesta:
    ing = t66.Ingesta(_config(), base=base, adq=adq)
    ing.ahora = T
    return ing


def _oferta(en: dt.datetime) -> dict[str, Any]:
    """La oferta de la tienda del mismo producto que la ficha del fixture."""
    return t66._obs(
        70,
        brand="Marca Sintética",
        model="MS-100",
        gtin=GTIN,
        title="Taladro sintético MS-100",
        price={"current": "79.00", "was": "199.00", "currency": "USD"},
        extractedAt=en.isoformat(),
        idempotencyKey=f"t70-{en:%d%H}",
    )


def _confirmado(ing: t66.Ingesta) -> UUID:
    """Carga la oferta por un ``TRACK`` y da el producto que quedó confirmado."""
    id_ = ing.tomado()
    r = ing.entregar(id_, observaciones=[_oferta(ing.ahora - 2 * HORA)])
    assert r.json() == {"accepted": 1, "rejected": []}, r.text
    (producto,) = ing.adq.catalogo(ing.ahora).productos
    return UUID(producto.producto)


def _leer_amazon(ing: t66.Ingesta) -> dict[str, Any]:
    """Una vuelta completa: el planificador la crea, el Worker la toma y entrega el fixture."""
    ing.servicio.tick(ing.ahora)
    ing.latir()
    trabajo = ing.post("/v1/trabajos/tomar", {"retailer": FICHA}).json()
    r = ing.entregar(trabajo["crawlJobId"], observaciones=OBSERVACIONES, accessMode="api")
    assert r.json() == {"accepted": len(OBSERVACIONES), "rejected": []}, r.text
    return trabajo


@pytest.mark.scenario("A10")
def test_a10_tomar_lleva_el_producto_y_los_dias() -> None:
    ing = _ingesta()
    producto = _confirmado(ing)
    trabajo = _leer_amazon(ing)
    assert trabajo["kind"] == "AMAZON" and trabajo["accessMode"] == "api"
    assert trabajo["target"] == str(producto)
    assert trabajo["product"] == {
        "gtins": [GTIN],
        "brand": "Marca Sintética",
        "model": "MS-100",
        "category": "tools",
        "listingUrl": None,
    }
    assert trabajo["historyDays"] == 90

    # Con la ficha guardada: su URL, y sin historial porque no falta ningún día.
    ing.ahora = T + 6 * HORA
    ing.servicio.tick(ing.ahora)
    ing.latir()
    otra = ing.post("/v1/trabajos/tomar", {"retailer": FICHA}).json()
    assert otra["product"]["listingUrl"].endswith("/dp/B0SINT0001")
    assert otra["historyDays"] is None


def test_los_demas_trabajos_van_sin_producto() -> None:
    ing = _ingesta()
    ing.crear(TIENDA_PRUEBA)
    ing.latir()
    trabajo = ing.post("/v1/trabajos/tomar", {"retailer": TIENDA_PRUEBA}).json()
    assert trabajo["product"] is None and trabajo["historyDays"] is None


def test_un_producto_desconocido_va_en_nulo() -> None:
    """Un ``AMAZON`` creado con un producto que ya no existe: el Worker responde SIN_URL."""
    ing = _ingesta()
    for objetivo in (str(UUID(int=7)), "no-es-un-id"):
        id_ = ing.crear(FICHA, tipo=TipoTrabajo.AMAZON, objetivo=objetivo)
        ing.latir()
        trabajo = ing.post("/v1/trabajos/tomar", {"retailer": FICHA}).json()
        assert trabajo["crawlJobId"] == id_
        assert trabajo["product"] is None and trabajo["historyDays"] is None


def _referencia(ing: t66.Ingesta) -> list[dict[str, Any]]:
    return sorted(ing.base.filas(tablas_b.evaluation), key=lambda f: f["evaluated_at"])


@pytest.mark.scenario("A10")
def test_a10_el_historial_se_guarda_y_reevalua_la_oferta() -> None:
    ing = _ingesta()
    producto = _confirmado(ing)
    _leer_amazon(ing)
    precios = [f for f in ing.base.filas(tablas_b.price_observation) if f["extraction_method"]]
    assert len(precios) == len(OBSERVACIONES) == 22
    assert {f["product_id"] for f in precios} == {producto}
    metodos = [f["extraction_method"] for f in precios]
    assert metodos.count("keepa:product") == 1 and metodos.count("keepa:history") == 21
    fichas = ing.base.filas(tablas_b.amazon_listing_observation)
    hoy = max(fichas, key=lambda f: f["observed_at"])
    assert (hoy["bought_last_month"], hoy["sellers_new"], hoy["rank_main"]) == (300, 9, 8500)
    assert hoy["buy_box_price"] == Decimal("189.00")
    assert sum(f["buy_box_price"] is None for f in fichas) == 2  # los dos días sin oferta

    # Repetir la entrega con las mismas observaciones no las duplica.
    ing.ahora = T + 6 * HORA
    ing.servicio.tick(ing.ahora)
    ing.latir()
    otra = ing.post("/v1/trabajos/tomar", {"retailer": FICHA}).json()
    ing.entregar(otra["crawlJobId"], observaciones=OBSERVACIONES, accessMode="api")
    assert len(ing.base.filas(tablas_b.amazon_listing_observation)) == 22


@pytest.mark.scenario("A10")
def test_a10_la_oferta_siguiente_usa_el_historial() -> None:
    """La lectura de la tienda después de la ficha ya tiene el precio habitual de Amazon."""
    ing = _ingesta()
    _confirmado(ing)
    antes = _referencia(ing)[-1]
    _leer_amazon(ing)
    ing.ahora = T + HORA
    r = ing.entregar(ing.tomado(), observaciones=[_oferta(T + HORA / 2)])
    assert r.json()["accepted"] == 1, r.text
    despues = _referencia(ing)[-1]
    assert "SIN HISTORIAL SUFICIENTE" in json.dumps(antes, default=str, ensure_ascii=False)
    assert "SIN HISTORIAL SUFICIENTE" not in json.dumps(despues, default=str, ensure_ascii=False)


# --- PostgreSQL: lo mismo, el borrado y el comando --------------------------------------


def _postgres(motor):
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.repositorios import RepositorioPostgres

    ti._alembic(motor, ti.command.upgrade, "head")
    return _ingesta(RepositorioPostgres(motor), RepositorioAdquisicionPostgres(motor))


def _contar(motor, tabla: str, donde: str = "true") -> int:
    with motor.connect() as c:
        return c.execute(ti.text(f"SELECT count(*) FROM {tabla} WHERE {donde}")).scalar_one()  # noqa: S608


DE_KEEPA = "starts_with(extraction_method, 'keepa:')"


@pytest.mark.integracion
@pytest.mark.scenario("A10")
def test_a10_postgres_igual_que_memoria_y_borrado(motor) -> None:
    pg = _postgres(motor)
    memoria = _ingesta(RepositorioMemoria())
    productos = [(_confirmado(i), i) for i in (memoria, pg)]
    tomados = [_leer_amazon(i) for _, i in productos]
    assert tomados[0]["product"] == tomados[1]["product"]
    assert tomados[0]["historyDays"] == tomados[1]["historyDays"] == 90
    datos = [i.adq.datos_ficha(p, FICHA, METODO_KEEPA) for p, i in productos]
    assert (datos[0].url, datos[0].ultima_externa) == (datos[1].url, datos[1].ultima_externa)
    for _, i in productos:  # una oferta que se evalúa con el historial
        i.ahora = T + HORA
        i.entregar(i.tomado(), observaciones=[_oferta(T + HORA / 2)])

    con_copia = "input_snapshot::text LIKE '%keepa:%'"
    evaluaciones = _contar(motor, "evaluation")
    assert _contar(motor, "evaluation", con_copia) >= 1
    ajenas = _contar(motor, "price_observation", "extraction_method IS NULL")
    recibos = _contar(motor, "ingest_receipt"), _contar(motor, "worker_receipt")

    # Sin confirmar solo cuenta.
    previo = borrar_fuente(motor, METODO_KEEPA, confirmar=False)
    assert (previo.hecho, previo.observaciones, previo.publicaciones) == (False, 22, 1)
    assert _contar(motor, "price_observation", DE_KEEPA) == 22

    hecho = borrar_fuente(motor, METODO_KEEPA, confirmar=True)
    assert (hecho.hecho, hecho.observaciones, hecho.recibos) == (True, 22, 22)
    assert hecho.evaluaciones == previo.evaluaciones >= 1
    assert _contar(motor, "price_observation", DE_KEEPA) == 0
    assert _contar(motor, "amazon_listing_observation") == 0
    assert _contar(motor, "listing", f"retailer_code = '{FICHA}'") == 0
    assert _contar(motor, "evaluation", con_copia) == 0
    # Lo demás sigue: las evaluaciones, la tienda y sus recibos.
    assert _contar(motor, "evaluation") == evaluaciones
    assert _contar(motor, "price_observation") == ajenas
    assert _contar(motor, "ingest_receipt") == recibos[0] - 22
    assert _contar(motor, "worker_receipt") == recibos[1] - 22
    nada = borrar_fuente(motor, METODO_KEEPA, confirmar=True)
    assert (nada.observaciones, nada.recibos, nada.publicaciones, nada.evaluaciones) == (0,) * 4

    # Si se vuelve a contratar, el historial entra otra vez.
    pg.ahora = T + 7 * HORA
    assert _leer_amazon(pg)["historyDays"] == 90
    assert _contar(motor, "price_observation", DE_KEEPA) == 22


@pytest.mark.integracion
def test_cli_borrar(motor) -> None:
    pg = _postgres(motor)
    _confirmado(pg)
    _leer_amazon(pg)

    def correr(*extra: str) -> tuple[int, dict[str, Any], str]:
        salida, errores = io.StringIO(), io.StringIO()
        fabrica = lambda entorno, secretos: ti.create_engine(motor.url)  # noqa: E731
        codigo = cli.main(
            ["keepa", "borrar", *extra], salida=salida, errores=errores, motor=fabrica
        )
        return codigo, json.loads(salida.getvalue()), errores.getvalue()

    codigo, reporte, aviso = correr()
    assert (codigo, reporte["done"], reporte["observations"]) == (0, False, 22)
    assert "no se borró nada" in aviso
    codigo, reporte, aviso = correr("--confirmar")
    assert (codigo, reporte["done"], reporte["observations"], aviso) == (0, True, 22, "")
    assert correr()[1]["observations"] == 0


@pytest.mark.parametrize("metodo", ["", ":", "keepa", None])
def test_borrar_fuente_exige_el_prefijo(metodo: Any) -> None:
    with pytest.raises(ValueError, match="prefijo"):
        borrar_fuente(None, metodo, confirmar=True)  # type: ignore[arg-type]


def test_datos_ficha_de_un_producto_sin_nada() -> None:
    adq = RepositorioAdquisicionMemoria(RepositorioMemoria())
    assert adq.datos_ficha(UUID(int=1), FICHA, METODO_KEEPA) is None
