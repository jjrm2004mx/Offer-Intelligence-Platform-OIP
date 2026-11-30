"""Pruebas independientes de oip-tester para T19 (PR #67): revisión manual con
``nivel_calculado`` y la lista "evitar siempre" (REQ-2026-0001 v2.9 §3.2 paso 2, §3.2.2,
§3.2.3 y §3.2.4; RN-004, RN-009, RN-012, RN-013, RN-015; S-21; DEC-137, DEC-290, DEC-294,
DEC-297, DEC-298).

Escenarios: B5, B8, B11, B19 (también por ``oip cargar``, DEC-290), B27 con la venta local
cerrada (DEC-294), B26 (b) con dos GTIN (DEC-298) y la invariante "``SIN_NIVEL`` exige al
menos un canal disponible" (REQ §3.2.2).

Fixtures propios y sintéticos (no reusan los del developer): productos, GTIN, precios del
historial e instante distintos, armados desde el "Dado" del REQ. Los comercios son los
sintéticos de ``config_tienda_prueba`` (example.com); el código y el dominio de la ficha de
Amazon se leen de PAR-02 y solo se usan como texto. Ninguna prueba abre una URL; el instante
es fijo y con zona; los ids son deterministas.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import itertools
import json
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from config_tienda_prueba import (
    BASE,
    DOMINIO_PRUEBA,
    DOMINIO_PRUEBA_2,
    SUCURSAL_PRUEBA,
    TIENDA_PRUEBA,
    TIENDA_PRUEBA_2,
    con_sucursales_prueba,
)
from oip import cli
from oip.catalogos import (
    CalidadPrecio,
    Canal,
    CausaCanalPorRevisar,
    EstadoCanal,
    Identificacion,
    Motivo,
    Nivel,
    Resultado,
)
from oip.configuracion import cargar_configuracion_texto
from oip.dinero import formatear_porcentaje
from oip.entradas.capturas import leer_captura
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import motor
from oip.evaluacion.contexto import (
    ContextoEvaluacion,
    EvaluacionCanal,
    ObservacionRegistrada,
)
from oip.persistencia import tablas
from oip.persistencia.ensamblador import recalcular
from oip.persistencia.repositorios import RepositorioMemoria

D = Decimal
TIJUANA = ZoneInfo("America/Tijuana")
#: Instante de las evaluaciones (fuera de la temporada de juguetes, sin cambio de horario).
T0 = dt.datetime(2026, 9, 16, 11, 0, tzinfo=TIJUANA)
CONFIG_EN = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)


def _gtin12(base11: str) -> str:
    """UPC-A con su dígito verificador (cálculo propio, RN-013)."""
    impares = sum(int(c) for c in base11[0::2])
    pares = sum(int(c) for c in base11[1::2])
    return base11 + str((10 - (impares * 3 + pares) % 10) % 10)


GTIN_SIERRA = _gtin12("08765432101")
#: Segundo GTIN de la sierra, menor que el primero (DEC-297, DEC-298).
GTIN_SIERRA_MENOR = _gtin12("01111111111")
GTIN_ASIENTO = _gtin12("05555555555")
GTIN_CONSOLA = _gtin12("07777777777")
assert GTIN_SIERRA_MENOR.zfill(14) < GTIN_SIERRA.zfill(14)

SIERRA = {"title": "Sierra QA19 sintetica", "brand": "MarcaQA19", "model": "SQ-19"}
ASIENTO = {"title": "Asiento para auto QA19", "brand": "MarcaAsientoQA", "model": "AQ-70"}
CONSOLA = {"title": "Consola QA19 sintetica", "brand": "MarcaConsolaQA", "model": "CQ-1"}


def _config(*reemplazos: tuple[str, str]):
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    for viejo, nuevo in reemplazos:
        assert texto.count(viejo) == 1, viejo
        texto = texto.replace(viejo, nuevo)
    return cargar_configuracion_texto(texto, origen="t19-tester")


def _con_lista(clave: str, valor: str):
    return _config((f"  {clave}: []\n", f"  {clave}: [{valor}]\n"))


CONFIG = _config()
FICHA = next(c for c, r in CONFIG.contenido.retailers.items() if r.amazon_listing)
DOMINIO_FICHA = CONFIG.contenido.retailers[FICHA].domains[0]


def _en(dias: int = 0, horas: float = 0) -> str:
    return (T0 + dt.timedelta(days=dias) - dt.timedelta(hours=horas)).isoformat()


# --- Renglones del contrato 3.1 (sirven para el motor y para el cargador) -----------------


def _renglon(comercio, url, precio, extraido, producto, gtin, categoria="tools", **cambios):
    datos: dict[str, Any] = {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": comercio,
        "productUrl": url,
        **producto,
        "category": categoria,
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": extraido,
        "blocked": False,
    }
    if gtin is not None:
        datos["gtin"] = gtin
    datos.update(cambios)
    return datos


def _segunda(precio, extraido, producto=SIERRA, gtin=GTIN_SIERRA, **cambios):
    """La segunda cadena en línea (Walmart en el "Dado" de B1)."""
    url = f"https://{DOMINIO_PRUEBA_2}/item/{producto['model']}"
    return _renglon(TIENDA_PRUEBA_2, url, precio, extraido, producto, gtin, **cambios)


def _ficha(buy_box, extraido, producto=SIERRA, gtin=GTIN_SIERRA, categoria="tools", **listing):
    url = f"https://www.{DOMINIO_FICHA}/dp/{producto['model']}"
    return _renglon(
        FICHA, url, buy_box or "999.00", extraido, producto, gtin, categoria,
        amazonListing={"buyBoxPrice": buy_box, **listing},
    )  # fmt: skip


def _oferta_tienda(producto=SIERRA, gtin=GTIN_SIERRA, **cambios):
    """B1: sucursal de la tienda en liquidación, herramientas, 4 kg, $29.00 con tachado
    $129.00, "3 disponibles" hace 2 h, tienda a 7.75%, vendida por el comercio."""
    datos = _renglon(
        TIENDA_PRUEBA, f"https://www.{DOMINIO_PRUEBA}/sku/{producto['model']}", "29.00",
        _en(horas=2), producto, gtin,
        storeCode=SUCURSAL_PRUEBA, weightKg="4",
        price={"current": "29.00", "was": "129.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 3},
        isClearance=True, purchaseMode="tienda", taxLocation="tienda_prueba",
    )  # fmt: skip
    datos.update(cambios)
    return datos


def _oferta_en_linea(**cambios):
    """B8: la misma oferta en línea en el sitio de la tienda (envío al PO Box, disponible
    confirmada), sin sucursal ni liquidación."""
    datos = _oferta_tienda(
        storeCode=None, isClearance=None, purchaseMode="envio",
        availability={"state": "in_stock_confirmed"},
    )  # fmt: skip
    datos = {k: v for k, v in datos.items() if v is not None}
    datos.update(cambios)
    return datos


def _historial_b1(producto=SIERRA, gtin=GTIN_SIERRA, *, rango=6000, fichas=True):
    """El "Dado" de B1 sin la oferta, con valores propios: 8 observaciones anteriores a hoy
    (60 días de historial) cuya mediana es (114 + 124) ÷ 2 = $119; hoy Amazon $119 (hace 2 h)
    y la segunda cadena $124 (hace 8 h); mínimo de 60 días en Amazon $109; ranking 6,000 hoy
    y hace 30 días; 5 vendedores; 200 comprados el mes pasado."""
    renglones = [
        _segunda(p, _en(-d), producto, gtin)
        for d, p in ((60, "111.00"), (44, "113.00"), (29, "114.00"), (11, "124.00"),
                     (7, "124.00"), (5, "125.00"), (2, "124.00"))
    ]  # fmt: skip
    renglones.append(_segunda("124.00", _en(horas=8), producto, gtin))
    if fichas:
        renglones += _fichas_b1(producto, gtin, rango=rango)
    return renglones


def _fichas_b1(producto=SIERRA, gtin=GTIN_SIERRA, *, rango=6000):
    hoy = {"sellersNew": 5, "boughtLastMonth": 200}
    antes = {"sellersNew": 5}
    if rango is not None:
        hoy["rankMain"] = rango
        antes["rankMain"] = rango
    return [
        _ficha("109.00", _en(-20), producto, gtin, sellersNew=5),
        _ficha(None, _en(-30), producto, gtin, **antes),
        _ficha("119.00", _en(horas=2), producto, gtin, **hoy),
    ]


# --- Contexto del motor con los mismos renglones -------------------------------------------

_ids = itertools.count(0x7190_0000)
PRODUCTO = UUID(int=0x7190)


def _registrada(renglon: dict[str, Any], **extra) -> ObservacionRegistrada:
    datos = {k: v for k, v in renglon.items() if k != "recordType"}
    publicacion = UUID(int=hash((datos["retailerCode"], datos["productUrl"])) & (2**64 - 1))
    return ObservacionRegistrada(
        leer_observacion(datos), UUID(int=next(_ids)), publicacion, PRODUCTO, **extra
    )


def _contexto(oferta, renglones, *, configuracion=CONFIG, demanda_local=(), **oferta_extra):
    registradas = [_registrada(r) for r in renglones]
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=next(_ids)),
        instante=T0,
        configuracion=configuracion,
        id_version_configuracion=1,
        oferta=_registrada(oferta, **oferta_extra),
        historial=tuple(r for r in registradas if not r.observacion.es_ficha_amazon),
        fichas_amazon=tuple(r for r in registradas if r.observacion.es_ficha_amazon),
        demanda_local=tuple(demanda_local),
    )


def _demanda_baja(categoria: str):
    return leer_captura(
        "local_demand", {"category": categoria, "level": "low", "date": "2026-09-01"},
        zona=TIJUANA,
    )  # fmt: skip


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    (encontrado,) = [c for c in registro.canales if c.canal is canal]
    return encontrado


def _pct(valor) -> str:
    assert isinstance(valor, Decimal)
    return formatear_porcentaje(valor)


def _amazon_por_unidad_b1(registro) -> None:
    """REQ B1: compra $31.25 (impuesto $2.25); Amazon comisión $17.85 + envío $14 + empaque
    $2 = $33.85; neto $53.90 (172.5%); devoluciones $4.17, castigo $5.00; ajustado $44.73
    (143.1%)."""
    assert registro.costo_compra == D("31.25")
    assert _pct(registro.descuento_real) == "75.6 %"
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.precio_venta == D("119.00")
    assert amazon.costo_venta == D("33.85")
    assert amazon.margen_neto == D("53.90")
    assert amazon.costo_devoluciones == D("4.17")
    assert amazon.castigo == D("5.00")
    assert amazon.margen_ajustado == D("44.73")
    assert _pct(amazon.margen_ajustado_pct) == "143.1 %"
    for monto in (amazon.margen_neto, amazon.margen_ajustado, registro.costo_compra):
        assert type(monto) is Decimal and monto == monto.quantize(D("0.01"))


def _sin_aviso(registro) -> None:
    assert registro.nivel_aviso is None
    assert registro.canal_aviso is None


# --- Control: B1 con estos fixtures -----------------------------------------------------


@pytest.mark.scenario("B1")
def test_control_b1_con_fixtures_propios():
    registro = motor.evaluar(_contexto(_oferta_tienda(), _historial_b1()))
    assert registro.referencias.precio_habitual == D("119")
    assert registro.referencias.minimo_60_dias_amazon == D("109")
    _amazon_por_unidad_b1(registro)
    amazon, local = _canal(registro, Canal.AMAZON), _canal(registro, Canal.LOCAL)
    assert (amazon.nivel, amazon.ganancia_total) == (Nivel.MUY_RECOMENDABLE, D("134.19"))
    assert (local.precio_venta, local.margen_neto, local.ganancia_total) == (
        D("91.04"),
        D("50.29"),
        D("100.58"),
    )
    assert registro.identificacion is Identificacion.CONFIRMED
    assert registro.calidad_precio is CalidadPrecio.BUENA_OFERTA
    assert registro.motivos == ()
    assert (registro.resultado, registro.canal_elegido) == (Resultado.NIVEL_ASIGNADO, Canal.AMAZON)


# =========================================================================================
# B5 — Coincidencia no confirmada → revisión (RN-009, RN-013)
# =========================================================================================


def _afirmar_b5(registro) -> None:
    _amazon_por_unidad_b1(registro)
    assert _canal(registro, Canal.AMAZON).nivel_calculado is Nivel.MUY_RECOMENDABLE
    assert registro.identificacion is Identificacion.UNCONFIRMED
    assert registro.motivos == (Motivo.COINCIDENCIA_NO_CONFIRMADA,)
    assert registro.motivo_principal is Motivo.COINCIDENCIA_NO_CONFIRMADA
    assert registro.resultado is Resultado.REVISION_MANUAL
    _sin_aviso(registro)


@pytest.mark.scenario("B5")
@pytest.mark.parametrize(
    "quitar",
    [
        pytest.param(("gtin", "model"), id="sin-codigo-ni-modelo"),
        pytest.param(("gtin", "model", "brand"), id="solo-nombre"),
    ],
)
def test_b5_motor_solo_nombre_va_a_revision_con_nivel_calculado(quitar):
    oferta = {k: v for k, v in _oferta_tienda().items() if k not in quitar}
    registro = motor.evaluar(_contexto(oferta, _historial_b1()))
    _afirmar_b5(registro)


@pytest.mark.scenario("B5")
def test_b5_gtin_con_digito_verificador_malo_y_sin_modelo_no_confirma():
    """RN-013: un código con dígito verificador inválido no confirma (A9)."""
    malo = GTIN_SIERRA[:-1] + str((int(GTIN_SIERRA[-1]) + 1) % 10)
    oferta = {k: v for k, v in _oferta_tienda(gtin=malo).items() if k != "model"}
    _afirmar_b5(motor.evaluar(_contexto(oferta, _historial_b1())))


@pytest.mark.parametrize(
    "cambios",
    [{"gtin": None}, {"brand": "   ", "gtin": None}, {"model": "", "gtin": None}],
    ids=["marca-y-modelo", "marca-vacia", "modelo-vacio"],
)
def test_b5_marca_y_modelo_confirman_y_vacio_es_ausente(cambios):
    oferta = {k: v for k, v in _oferta_tienda(**cambios).items() if v is not None}
    registro = motor.evaluar(_contexto(oferta, _historial_b1()))
    if "brand" in cambios or "model" in cambios:
        assert registro.motivo_principal is Motivo.COINCIDENCIA_NO_CONFIRMADA
    else:
        assert registro.identificacion is Identificacion.CONFIRMED
        assert registro.resultado is Resultado.NIVEL_ASIGNADO


@pytest.mark.parametrize(
    ("guardada", "esperada"),
    [
        (Identificacion.UNCONFIRMED, Resultado.REVISION_MANUAL),
        (Identificacion.CONFIRMED, Resultado.NIVEL_ASIGNADO),
    ],
)
def test_la_coincidencia_guardada_manda_sobre_la_evidencia_del_snapshot(guardada, esperada):
    """La coincidencia sale de la columna ``identification`` de la observación (TAB-05), no
    de la marca/modelo/GTIN de la oferta del contexto (que son los del producto, DEC-290). Aun
    con una oferta "solo nombre", una guardada ``confirmed`` manda."""
    solo_nombre = {k: v for k, v in _oferta_tienda().items() if k not in ("gtin", "model")}
    oferta = _oferta_tienda() if guardada is Identificacion.UNCONFIRMED else solo_nombre
    registro = motor.evaluar(_contexto(oferta, _historial_b1(), identificacion=guardada))
    assert registro.identificacion is guardada
    assert registro.resultado is esperada


class Carga:
    """Repositorio en memoria con la configuración registrada; cargador real (CMP-08)."""

    def __init__(self, config=CONFIG) -> None:
        self.repo = RepositorioMemoria()
        self.version, _ = self.repo.guardar_version_configuracion(config, cargada_en=CONFIG_EN)
        self._n = itertools.count(0x7191_0000)

    def nuevo_id(self) -> UUID:
        return UUID(int=next(self._n))

    def cargar(self, nombre, *renglones, en=T0):
        contenido = b"".join(json.dumps(r).encode() + b"\n" for r in renglones)
        reporte = cargar(nombre, contenido, self.repo, self.version, en, nuevo_id=self.nuevo_id)
        assert reporte.rechazados == 0, reporte
        return reporte

    def id_obs(self, renglon) -> UUID:
        datos = {k: v for k, v in renglon.items() if k != "recordType"}
        return self.repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))

    def evaluacion_de(self, renglon):
        id_obs = self.id_obs(renglon)
        filas = [
            f
            for f in self.repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
            if f["offer_observation_id"] == id_obs
        ]
        (fila,) = filas
        return self.repo.leer_evaluacion(fila["id"])


@pytest.mark.scenario("B5")
def test_b5_por_archivo_producto_conocido_por_gtin_y_oferta_solo_nombre():
    """B5 por el cargador: el producto ya está guardado (marca + modelo + GTIN); la oferta de
    otra publicación llega sin código ni modelo y la publicación de la oferta es la misma que
    una observación previa de la sucursal. La oferta del contexto se completa con la marca,
    el modelo y el GTIN del producto (DEC-290), pero la coincidencia sale de la columna de
    esa observación: ``unconfirmed``. El snapshot la guarda y recalcular coincide (RNF-3)."""
    c = Carga()
    previa = _oferta_tienda(extractedAt=_en(-150))
    c.cargar("previa.jsonl", previa, en=T0 - dt.timedelta(days=150))
    oferta = {k: v for k, v in _oferta_tienda().items() if k not in ("gtin", "model")}
    c.cargar("b5.jsonl", *_historial_b1(), oferta)
    registro = c.evaluacion_de(oferta)
    o = registro.entrada.oferta
    assert (o.observacion.brand, o.observacion.model) == (SIERRA["brand"], SIERRA["model"])
    assert o.identificacion is Identificacion.UNCONFIRMED
    _afirmar_b5(registro)
    assert json.loads(registro.entrada.a_json())["oferta"]["identificacion"] == "unconfirmed"
    assert recalcular(c.repo, registro.id).coincide is True


def test_por_archivo_oferta_solo_con_gtin_valido_queda_confirmada():
    """Control: la oferta trae solo el GTIN válido (sin marca ni modelo) → ``confirmed``."""
    c = Carga()
    c.cargar("previa.jsonl", _oferta_tienda(extractedAt=_en(-150)), en=T0 - dt.timedelta(days=150))
    oferta = {k: v for k, v in _oferta_tienda().items() if k not in ("brand", "model")}
    c.cargar("b1.jsonl", *_historial_b1(), oferta)
    registro = c.evaluacion_de(oferta)
    assert registro.identificacion is Identificacion.CONFIRMED
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert recalcular(c.repo, registro.id).coincide is True


# =========================================================================================
# B8 — Vendedor externo → revisión (RN-009, RN-012, RN-015)
# =========================================================================================


@pytest.mark.scenario("B8")
def test_b8_vendedor_externo_en_linea():
    registro = motor.evaluar(_contexto(_oferta_en_linea(seller="externo"), _historial_b1()))
    _amazon_por_unidad_b1(registro)
    assert _canal(registro, Canal.LOCAL).margen_neto == D("50.29")
    assert _canal(registro, Canal.AMAZON).nivel_calculado is Nivel.MUY_RECOMENDABLE
    assert registro.motivos == (Motivo.VENDEDOR_EXTERNO, Motivo.RIESGO_DE_PROCEDENCIA)
    assert registro.motivo_principal is Motivo.VENDEDOR_EXTERNO
    assert registro.calidad_precio is CalidadPrecio.DESCUENTO_CUESTIONABLE
    assert registro.resultado is Resultado.REVISION_MANUAL
    _sin_aviso(registro)


@pytest.mark.scenario("B8")
def test_b8_por_archivo_y_recalcular():
    c = Carga()
    oferta = _oferta_en_linea(seller="externo")
    c.cargar("b8.jsonl", *_historial_b1(), oferta)
    registro = c.evaluacion_de(oferta)
    assert registro.motivos == (Motivo.VENDEDOR_EXTERNO, Motivo.RIESGO_DE_PROCEDENCIA)
    assert registro.calidad_precio is CalidadPrecio.DESCUENTO_CUESTIONABLE
    assert registro.resultado is Resultado.REVISION_MANUAL
    assert c.repo.oportunidades_abiertas(instante=T0) == ()
    assert recalcular(c.repo, registro.id).coincide is True


@pytest.mark.parametrize(
    ("vendedor", "motivos", "calidad"),
    [
        ("comercio", (), CalidadPrecio.BUENA_OFERTA),
        ("desconocido", (Motivo.VENDEDOR_EXTERNO, Motivo.RIESGO_DE_PROCEDENCIA),
         CalidadPrecio.DESCUENTO_CUESTIONABLE),
    ],
)  # fmt: skip
def test_b8_variantes_de_vendedor(vendedor, motivos, calidad):
    """RN-015 §11: "no se sabe quién vende" → se trata como vendedor externo (REQ §3.2.3
    ``VENDEDOR EXTERNO``: "o no se sabe quién vende"; §11 "Vendedor externo o desconocido")."""
    registro = motor.evaluar(_contexto(_oferta_en_linea(seller=vendedor), _historial_b1()))
    assert registro.motivos == motivos
    assert registro.calidad_precio is calidad


@pytest.mark.parametrize(
    ("clave", "valor"),
    [
        ("luxury_brands", "'  marcaqa19 '"),
        ("provenance_risk_brands", "MARCAQA19"),
        ("provenance_risk_products", "{brand: MarcaQA19, model: sq-19}"),
    ],
    ids=["lujo-S-21", "marca-con-riesgo", "producto-con-riesgo"],
)
def test_riesgo_de_procedencia_por_lista_solo_con_externo(clave, valor):
    """S-21 y RN-015 §4 en una categoría sin riesgo propio (``home_lighting``): con vendedor
    externo, ``RIESGO DE PROCEDENCIA``; vendido por el comercio, ningún motivo. Las listas se
    comparan sin mayúsculas ni espacios de más."""
    config = _con_lista(clave, valor)
    externo = _oferta_en_linea(seller="externo", category="home_lighting")
    comercio = _oferta_en_linea(category="home_lighting")
    historial = [{**r, "category": "home_lighting"} for r in _historial_b1()]
    r_ext = motor.evaluar(_contexto(externo, historial, configuracion=config))
    r_com = motor.evaluar(_contexto(comercio, historial, configuracion=config))
    assert r_ext.motivos == (Motivo.VENDEDOR_EXTERNO, Motivo.RIESGO_DE_PROCEDENCIA)
    assert r_com.motivos == ()
    sin_lista = motor.evaluar(_contexto(externo, historial))
    assert sin_lista.motivos == (Motivo.VENDEDOR_EXTERNO,)


# =========================================================================================
# B11 — Demanda desconocida sin otro canal → revisión (RN-004, RN-009)
# =========================================================================================


def _afirmar_b11(registro) -> None:
    assert _canal(registro, Canal.LOCAL).estado is EstadoCanal.CERRADO
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.POR_REVISAR
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert amazon.margen_ajustado == D("44.73")
    assert _pct(amazon.margen_ajustado_pct) == "143.1 %"
    assert amazon.nivel_calculado is Nivel.MUY_RECOMENDABLE
    assert amazon.nivel is None
    assert amazon.unidades is None
    assert amazon.dias_para_recuperar is None
    assert amazon.rendimiento_mensual_pct is None
    assert registro.motivos == (Motivo.DEMANDA_DESCONOCIDA,)
    assert registro.motivo_principal is Motivo.DEMANDA_DESCONOCIDA
    assert registro.resultado is Resultado.REVISION_MANUAL
    assert registro.canal_elegido is None
    _sin_aviso(registro)


@pytest.mark.scenario("B11")
def test_b11_sin_ranking_y_demanda_local_baja():
    contexto = _contexto(
        _oferta_tienda(), _historial_b1(rango=None), demanda_local=(_demanda_baja("tools"),)
    )
    _afirmar_b11(motor.evaluar(contexto))


@pytest.mark.scenario("B11")
def test_b11_por_archivo_y_recalcular():
    c = Carga()
    demanda = {"recordType": "local_demand", "category": "tools", "level": "low",
               "date": "2026-09-01"}  # fmt: skip
    c.cargar("demanda.jsonl", demanda, en=T0 - dt.timedelta(days=1))
    oferta = _oferta_tienda()
    c.cargar("b11.jsonl", *_historial_b1(rango=None), oferta)
    registro = c.evaluacion_de(oferta)
    _afirmar_b11(registro)
    assert recalcular(c.repo, registro.id).coincide is True


@pytest.mark.scenario("B10 (a)")
def test_b10a_control_con_nivel_local_no_hay_demanda_desconocida():
    registro = motor.evaluar(_contexto(_oferta_tienda(), _historial_b1(rango=None)))
    assert _canal(registro, Canal.AMAZON).estado is EstadoCanal.POR_REVISAR
    assert registro.motivos == ()
    assert (registro.resultado, registro.canal_elegido) == (Resultado.NIVEL_ASIGNADO, Canal.LOCAL)
    assert _canal(registro, Canal.LOCAL).ganancia_total == D("100.58")


def test_demanda_desconocida_con_local_disponible_sin_nivel():
    """§3.2.3 literal: "Amazon por revisar **y** ningún otro canal con nivel". Con la venta
    local disponible sin nivel (confianza Baja en tienda, RN-009 §4.2), aplica y el resultado
    es ``REVISION_MANUAL``, no ``SIN_NIVEL``."""
    oferta = _oferta_tienda(
        isClearance=None, availability={"state": "limited_stock"}, extractedAt=_en(horas=3)
    )
    oferta = {k: v for k, v in oferta.items() if v is not None}
    registro = motor.evaluar(_contexto(oferta, _historial_b1(rango=None)))
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE and local.nivel is None
    assert Motivo.DEMANDA_DESCONOCIDA in registro.motivos
    assert registro.resultado is Resultado.REVISION_MANUAL


# =========================================================================================
# B27 con la venta local cerrada (DEC-294)
# =========================================================================================


def _consola(precio="199.99", tachado="399.99", **cambios):
    datos = _oferta_tienda(
        CONSOLA, GTIN_CONSOLA, category="video_game_consoles", weightKg="2",
        price={"current": precio, "was": tachado, "currency": "USD"},
    )  # fmt: skip
    datos.update(cambios)
    return datos


def _historial_consola():
    """Venta esperada en Amazon $339.99 (botón de compra hoy) y mínimo de 60 días $339.99;
    habitual $339.99 (la segunda cadena, 6 días)."""
    renglones = [
        _segunda("339.99", _en(-d), CONSOLA, GTIN_CONSOLA, category="video_game_consoles")
        for d in (58, 40, 25, 12, 6, 3)
    ]
    renglones.append(
        _segunda("339.99", _en(horas=6), CONSOLA, GTIN_CONSOLA, category="video_game_consoles")
    )
    renglones.append(
        _ficha("339.99", _en(horas=2), CONSOLA, GTIN_CONSOLA, "video_game_consoles",
               rankMain=4000, sellersNew=4, boughtLastMonth=80)
    )  # fmt: skip
    return renglones


@pytest.mark.scenario("B27")
def test_b27_consola_sin_umbral_y_local_cerrada_va_a_revision():
    """DEC-294: Amazon por revisar (sin umbral de demanda, DEC-225) y venta local cerrada →
    ``REVISION_MANUAL`` con ``DEMANDA DESCONOCIDA``. Cuentas de B27: comisión 339.99 × 8% =
    $27.20; devoluciones 339.99 × 11% × 50% = $18.70. Compra 199.99 + 15.50 = $215.49; neto
    339.99 − 215.49 − (27.20 + 12 + 2) = $83.30; castigo $0 (339.99 no pasa del mínimo);
    ajustado $64.60."""
    contexto = _contexto(
        _consola(), _historial_consola(), demanda_local=(_demanda_baja("video_game_consoles"),)
    )
    registro = motor.evaluar(contexto)
    amazon, local = _canal(registro, Canal.AMAZON), _canal(registro, Canal.LOCAL)
    assert (amazon.estado, local.estado) == (EstadoCanal.POR_REVISAR, EstadoCanal.CERRADO)
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert registro.costo_compra == D("215.49")
    assert amazon.costo_venta == D("41.20")
    assert amazon.costo_devoluciones == D("18.70")
    assert amazon.margen_neto == D("83.30")
    assert amazon.margen_ajustado == D("64.60")
    assert amazon.nivel_calculado is not None and amazon.nivel is None
    assert registro.motivos == (Motivo.DEMANDA_DESCONOCIDA,)
    assert registro.motivo_principal is Motivo.DEMANDA_DESCONOCIDA
    assert registro.resultado is Resultado.REVISION_MANUAL
    _sin_aviso(registro)


# =========================================================================================
# Invariante: SIN_NIVEL exige al menos un canal disponible (REQ §3.2.2)
# =========================================================================================


def _sin_nivel_valido():
    """Un ``SIN_NIVEL`` válido armado desde el registro de B11: la venta local disponible
    (sin nivel) y Amazon por revisar."""
    registro = motor.evaluar(
        _contexto(_oferta_tienda(), _historial_b1(rango=None),
                  demanda_local=(_demanda_baja("tools"),))
    )  # fmt: skip
    canales = (
        _canal(registro, Canal.AMAZON),
        EvaluacionCanal(Canal.LOCAL, EstadoCanal.DISPONIBLE),
    )
    return dataclasses.replace(
        registro, resultado=Resultado.SIN_NIVEL, motivo_principal=None, motivos=(),
        canales=canales,
    )  # fmt: skip


@pytest.mark.parametrize(
    "canales",
    [
        pytest.param((), id="sin-canales"),
        pytest.param(
            (EvaluacionCanal(Canal.AMAZON, EstadoCanal.CERRADO),
             EvaluacionCanal(Canal.LOCAL, EstadoCanal.CERRADO)), id="dos-cerrados",
        ),
        pytest.param(
            (EvaluacionCanal(Canal.AMAZON, EstadoCanal.POR_REVISAR,
                             causas_por_revisar=(CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)),
             EvaluacionCanal(Canal.LOCAL, EstadoCanal.CERRADO)), id="por-revisar-y-cerrado",
        ),
    ],
)  # fmt: skip
def test_invariante_sin_nivel_sin_canal_disponible_se_rechaza(canales):
    base = _sin_nivel_valido()
    assert base.resultado is Resultado.SIN_NIVEL
    with pytest.raises(ValueError, match="SIN_NIVEL") as error:
        dataclasses.replace(base, canales=canales)
    assert SIERRA["brand"] not in str(error.value)
    assert SIERRA["title"] not in str(error.value)


def test_el_motor_no_da_sin_nivel_sin_canal_disponible_en_un_barrido():
    """Barrido propio: ranking (con o sin), demanda local (baja o no), vendedor y precio. Ningún
    registro del motor es ``SIN_NIVEL`` sin canal disponible (la invariante no lo deja
    construir; aquí se ve que el motor no la viola con entradas válidas)."""
    vistos = set()
    for rango in (6000, None, 200000):
        for baja in (False, True):
            for precio in ("29.00", "60.00", "85.00", "100.00"):
                oferta = _oferta_tienda(
                    price={"current": precio, "was": "129.00", "currency": "USD"}
                )
                demanda = (_demanda_baja("tools"),) if baja else ()
                registro = motor.evaluar(
                    _contexto(oferta, _historial_b1(rango=rango), demanda_local=demanda)
                )
                vistos.add(registro.resultado)
                if registro.resultado is Resultado.SIN_NIVEL:
                    assert any(c.estado is EstadoCanal.DISPONIBLE for c in registro.canales)
    assert Resultado.REVISION_MANUAL in vistos


# =========================================================================================
# B19 — Evitar siempre (RN-015)
# =========================================================================================


def _historial_asiento():
    """Habitual $100 (la segunda cadena, 6 días antes de hoy); hoy la segunda cadena $100 y
    Amazon $75 (botón de compra, mínimo de 60 días $75), ranking 20,000."""
    kw = {"category": "home_lighting"}
    renglones = [_segunda("100.00", _en(-d), ASIENTO, GTIN_ASIENTO, **kw)
                 for d in (50, 40, 30, 20, 10, 3)]  # fmt: skip
    renglones.append(_segunda("100.00", _en(horas=6), ASIENTO, GTIN_ASIENTO, **kw))
    renglones.append(
        _ficha("75.00", _en(horas=2), ASIENTO, GTIN_ASIENTO, "home_lighting",
               rankMain=20000, sellersNew=4, boughtLastMonth=100)
    )  # fmt: skip
    return renglones


def _oferta_asiento(precio="30.00", **cambios):
    datos = _oferta_en_linea(
        **ASIENTO, gtin=GTIN_ASIENTO, category="home_lighting", weightKg="0.8",
        price={"current": precio, "currency": "USD"},
        productUrl=f"https://www.{DOMINIO_PRUEBA}/sku/{ASIENTO['model']}",
    )  # fmt: skip
    datos.update(cambios)
    return datos


_EVITAR_POR = {
    "marca-y-modelo": f"{{brand: '{ASIENTO['brand'].lower()}', model: '{ASIENTO['model']}'}}",
    "gtin": f"{{gtin: '{GTIN_ASIENTO}'}}",
}


@pytest.mark.scenario("B19")
@pytest.mark.parametrize("por", list(_EVITAR_POR))
def test_b19_evitar_siempre_descarta(por):
    """Asiento para auto con 70% de descuento real ($30 contra $100) y margen ajustado de
    60%: Amazon 75 − 32.33 − (11.25 + 8 + 1) = $22.42; devoluciones 75 × 8% × 50% = $3.00;
    castigo $0 → ajustado $19.42 (60.1%). Resultado ``DESCARTADA``, motivo ``EVITAR``."""
    config = _con_lista("avoid_always", _EVITAR_POR[por])
    registro = motor.evaluar(
        _contexto(_oferta_asiento(), _historial_asiento(), configuracion=config)
    )
    assert _pct(registro.descuento_real) == "70.0 %"
    amazon = _canal(registro, Canal.AMAZON)
    assert registro.costo_compra == D("32.33")
    assert amazon.margen_ajustado == D("19.42")
    assert _pct(amazon.margen_ajustado_pct) == "60.1 %"
    assert registro.motivos == (Motivo.EVITAR,)
    assert registro.motivo_principal is Motivo.EVITAR
    assert registro.resultado is Resultado.DESCARTADA
    _sin_aviso(registro)
    sin_lista = motor.evaluar(_contexto(_oferta_asiento(), _historial_asiento()))
    assert sin_lista.resultado is Resultado.NIVEL_ASIGNADO


def test_b19_evitar_va_antes_de_mercado_ya_barato():
    config = _con_lista("avoid_always", _EVITAR_POR["gtin"])
    registro = motor.evaluar(
        _contexto(_oferta_asiento("95.00"), _historial_asiento(), configuracion=config)
    )
    assert registro.motivos[:2] == (Motivo.EVITAR, Motivo.MERCADO_YA_BARATO)
    assert registro.motivo_principal is Motivo.EVITAR
    assert registro.resultado is Resultado.DESCARTADA


@pytest.mark.scenario("B19")
def test_b19_por_oip_cargar_oferta_con_solo_gtin_y_marca_modelo_en_la_lista(tmp_path):
    """DEC-290: la lista tiene marca + modelo; la oferta llega solo con el GTIN de un producto
    ya guardado (con marca y modelo). El ensamblador completa la oferta con la marca y el
    modelo del producto, así que ``EVITAR`` aplica. Por la CLI (CTR-07) con ``--instante``."""
    config = _con_lista("avoid_always", _EVITAR_POR["marca-y-modelo"])
    c = Carga(config)
    c.cargar("previa.jsonl", _oferta_asiento(extractedAt=_en(-120)), en=T0 - dt.timedelta(days=120))
    oferta = {k: v for k, v in _oferta_asiento().items() if k not in ("brand", "model")}
    archivo = tmp_path / "b19.jsonl"
    archivo.write_bytes(
        b"".join(json.dumps(r).encode() + b"\n" for r in (*_historial_asiento(), oferta))
    )
    salida, errores = io.StringIO(), io.StringIO()

    def sin_reloj():
        raise AssertionError("con --instante la CLI no lee el reloj")

    codigo = cli.main(
        ["cargar", str(archivo), "--instante", T0.isoformat()],
        repositorio=lambda: c.repo, reloj=sin_reloj, salida=salida, errores=errores,
    )  # fmt: skip
    assert codigo == 0, errores.getvalue()
    registro = c.evaluacion_de(oferta)
    assert registro.identificacion is Identificacion.CONFIRMED
    assert registro.motivos == (Motivo.EVITAR,)
    assert registro.resultado is Resultado.DESCARTADA
    assert c.repo.oportunidades_abiertas(instante=T0) == ()
    assert recalcular(c.repo, registro.id).coincide is True


# =========================================================================================
# Orden de los motivos (§3.2.3) y todos se guardan (§3.2.4)
# =========================================================================================


def test_orden_de_motivos_de_revision_con_sin_historial():
    """Sin precio habitual, solo nombre, vendedor externo, herramientas y sin ranking con la
    venta local cerrada: se guardan todos en el orden de §3.2.3 y el principal es el primero.
    Sin descuento real no hay ``nivel_calculado`` (§3.2.2)."""
    oferta = {k: v for k, v in _oferta_en_linea(seller="externo").items()
              if k not in ("gtin", "model")}  # fmt: skip
    hoy = [_segunda("124.00", _en(horas=8)), *_fichas_b1(rango=None)[2:]]
    registro = motor.evaluar(_contexto(oferta, hoy, demanda_local=(_demanda_baja("tools"),)))
    assert registro.descuento_real is None
    assert _canal(registro, Canal.AMAZON).nivel_calculado is None
    assert registro.motivos == (
        Motivo.SIN_HISTORIAL_SUFICIENTE,
        Motivo.COINCIDENCIA_NO_CONFIRMADA,
        Motivo.VENDEDOR_EXTERNO,
        Motivo.RIESGO_DE_PROCEDENCIA,
        Motivo.DEMANDA_DESCONOCIDA,
    )
    assert registro.motivo_principal is Motivo.SIN_HISTORIAL_SUFICIENTE
    assert registro.resultado is Resultado.REVISION_MANUAL


# =========================================================================================
# DEC-298 — cotización de envío por cualquier GTIN del producto (B26 b)
# =========================================================================================


def _config_cotizacion(gtin: str):
    return _config(
        ("  quotes: []\n",
         f'  quotes:\n    - {{product: {{gtin: "{gtin}"}}, shipping: 22.00, date: 2026-09-01}}\n')
    )  # fmt: skip


def _afirmar_b26b(registro) -> None:
    """REQ B26 (b): costo de venta 17.85 + 22 + 2 = $41.85; neto $45.90; ajustado $36.73
    (117.5%); 3 unidades, total $110.19, rendimiento 95.3%; local $100.58 (160.9%);
    diferencia 8.7% < 10% → desempata el rendimiento → venta local, Muy recomendable."""
    amazon, local = _canal(registro, Canal.AMAZON), _canal(registro, Canal.LOCAL)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.costo_venta == D("41.85")
    assert amazon.margen_neto == D("45.90")
    assert amazon.margen_ajustado == D("36.73")
    assert _pct(amazon.margen_ajustado_pct) == "117.5 %"
    assert (amazon.unidades, amazon.ganancia_total) == (3, D("110.19"))
    assert _pct(amazon.rendimiento_mensual_pct) == "95.3 %"
    assert local.ganancia_total == D("100.58")
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.LOCAL
    assert local.nivel is Nivel.MUY_RECOMENDABLE


@pytest.mark.scenario("B26 (b)")
def test_dec_298_motor_cotizacion_con_el_gtin_que_no_es_el_menor():
    oferta = _oferta_tienda(gtin=GTIN_SIERRA_MENOR, weightKg="8")
    gtins = (GTIN_SIERRA_MENOR.zfill(14), GTIN_SIERRA.zfill(14))
    contexto = _contexto(
        oferta, _historial_b1(), configuracion=_config_cotizacion(GTIN_SIERRA),
        gtins_producto=gtins,
    )  # fmt: skip
    _afirmar_b26b(motor.evaluar(contexto))
    # Sin los GTIN del producto (snapshot viejo, DEC-297): la cotización no se encuentra.
    viejo = dataclasses.replace(
        contexto, oferta=dataclasses.replace(contexto.oferta, gtins_producto=())
    )
    amazon = _canal(motor.evaluar(viejo), Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO


@pytest.mark.scenario("B26 (b)")
def test_dec_298_por_archivo_producto_con_dos_gtin():
    """Por el cargador: el producto queda con dos GTIN (la segunda cadena publica el menor);
    la oferta trae el mayor y la cotización de $22 está con el mayor. El ensamblador pone el
    menor en ``gtin`` y los dos en ``gtins_producto``: Amazon disponible, ajustado $36.73."""
    c = Carga(_config_cotizacion(GTIN_SIERRA))
    oferta = _oferta_tienda(weightKg="8")
    otro = _segunda("124.00", _en(-1), SIERRA, GTIN_SIERRA_MENOR)
    c.cargar("b26.jsonl", *_historial_b1(), otro, oferta)
    registro = c.evaluacion_de(oferta)
    o = registro.entrada.oferta
    assert o.observacion.gtin == GTIN_SIERRA_MENOR.zfill(14)
    assert set(o.gtins_producto) == {GTIN_SIERRA_MENOR.zfill(14), GTIN_SIERRA.zfill(14)}
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.costo_venta == D("41.85")
    assert amazon.margen_ajustado == D("36.73")
    assert recalcular(c.repo, registro.id).coincide is True


# =========================================================================================
# Reproducibilidad (RNF-3), snapshot viejo, tipos estrictos (DEC-238) y Decimal
# =========================================================================================


def _sin_floats(dato) -> None:
    if isinstance(dato, float):
        raise AssertionError("float en el snapshot")
    if isinstance(dato, dict):
        for v in dato.values():
            _sin_floats(v)
    if isinstance(dato, list):
        for v in dato:
            _sin_floats(v)


@pytest.mark.parametrize(
    "armar",
    [
        pytest.param(lambda: _contexto(_oferta_en_linea(seller="externo"), _historial_b1()),
                     id="B8"),
        pytest.param(lambda: _contexto(_oferta_tienda(), _historial_b1(rango=None),
                                       demanda_local=(_demanda_baja("tools"),)), id="B11"),
        pytest.param(lambda: _contexto({k: v for k, v in _oferta_tienda().items()
                                        if k not in ("gtin", "model")}, _historial_b1()),
                     id="B5"),
    ],
)  # fmt: skip
def test_snapshot_viejo_sin_identificacion_ni_gtins_se_lee_y_da_lo_mismo(armar):
    contexto = armar()
    registro = motor.evaluar(contexto)
    datos = json.loads(contexto.a_json())
    _sin_floats(datos)
    del datos["oferta"]["identificacion"]
    del datos["oferta"]["gtins_producto"]
    leido = ContextoEvaluacion.desde_json(json.dumps(datos))
    assert leido == contexto
    assert motor.evaluar(leido) == registro
    assert motor.evaluar(ContextoEvaluacion.desde_json(contexto.a_json())) == registro


@pytest.mark.parametrize("valor", ["bogus", "", 1, True])
def test_snapshot_con_identificacion_invalida_se_rechaza(valor):
    contexto = _contexto(_oferta_tienda(), _historial_b1())
    datos = json.loads(contexto.a_json())
    datos["oferta"]["identificacion"] = valor
    with pytest.raises((ValueError, TypeError)):
        ContextoEvaluacion.desde_json(json.dumps(datos))


def test_snapshot_con_clave_de_mas_en_la_oferta_se_rechaza():
    contexto = _contexto(_oferta_tienda(), _historial_b1())
    datos = json.loads(contexto.a_json())
    datos["oferta"]["coincidencia"] = "confirmed"
    with pytest.raises((ValueError, TypeError)):
        ContextoEvaluacion.desde_json(json.dumps(datos))


@pytest.mark.parametrize("valor", ["confirmed", "unconfirmed", 0])
def test_observacion_registrada_identificacion_estricta(valor):
    with pytest.raises(TypeError):
        _registrada(_oferta_tienda(), identificacion=valor)


def test_repr_y_motivos_sin_datos_de_la_oferta():
    """Los motivos son códigos del catálogo; el repr del registro no trae la entrada."""
    registro = motor.evaluar(_contexto(_oferta_en_linea(seller="externo"), _historial_b1()))
    assert all(isinstance(m, Motivo) for m in registro.motivos)
    texto = repr(registro)
    assert SIERRA["title"] not in texto
    assert DOMINIO_PRUEBA not in texto
