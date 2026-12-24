"""Pruebas independientes de oip-tester para T22 (reevaluación de oportunidades abiertas;
CMP-18, CMP-21, TAB-12; REQ §3.1 punto 10, §3.2.5, §7, §11; B2 b, B9 b; DEC-261, DEC-265,
DEC-284; RNF-3).

Escritas desde REQ-2026-0001 v2.9 (B1, B2, B2 b, B9 b, §3.2.5), design.md §10 punto 5 y las
DEC citadas. A diferencia de las pruebas del developer, aquí **todo entra por el camino real**:
las observaciones, la ficha de Amazon y las capturas se cargan por archivo JSON Lines con
``cargar`` (CMP-08) o con ``oip cargar`` (CLI) sobre ``RepositorioMemoria``; la oportunidad
abierta es la evaluación que deja la carga, y la reevaluación es la que dispara la carga
siguiente. Los valores esperados se copian del REQ.

Fixtures sintéticos armados aquí (comercios ``tienda-prueba``, ``tienda-prueba-2`` y
``tienda-prueba-3`` de example.com; el dominio de la ficha de Amazon se lee de PAR-02). Ninguna
prueba abre una URL; el instante es explícito (zona de PAR-01); los ids son deterministas.
Las pruebas con ``integracion`` corren también contra PostgreSQL y se saltan sin
``OIP_TEST_DATABASE_URL`` (DEC-233); esa base debe ser desechable.

Lectura (1) del developer (falla heredada de T21): la primera evaluación de una carga lee la
oferta de las columnas, que no guardan ``brand``, ``model``, ``gtin`` ni ``content``, así que
las listas de PAR-05 por marca o producto no se aplican en ``oip cargar``. Se fija aquí con
pruebas ``xfail(strict=True)``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import json
import os
from decimal import Decimal
from pathlib import Path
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
from oip.catalogos import Canal, CausaCanalCerrado, EstadoCanal, Nivel, ReferenciaPrecio, Resultado
from oip.configuracion import cargar_configuracion_texto
from oip.dinero import formatear_porcentaje
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import motor
from oip.persistencia.ensamblador import recalcular
from oip.persistencia.repositorios import RepositorioMemoria

D = Decimal
RAIZ = Path(__file__).resolve().parent.parent
TIJUANA = ZoneInfo("America/Tijuana")

#: Instante de la carga que abre la oportunidad (fuera de la temporada de juguetes).
T0 = dt.datetime(2026, 10, 7, 12, 0, tzinfo=TIJUANA)
#: Instante de la carga que dispara la reevaluación (la oferta de B1 sigue con confianza Alta:
#: 2 h 40 min ≤ 3 h en liquidación).
T1 = T0 + dt.timedelta(minutes=40)
CONFIG_EN = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)

TIENDA_PRUEBA_3 = "tienda-prueba-3"
DOMINIO_PRUEBA_3 = "tres.example.com"
_TERCERA = (
    f"  {TIENDA_PRUEBA_3}: {{chain: {TIENDA_PRUEBA_3}, domains: [{DOMINIO_PRUEBA_3}], "
    "amazon_listing: false}\n"
)

#: Productos sintéticos (marca + modelo y GTIN con dígito verificador válido).
SIERRA = {"title": "Sierra circular sintetica T22T", "brand": "MarcaSierraT22", "model": "SC-T22"}
GTIN_SIERRA = "012345678905"
TALADRO = {"title": "Taladro sintetico T22T", "brand": "MarcaTaladroT22", "model": "TD-T22"}
GTIN_TALADRO = "042100005264"


def _config(*reemplazos: tuple[str, str]):
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    texto = texto.replace("\nretailers:\n", "\nretailers:\n" + _TERCERA, 1)
    for viejo, nuevo in reemplazos:
        assert texto.count(viejo) == 1, viejo
        texto = texto.replace(viejo, nuevo)
    return cargar_configuracion_texto(texto, origen="t22-tester")


CONFIG = _config()
PARAMS = CONFIG.contenido
#: Comercio de la ficha de Amazon y su dominio, leídos de PAR-02 (no se escriben aquí).
FICHA = next(c for c, r in PARAMS.retailers.items() if r.amazon_listing)
DOMINIO_FICHA = PARAMS.retailers[FICHA].domains[0]


class Ids:
    """``nuevo_id`` determinista y creciente; guarda los ids que dio."""

    def __init__(self, base: int = 0x7220_0000) -> None:
        self.n = base
        self.dados: list[UUID] = []

    def __call__(self) -> UUID:
        self.n += 1
        nuevo = UUID(int=self.n)
        self.dados.append(nuevo)
        return nuevo


def _en(dias: int = 0, horas: float = 0, base: dt.datetime = T0) -> str:
    """ISO de ``base + dias - horas`` (horas antes)."""
    return (base + dt.timedelta(days=dias) - dt.timedelta(hours=horas)).isoformat()


def jsonl(*renglones: dict[str, Any]) -> bytes:
    return b"".join(json.dumps(r, ensure_ascii=False).encode("utf-8") + b"\n" for r in renglones)


def _obs(comercio: str, url: str, precio: str, extraido: str, producto, gtin, **cambios):
    datos: dict[str, Any] = {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": comercio,
        "productUrl": url,
        **producto,
        "gtin": gtin,
        "category": "tools",
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": extraido,
        "blocked": False,
    }
    datos.update(cambios)
    return datos


def _segunda(precio: str, extraido: str, producto=SIERRA, gtin=GTIN_SIERRA, **cambios):
    """Observación en línea de la segunda cadena (Walmart en B1 y B2)."""
    url = f"https://{DOMINIO_PRUEBA_2}/ip/{producto['model']}"
    return _obs(TIENDA_PRUEBA_2, url, precio, extraido, producto, gtin, **cambios)


def _tercera(precio: str, extraido: str, producto=SIERRA, gtin=GTIN_SIERRA, **cambios):
    """Observación en línea de una tercera cadena (Target en B9)."""
    url = f"https://{DOMINIO_PRUEBA_3}/p/{producto['model']}"
    return _obs(TIENDA_PRUEBA_3, url, precio, extraido, producto, gtin, **cambios)


def _ficha(buy_box: str | None, extraido: str, producto=SIERRA, gtin=GTIN_SIERRA, **listing):
    url = f"https://www.{DOMINIO_FICHA}/dp/{producto['model']}"
    return _obs(
        FICHA,
        url,
        buy_box or "999.00",
        extraido,
        producto,
        gtin,
        amazonListing={"buyBoxPrice": buy_box, **listing},
    )


# --- B1 por archivo ---------------------------------------------------------------------


def _oferta_b1(**cambios):
    """B1: sucursal de la tienda (Home Depot Chula Vista), liquidación, herramientas, 4 kg,
    código confirmado, vendida por el comercio, $29.00 con tachado $129.00, "3 disponibles"
    hace 2 h, tienda a 7.75%."""
    datos = _obs(
        TIENDA_PRUEBA,
        f"https://www.{DOMINIO_PRUEBA}/p/{SIERRA['model']}",
        "29.00",
        _en(horas=2),
        SIERRA,
        GTIN_SIERRA,
        storeCode=SUCURSAL_PRUEBA,
        weightKg="4",
        price={"current": "29.00", "was": "129.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 3},
        isClearance=True,
        purchaseMode="tienda",
        taxLocation="tienda_prueba",
    )
    datos.update(cambios)
    return datos


def _historial_b1() -> list[dict[str, Any]]:
    """El "Dado" de B1 sin la oferta: precio habitual $119 (la tienda sin historial propio;
    8 observaciones de otras publicaciones en 60 días: mediana de 109, 110, 112, 114, 124, 124,
    124 y 124 = (114 + 124) ÷ 2 = $119); hoy Amazon $119 (hace 2 h) y Walmart $124 (hace 8 h);
    mínimo de 60 días en Amazon $109; ranking 6,000 hoy y hace 30 días; 5 vendedores; 200
    comprados el mes pasado. El habitual se arma con valores distintos para que una sola
    observación de ayer lo mueva (prueba del mismo día)."""
    renglones = [
        _segunda(precio, _en(-d))
        for d, precio in ((59, "110.00"), (45, "112.00"), (30, "114.00"), (10, "124.00"))
    ]
    renglones += [_segunda("124.00", _en(-d)) for d in (6, 4, 3)]
    renglones.append(_segunda("124.00", _en(horas=8)))
    renglones.append(_ficha("109.00", _en(-20), sellersNew=5))
    renglones.append(_ficha(None, _en(-30), rankMain=6000, sellersNew=5))
    renglones.append(
        _ficha("119.00", _en(horas=2), rankMain=6000, sellersNew=5, boughtLastMonth=200)
    )
    return renglones


def _ficha_b9_b():
    """B9 (b): la ficha de Amazon con el botón de compra en $60 (después de abrir B1)."""
    return _ficha("60.00", _en(horas=-0.5), rankMain=6000, sellersNew=5, boughtLastMonth=200)


class Carga:
    """Repositorio en memoria con la configuración registrada; cada ``cargar`` pasa por el
    cargador real (CMP-08) con ids deterministas."""

    def __init__(self, config=CONFIG, repo=None) -> None:
        self.repo = RepositorioMemoria() if repo is None else repo
        self.version, _ = self.repo.guardar_version_configuracion(config, cargada_en=CONFIG_EN)
        self.ids = Ids()

    def cargar(self, nombre: str, *renglones: dict[str, Any], en: dt.datetime):
        return cargar(nombre, jsonl(*renglones), self.repo, self.version, en, nuevo_id=self.ids)

    def id_obs(self, renglon: dict[str, Any]) -> UUID:
        datos = {k: v for k, v in renglon.items() if k != "recordType"}
        encontrado = self.repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))
        assert encontrado is not None, "la observación no quedó guardada"
        return encontrado

    def evaluacion_de(self, reporte, renglon):
        id_obs = self.id_obs(renglon)
        (registro,) = [
            r
            for r in map(self.repo.leer_evaluacion, reporte.evaluaciones)
            if r.id_observacion_oferta == id_obs
        ]
        return registro

    def reevaluaciones(self, reporte):
        """Las reevaluaciones de §3.2.5 del reporte (las que tienen evaluación anterior)."""
        registros = [self.repo.leer_evaluacion(i) for i in reporte.reevaluaciones]
        return [r for r in registros if r.id_evaluacion_anterior is not None]


def _canal(registro, canal: Canal):
    (encontrado,) = [c for c in registro.canales if c.canal is canal]
    return encontrado


def _pct(valor: Decimal | None) -> str:
    assert isinstance(valor, Decimal)
    return formatear_porcentaje(valor)


def _abrir_b1(c: Carga, oferta=None):
    oferta = _oferta_b1() if oferta is None else oferta
    reporte = c.cargar("b1.jsonl", *_historial_b1(), oferta, en=T0)
    assert reporte.rechazados == 0
    return c.evaluacion_de(reporte, oferta), reporte


def _afirmar_b1(registro) -> None:
    """REQ B1: compra $31.25; Amazon ajustado $44.73 (143.1%), 3 unidades, Muy recomendable,
    total $134.19; local $91.04, neto $50.29, total $100.58; Amazon por 25.0%."""
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.referencias.precio_habitual == D("119")
    assert registro.referencias.precio_mercado_hoy == D("119")
    assert registro.referencias.minimo_60_dias_amazon == D("109")
    assert _pct(registro.descuento_real) == "75.6 %"
    assert registro.costo_compra == D("31.25")
    amazon, local = _canal(registro, Canal.AMAZON), _canal(registro, Canal.LOCAL)
    assert (amazon.margen_neto, amazon.margen_ajustado) == (D("53.90"), D("44.73"))
    assert _pct(amazon.margen_ajustado_pct) == "143.1 %"
    assert (amazon.unidades, amazon.nivel, amazon.ganancia_total) == (
        3,
        Nivel.MUY_RECOMENDABLE,
        D("134.19"),
    )
    assert (local.precio_venta, local.margen_neto, local.ganancia_total) == (
        D("91.04"),
        D("50.29"),
        D("100.58"),
    )
    assert registro.canal_elegido is Canal.AMAZON
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE


# =========================================================================================
# B9 (b) — REQ v2.9: B1 abierta y avisada pierde el nivel → "ya no recomendado"
# =========================================================================================


@pytest.mark.scenario("B9 (b)")
def test_b9_b_por_archivo_pierde_el_nivel_y_sale_ya_no_recomendado():
    """REQ B9 (b): con B1 abierta y avisada (Muy recomendable, Amazon), llega por archivo la
    ficha de Amazon con el botón en $60 y el mínimo de 60 días baja a $60. Cambian el mercado
    hoy, el mínimo y el precio de venta esperado en Amazon (no el habitual, que sigue en $119)
    → B1 se reevalúa: mercado hoy $60; sin competencia más barata (60 ≥ 51); real 75.6%.
    Amazon: comisión $9.00, costo de venta $25.00, neto $3.75 (12.0%), devoluciones $2.10,
    castigo $0, ajustado $1.65 (5.3%) → sin nivel. Local: $45.90, neto $5.15 (16.5%), castigo
    $0, ajustado $5.15 → sin nivel. ``SIN_NIVEL`` y "ya no recomendado"."""
    c = Carga()
    anterior, _ = _abrir_b1(c)
    _afirmar_b1(anterior)
    assert [a.id for a in c.repo.oportunidades_abiertas(instante=T0)] == [anterior.id]

    ficha = _ficha_b9_b()
    reporte = c.cargar("b9b.jsonl", ficha, en=T1)

    assert reporte.cargados == 1
    assert reporte.evaluaciones == ()  # la ficha no se evalúa como oferta (§3.1 punto 10)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.id_observacion_oferta == anterior.id_observacion_oferta
    assert nueva.id_publicacion == anterior.id_publicacion
    assert nueva.evaluado_en == T1
    assert nueva.id_carga == reporte.id_carga
    assert set(nueva.referencias_cambiadas) == {
        ReferenciaPrecio.PRECIO_MERCADO_HOY,
        ReferenciaPrecio.MINIMO_60_DIAS_AMAZON,
        ReferenciaPrecio.PRECIO_VENTA_AMAZON,
    }
    refs = nueva.referencias
    assert (refs.precio_mercado_hoy, refs.minimo_60_dias_amazon) == (D("60"), D("60"))
    assert refs.precio_venta_amazon == D("60")
    assert refs.precio_habitual == D("119")
    assert _pct(nueva.descuento_real) == "75.6 %"
    assert nueva.costo_compra == D("31.25")

    amazon = _canal(nueva, Canal.AMAZON)
    assert amazon.costo_venta == D("25.00")
    assert (amazon.margen_neto, _pct(amazon.margen_neto_pct)) == (D("3.75"), "12.0 %")
    assert (amazon.costo_devoluciones, amazon.castigo) == (D("2.10"), D("0.00"))
    assert (amazon.margen_ajustado, _pct(amazon.margen_ajustado_pct)) == (D("1.65"), "5.3 %")
    assert amazon.nivel is None
    local = _canal(nueva, Canal.LOCAL)
    assert local.precio_venta == D("45.90")
    assert (local.margen_neto, _pct(local.margen_neto_pct)) == (D("5.15"), "16.5 %")
    assert (local.castigo, local.margen_ajustado) == (D("0.00"), D("5.15"))
    assert local.nivel is None

    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.nivel_aviso is None
    assert nueva.ya_no_recomendado is True
    # La anterior se conserva; TAB-12 ya no la muestra abierta; RNF-3.
    assert c.repo.leer_evaluacion(anterior.id) == anterior
    assert c.repo.oportunidades_abiertas(instante=T1) == ()
    assert c.repo.oportunidades_abiertas(instante=T0) == (anterior,)
    assert recalcular(c.repo, nueva.id).coincide is True
    assert recalcular(c.repo, anterior.id).coincide is True


@pytest.mark.scenario("B9 (b)")
def test_b9_b_por_la_cli_oip_cargar(tmp_path):
    """B9 (b) por ``oip cargar`` (CLI, CTR-07) con ``--instante``: el mismo resultado que por
    ``cargar``. La CLI no recibe un ``nuevo_id``: se afirma por estructura, no por ids."""
    c = Carga()
    b1 = tmp_path / "b1.jsonl"
    b1.write_bytes(jsonl(*_historial_b1(), _oferta_b1()))
    b9b = tmp_path / "b9b.jsonl"
    b9b.write_bytes(jsonl(_ficha_b9_b()))

    def _cli(*argv: str) -> int:
        def sin_reloj():
            raise AssertionError("con --instante la CLI no lee el reloj")

        return cli.main(
            list(argv),
            repositorio=lambda: c.repo,
            reloj=sin_reloj,
            salida=io.StringIO(),
            errores=io.StringIO(),
        )

    assert _cli("cargar", str(b1), "--instante", T0.isoformat()) == 0
    (anterior,) = c.repo.oportunidades_abiertas(instante=T0)
    _afirmar_b1(anterior)

    assert _cli("cargar", str(b9b), "--instante", T1.isoformat()) == 0
    assert c.repo.oportunidades_abiertas(instante=T1) == ()
    assert c.repo.oportunidades_abiertas(instante=T0) == (anterior,)
    id_oferta = c.id_obs(_oferta_b1())
    # La reevaluación: la segunda evaluación de la misma oferta, con evaluación anterior.
    from oip.persistencia import tablas

    filas = [
        f
        for f in c.repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["offer_observation_id"] == id_oferta
    ]
    assert len(filas) == 2
    (fila,) = [f for f in filas if f["previous_evaluation_id"] is not None]
    nueva = c.repo.leer_evaluacion(fila["id"])
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert _canal(nueva, Canal.AMAZON).margen_ajustado == D("1.65")
    assert _canal(nueva, Canal.LOCAL).margen_ajustado == D("5.15")


# =========================================================================================
# B2 (b) — REQ v2.9: Vigilar que pierde el nivel no es "ya no recomendado"
# =========================================================================================


def _b2() -> list[dict[str, Any]]:
    """El "Dado" de B2: sucursal de la tienda (no liquidación), herramientas, 2 kg, código
    confirmado, $79.00 con tachado $199.00, "4 disponibles" hace 2 h; precio típico de la
    tienda en 60 días $149 (con historial suficiente); precio habitual $149 (8 observaciones
    en 6 días); hoy Amazon $149 y Walmart $152 (hace 6 h); mínimo de 60 días en Amazon $139;
    ranking 8,500 (hace 30 días 8,000), 9 vendedores, 300 comprados; estimado local de Jesús
    $129; comparables locales $135, $139 y $150. La oferta va al final."""
    url_tienda = f"https://www.{DOMINIO_PRUEBA}/p/{TALADRO['model']}"

    def tienda(precio: str, extraido: str, **cambios):
        return _obs(
            TIENDA_PRUEBA,
            url_tienda,
            precio,
            extraido,
            TALADRO,
            GTIN_TALADRO,
            storeCode=SUCURSAL_PRUEBA,
            purchaseMode="tienda",
            taxLocation="tienda_prueba",
            weightKg="2",
            **cambios,
        )

    historia = [tienda("149.00", _en(-d)) for d in (1, 2, 3, 4, 5, 6)]
    historia.append(tienda("149.00", _en(-6, horas=3)))
    historia.append(tienda("149.00", _en(-50)))
    otra = _segunda("152.00", _en(horas=6), TALADRO, GTIN_TALADRO)
    fichas = [
        _ficha("139.00", _en(-20), TALADRO, GTIN_TALADRO, sellersNew=9),
        _ficha(None, _en(-30), TALADRO, GTIN_TALADRO, rankMain=8000, sellersNew=9),
        _ficha(
            "149.00",
            _en(horas=2),
            TALADRO,
            GTIN_TALADRO,
            rankMain=8500,
            sellersNew=9,
            boughtLastMonth=300,
        ),
    ]
    comparables = [
        {
            "recordType": "local_comparable",
            "brand": TALADRO["brand"],
            "model": TALADRO["model"],
            "condition": "new",
            "askingPrice": precio,
            "currency": "USD",
            "city": "san_diego",
            "date": "2026-10-05",
            "sold": False,
        }
        for precio in ("135.00", "139.00", "150.00")
    ]
    estimado = {
        "recordType": "local_estimate",
        "brand": TALADRO["brand"],
        "model": TALADRO["model"],
        "price": "129.00",
        "date": "2026-10-05",
    }
    oferta = tienda(
        "79.00",
        _en(horas=2),
        price={"current": "79.00", "was": "199.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 4},
        isClearance=False,
    )
    return [*historia, otra, *fichas, *comparables, estimado, oferta]


@pytest.mark.scenario("B2 (b)")
def test_b2_b_por_archivo_vigilar_pierde_el_nivel_sin_ya_no_recomendado():
    """REQ B2 y B2 (b). Primero B2: real 47.0%; compra $85.12; Amazon neto $27.53, ajustado
    $17.31 sin nivel; local $116.10, neto $21.48 (25.2%), castigo $0 → Vigilar, venta local.
    Después la ficha de Amazon con botón $105 y mínimo $105: real sigue en 47.0%; Amazon
    comisión $15.75 → costo de venta $29.75, neto −$9.87 (−11.6%) sin nivel; local $116.10,
    neto $21.48 (25.2%), castigo 50% × (116.10 − 105) = $5.55, ajustado $15.93 (18.7%) sin
    nivel; sin MARGEN NEGATIVO → ``SIN_NIVEL``; no es "ya no recomendado" (Vigilar no tuvo
    aviso)."""
    c = Carga()
    renglones = _b2()
    reporte = c.cargar("b2.jsonl", *renglones, en=T0)
    assert reporte.rechazados == 0
    anterior = c.evaluacion_de(reporte, renglones[-1])
    assert _pct(anterior.descuento_real) == "47.0 %"
    assert anterior.costo_compra == D("85.12")
    amazon, local = _canal(anterior, Canal.AMAZON), _canal(anterior, Canal.LOCAL)
    assert (amazon.margen_neto, amazon.margen_ajustado, amazon.nivel) == (
        D("27.53"),
        D("17.31"),
        None,
    )
    assert (local.precio_venta, local.margen_neto, local.castigo) == (
        D("116.10"),
        D("21.48"),
        D("0.00"),
    )
    assert local.nivel is Nivel.VIGILAR
    assert anterior.resultado is Resultado.NIVEL_ASIGNADO
    assert (anterior.canal_elegido, anterior.nivel_aviso) == (Canal.LOCAL, Nivel.VIGILAR)

    ficha = _ficha(
        "105.00",
        _en(horas=-0.5),
        TALADRO,
        GTIN_TALADRO,
        rankMain=8500,
        sellersNew=9,
        boughtLastMonth=300,
    )
    otra = c.cargar("b2b.jsonl", ficha, en=T1)

    (nueva,) = c.reevaluaciones(otra)
    assert nueva.id_evaluacion_anterior == anterior.id
    assert set(nueva.referencias_cambiadas) == {
        ReferenciaPrecio.PRECIO_MERCADO_HOY,
        ReferenciaPrecio.MINIMO_60_DIAS_AMAZON,
        ReferenciaPrecio.PRECIO_VENTA_AMAZON,
    }
    assert _pct(nueva.descuento_real) == "47.0 %"
    amazon, local = _canal(nueva, Canal.AMAZON), _canal(nueva, Canal.LOCAL)
    assert amazon.costo_venta == D("29.75")
    assert (amazon.margen_neto, _pct(amazon.margen_neto_pct)) == (D("-9.87"), "-11.6 %")
    assert amazon.nivel is None
    assert local.precio_venta == D("116.10")
    assert (local.margen_neto, _pct(local.margen_neto_pct)) == (D("21.48"), "25.2 %")
    assert local.castigo == D("5.55")
    assert (local.margen_ajustado, _pct(local.margen_ajustado_pct)) == (D("15.93"), "18.7 %")
    assert local.nivel is None
    assert nueva.motivos == ()
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is False
    assert c.repo.oportunidades_abiertas(instante=T1) == ()
    assert recalcular(c.repo, nueva.id).coincide is True


# =========================================================================================
# Prueba unitaria de la tarea: una observación del mismo día no cambia el habitual
# =========================================================================================


@pytest.mark.parametrize(
    ("dias", "cambia"),
    [pytest.param(-1, True, id="ayer-cambia"), pytest.param(0, False, id="hoy-no-cambia")],
)
def test_una_observacion_del_mismo_dia_no_cambia_el_habitual(dias, cambia):
    """REQ §3.2 paso 3 punto 5 (DEC-224): la mediana no incluye el día evaluado. Con B1
    abierta (habitual = (114 + 124) ÷ 2 = $119 con 8 valores), una observación **agotada** de
    una tercera cadena a $124 (agotada: no entra al mercado hoy, DEC-261/S-03) solo puede
    cambiar el habitual. De ayer: 9 valores → mediana $124 → cambia el habitual y B1 se
    reevalúa con ``PRECIO_HABITUAL``. De hoy: no cuenta → ninguna referencia cambia → no hay
    reevaluación."""
    c = Carga()
    anterior, _ = _abrir_b1(c)
    extraido = _en(dias, horas=-0.25) if dias == 0 else _en(dias, horas=-3)
    nueva_obs = _tercera("124.00", extraido, availability={"state": "out_of_stock"})

    reporte = c.cargar("habitual.jsonl", nueva_obs, en=T1)

    reevaluadas = c.reevaluaciones(reporte)
    if not cambia:
        assert reevaluadas == []
        assert [a.id for a in c.repo.oportunidades_abiertas(instante=T1)] == [anterior.id]
        return
    (nueva,) = reevaluadas
    assert nueva.referencias_cambiadas == (ReferenciaPrecio.PRECIO_HABITUAL,)
    assert nueva.referencias.precio_habitual == D("124")
    assert nueva.referencias.precio_mercado_hoy == D("119")
    assert nueva.id_evaluacion_anterior == anterior.id


# =========================================================================================
# B9 por archivo, DEC-261 y DEC-265
# =========================================================================================


@pytest.mark.scenario("B9 (base)")
def test_b9_tercera_cadena_a_99_reevalua_b1_y_el_aviso_sigue_en_muy_recomendable():
    """REQ B9 y §3.2.5: con B1 abierta, Target a $99 (hace 10 h) cambia el mercado hoy → B1 se
    reevalúa con el resultado de B9: Amazon Recomendable ($134.19), local $75.74, neto $34.99
    (112.0%), Muy recomendable ($69.98); Recomendable, Amazon; el aviso sigue en Muy
    recomendable (venta local): no es "ya no recomendado" y la oportunidad sigue abierta."""
    c = Carga()
    anterior, _ = _abrir_b1(c)
    target = _tercera("99.00", _en(horas=10, base=T1))

    reporte = c.cargar("b9.jsonl", target, en=T1)

    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.referencias_cambiadas == (ReferenciaPrecio.PRECIO_MERCADO_HOY,)
    amazon, local = _canal(nueva, Canal.AMAZON), _canal(nueva, Canal.LOCAL)
    assert (amazon.nivel, amazon.ganancia_total) == (Nivel.RECOMENDABLE, D("134.19"))
    assert (local.precio_venta, local.margen_neto) == (D("75.74"), D("34.99"))
    assert _pct(local.margen_neto_pct) == "112.0 %"
    assert (local.nivel, local.ganancia_total) == (Nivel.MUY_RECOMENDABLE, D("69.98"))
    assert (nueva.resultado, nueva.canal_elegido) == (Resultado.NIVEL_ASIGNADO, Canal.AMAZON)
    assert (nueva.nivel_aviso, nueva.canal_aviso) == (Nivel.MUY_RECOMENDABLE, Canal.LOCAL)
    assert nueva.ya_no_recomendado is False
    assert [a.id for a in c.repo.oportunidades_abiertas(instante=T1)] == [nueva.id]


def test_dec_261_un_agotado_reciente_saca_a_la_publicacion_y_reevalua():
    """DEC-261: de cada publicación, primero la observación más reciente dentro de 48 h y
    después se exige que esté disponible. B1 abierta con Target a $99 (mercado hoy $99,
    Recomendable en Amazon y Muy recomendable local); Target aparece **agotada** hace 10 min →
    sale del mercado hoy, que vuelve a $119 → B1 se reevalúa con el resultado de B1. Con el
    orden al revés (filtrar disponibles y luego tomar la más reciente) seguiría el $99 y no
    habría cambio."""
    c2 = Carga()
    target = _tercera("99.00", _en(horas=10))
    reporte = c2.cargar("b1b9.jsonl", *_historial_b1(), target, _oferta_b1(), en=T0)
    anterior = c2.evaluacion_de(reporte, _oferta_b1())
    assert anterior.referencias.precio_mercado_hoy == D("99")
    assert _canal(anterior, Canal.AMAZON).nivel is Nivel.RECOMENDABLE

    agotado = _tercera("99.00", _en(horas=-0.25), availability={"state": "out_of_stock"})
    otra = c2.cargar("agotado.jsonl", agotado, en=T1)

    (nueva,) = c2.reevaluaciones(otra)
    assert nueva.referencias_cambiadas == (ReferenciaPrecio.PRECIO_MERCADO_HOY,)
    assert nueva.referencias.precio_mercado_hoy == D("119")
    assert _canal(nueva, Canal.AMAZON).nivel is Nivel.MUY_RECOMENDABLE
    assert (nueva.canal_elegido, nueva.nivel_aviso) == (Canal.AMAZON, Nivel.MUY_RECOMENDABLE)
    assert nueva.ya_no_recomendado is False


def test_rnf_3_recalcular_detecta_un_ya_no_recomendado_alterado():
    """RNF-3 y el cambio de ``recalcular`` en T22: el "ya no recomendado" guardado se compara
    con el recalculado contra la evaluación anterior; un registro con el valor alterado no
    coincide y la diferencia es solo ese campo."""
    c = Carga()
    _abrir_b1(c)
    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.ya_no_recomendado is True
    otro = UUID(int=0x7222_DEAD)
    entrada = dataclasses.replace(nueva.entrada, id_evaluacion=otro)
    c.repo.guardar_evaluacion(
        dataclasses.replace(nueva, id=otro, entrada=entrada, ya_no_recomendado=False)
    )

    resultado = recalcular(c.repo, otro)

    assert resultado.coincide is False
    assert [d.campo for d in resultado.diferencias] == ["no_longer_recommended"]


def test_dec_265_la_reevaluacion_usa_la_oferta_exacta_del_input_snapshot():
    """DEC-265: la oferta de la reevaluación es exactamente la del ``input_snapshot`` de la
    evaluación anterior (no se vuelve a leer de las columnas), y la reevaluación se recalcula
    igual (RNF-3)."""
    c = Carga()
    anterior, _ = _abrir_b1(c)
    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.entrada.oferta == anterior.entrada.oferta
    assert recalcular(c.repo, nueva.id).coincide is True


# =========================================================================================
# DEC-284 — observaciones guardadas sin evaluación
# =========================================================================================


class _FallaEn:
    """``motor.evaluar`` que falla en la llamada número ``k`` (1 = la primera)."""

    def __init__(self, k: int, original) -> None:
        self.k, self.original, self.llamadas = k, original, 0

    def __call__(self, contexto):
        self.llamadas += 1
        if self.llamadas == self.k:
            raise RuntimeError("falla sintética del motor")
        return self.original(contexto)


def _ofertas_evaluadas(repo) -> list[UUID]:
    from oip.persistencia import tablas

    return [
        f["offer_observation_id"]
        for f in repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["offer_observation_id"] is not None
    ]


def test_dec_284_falla_a_mitad_recarga_y_una_ya_evaluada_no_se_repite(monkeypatch):
    """DEC-284: la carga de B1 (8 observaciones de Walmart, 3 fichas y la oferta, en ese
    orden) falla en la 3.ª evaluación → las 2 primeras quedan evaluadas y las demás (también
    la oferta de B1) guardadas sin evaluación. Volver a cargar el mismo archivo: todo es
    duplicado, no hay evaluaciones "nuevas", y la reevaluación evalúa las pendientes una vez
    cada una (no las fichas, DEC-203); B1 queda abierta con su resultado. Una tercera carga no
    evalúa nada."""
    c = Carga()
    renglones = [*_historial_b1(), _oferta_b1()]
    origenes = [r for r in renglones if "amazonListing" not in r]
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEn(3, original))

    with pytest.raises(RuntimeError):
        c.cargar("b1.jsonl", *renglones, en=T0)
    monkeypatch.setattr(motor, "evaluar", original)

    ids_origen = [c.id_obs(r) for r in origenes]
    assert _ofertas_evaluadas(c.repo) == ids_origen[:2]
    pendientes = c.repo.observaciones_sin_evaluacion(instante=T1)
    assert {p.id for p in pendientes} == set(ids_origen[2:])
    assert all(not p.observacion.es_ficha_amazon for p in pendientes)

    otra = c.cargar("b1.jsonl", *renglones, en=T1)

    assert (otra.cargados, otra.duplicados, otra.evaluaciones) == (0, len(renglones), ())
    evaluadas = _ofertas_evaluadas(c.repo)
    assert sorted(evaluadas) == sorted(ids_origen)  # una vez cada una, sin las fichas
    assert len(otra.reevaluaciones) == len(ids_origen) - 2
    (abierta,) = c.repo.oportunidades_abiertas(instante=T1)
    assert abierta.id_observacion_oferta == c.id_obs(_oferta_b1())
    assert abierta.evaluado_en == T1
    assert abierta.id_evaluacion_anterior is None
    assert c.repo.observaciones_sin_evaluacion(instante=T1) == ()

    tercera = c.cargar("b1.jsonl", *renglones, en=T1 + dt.timedelta(minutes=5))
    assert (tercera.evaluaciones, tercera.reevaluaciones) == ((), ())
    assert sorted(_ofertas_evaluadas(c.repo)) == sorted(ids_origen)


def test_dec_284_una_pendiente_de_otra_carga_se_evalua_en_la_carga_siguiente(monkeypatch):
    """DEC-284 busca en **todas** las observaciones sin evaluación, no solo las del archivo:
    la carga de B1 falla en la oferta (la última); una carga posterior de **otro** archivo (la
    ficha de B9 b) evalúa primero la oferta pendiente (al instante de esa carga, ya con la
    ficha nueva) y no hay reevaluación de §3.2.5 porque no había oportunidad abierta."""
    c = Carga()
    renglones = [*_historial_b1(), _oferta_b1()]
    n_origen = sum(1 for r in renglones if "amazonListing" not in r)
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEn(n_origen, original))
    with pytest.raises(RuntimeError):
        c.cargar("b1.jsonl", *renglones, en=T0)
    monkeypatch.setattr(motor, "evaluar", original)
    assert c.repo.oportunidades_abiertas(instante=T0) == ()

    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)

    (evaluada,) = [c.repo.leer_evaluacion(i) for i in reporte.reevaluaciones]
    assert evaluada.id_observacion_oferta == c.id_obs(_oferta_b1())
    assert evaluada.id_evaluacion_anterior is None
    assert evaluada.referencias.precio_mercado_hoy == D("60")
    assert evaluada.resultado is Resultado.SIN_NIVEL
    assert evaluada.ya_no_recomendado is False


# =========================================================================================
# Lectura (1) del developer: la primera evaluación de ``oip cargar`` pierde marca y GTIN
# =========================================================================================

_LECTURA_1 = (
    "Defecto heredado de T21 (presente en main a2ee0ae; T22 no lo introduce ni lo empeora): "
    "la primera evaluación de una carga lee la oferta de las columnas (TAB-05 a TAB-07), sin "
    "brand, model ni gtin, así que las listas de PAR-05 por marca o producto no se aplican "
    "(REQ §3.2 paso 7, RN-006; §6 Listas; design.md §3). Reportado en #34."
)


def _config_restringida(clave: str, valor: str):
    return _config((f"  {clave}: []\n", f"  {clave}: [{valor}]\n"))


@pytest.mark.parametrize(
    ("clave", "valor"),
    [
        pytest.param("amazon_restricted_brands", SIERRA["brand"], id="marca-restringida"),
        pytest.param(
            "amazon_restricted_products", f"{{gtin: '{GTIN_SIERRA}'}}", id="producto-por-gtin"
        ),
        pytest.param(
            "amazon_restricted_products",
            f"{{brand: {SIERRA['brand']}, model: {SIERRA['model']}}}",
            id="producto-por-marca-y-modelo",
        ),
    ],
)
def test_lectura_1_oip_cargar_aplica_la_lista_de_restringidos_en_amazon(clave, valor):
    """REQ §3.2 paso 7 y §6 (Listas: marcas y productos restringidos; S-09): B1 con la marca
    (o el producto) en la lista de restringidos de Amazon, **cargada por archivo**: Amazon
    debe quedar cerrado con ``NO VENDIBLE EN AMAZON (POR AHORA)`` y, como en B25/B26 (a), el
    resultado es Muy recomendable, venta local ($100.58)."""
    c = Carga(_config_restringida(clave, valor))
    registro, _ = _abrir_b1(c)
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in amazon.causas_cerrado
    assert (registro.canal_elegido, registro.nivel_aviso) == (Canal.LOCAL, Nivel.MUY_RECOMENDABLE)


def test_lectura_1_oip_cargar_marca_material_peligroso_por_marca():
    """REQ §3.2.3 (marcas informativas) y S-07: una marca de la lista de material peligroso
    (PAR-05 ``hazmat_brands``) deja la marca ``MATERIAL PELIGROSO`` en Amazon, sin cerrarlo.
    Cargada por archivo, la marca no llega al motor."""
    c = Carga(_config_restringida("hazmat_brands", SIERRA["brand"]))
    registro, _ = _abrir_b1(c)
    assert "MATERIAL PELIGROSO" in _canal(registro, Canal.AMAZON).marcas


@pytest.mark.parametrize(
    ("clave", "valor"),
    [
        pytest.param("amazon_restricted_brands", SIERRA["brand"], id="marca-restringida"),
        pytest.param(
            "amazon_restricted_products", f"{{gtin: '{GTIN_SIERRA}'}}", id="producto-por-gtin"
        ),
    ],
)
def test_lectura_1_control_amazon_queda_cerrado_y_la_reevaluacion_lo_hereda(clave, valor):
    """Control de la lectura (1), con DEC-290 (T26): por archivo, la oferta del
    ``input_snapshot`` trae ``brand``, ``model`` y ``gtin`` del producto (el GTIN como GTIN-14)
    y Amazon queda cerrado con ``NO VENDIBLE EN AMAZON (POR AHORA)`` (Muy recomendable, venta
    local). La reevaluación de B9 (b) toma esa misma oferta (DEC-265), así que también cierra
    Amazon."""
    c = Carga(_config_restringida(clave, valor))
    registro, _ = _abrir_b1(c)
    oferta = registro.entrada.oferta.observacion
    # DEC-290: la oferta se completa desde el producto (TAB-03 y su identificador GTIN-14).
    assert (oferta.brand, oferta.model, oferta.gtin) == (
        SIERRA["brand"],
        SIERRA["model"],
        GTIN_SIERRA.zfill(14),
    )
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in amazon.causas_cerrado
    assert (registro.canal_elegido, registro.nivel_aviso) == (Canal.LOCAL, Nivel.MUY_RECOMENDABLE)

    # Control de la configuración: con la oferta completa del archivo (con marca y GTIN), el
    # motor sí cierra Amazon. Lo único que falta en la carga es la marca y el GTIN.
    datos = {k: v for k, v in _oferta_b1().items() if k != "recordType"}
    completa = dataclasses.replace(
        registro.entrada.oferta, observacion=leer_observacion(datos, zona=TIJUANA)
    )
    control = motor.evaluar(dataclasses.replace(registro.entrada, oferta=completa))
    cerrado = _canal(control, Canal.AMAZON)
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in cerrado.causas_cerrado
    assert (control.canal_elegido, control.nivel_aviso) == (Canal.LOCAL, Nivel.MUY_RECOMENDABLE)
    assert _canal(control, Canal.LOCAL).ganancia_total == D("100.58")

    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.entrada.oferta == registro.entrada.oferta
    # DEC-290: la reevaluación hereda la oferta completa y también cierra Amazon.
    reevaluado = _canal(nueva, Canal.AMAZON)
    assert reevaluado.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in reevaluado.causas_cerrado
    assert nueva.ya_no_recomendado is True


# =========================================================================================
# Integración (PostgreSQL): B9 (b) por archivo
# =========================================================================================

_VARIABLE = "OIP_TEST_DATABASE_URL"


def _url():
    from sqlalchemy.engine import make_url

    valor = os.environ.get(_VARIABLE, "").strip()
    if not valor:
        pytest.skip(f"sin {_VARIABLE}: las pruebas de integración se saltan (DEC-233)")
    url = make_url(valor)
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    return url


def _limpiar(motor_db) -> None:
    from sqlalchemy import text

    from oip.persistencia import tablas
    from oip.persistencia.adquisicion import tablas as tablas_adquisicion
    from oip.persistencia.avisos import tablas as tablas_avisos
    from oip.persistencia.busqueda import tablas as tablas_busqueda
    from oip.persistencia.compras import tablas as tablas_compras
    from oip.persistencia.configurable import tablas as tablas_config
    from oip.persistencia.locales import tablas as tablas_locales

    nombres = ", ".join(
        [
            *tablas.metadata.tables,
            *tablas_avisos.metadata.tables,
            *tablas_adquisicion.metadata.tables,
            *tablas_busqueda.metadata.tables,
            *tablas_config.metadata.tables,
            *tablas_compras.metadata.tables,
            *tablas_locales.metadata.tables,
            "alembic_version",
        ]
    )
    with motor_db.begin() as conexion:
        conexion.execute(text("DROP VIEW IF EXISTS open_opportunity"))
        conexion.execute(text(f"DROP TABLE IF EXISTS {nombres} CASCADE"))


@pytest.fixture
def repo_postgres():
    from alembic import command
    from alembic.config import Config

    from oip.persistencia.repositorios import RepositorioPostgres, crear_motor

    motor_db = crear_motor(_url())
    _limpiar(motor_db)
    try:
        with motor_db.begin() as conexion:
            config = Config(str(RAIZ / "alembic.ini"))
            config.attributes["connection"] = conexion
            command.upgrade(config, "head")
        yield RepositorioPostgres(motor_db)
    finally:
        _limpiar(motor_db)
        motor_db.dispose()


@pytest.mark.integracion
@pytest.mark.scenario("B9 (b)")
def test_b9_b_por_archivo_contra_postgres(repo_postgres):
    """B9 (b) por archivo contra PostgreSQL: TAB-12 (vista ``open_opportunity``) deja de
    mostrar B1 y la reevaluación guarda la anterior, las referencias cambiadas y "ya no
    recomendado"; RNF-3."""
    c = Carga(repo=repo_postgres)
    anterior, _ = _abrir_b1(c)
    _afirmar_b1(anterior)
    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert _canal(nueva, Canal.AMAZON).margen_ajustado == D("1.65")
    assert c.repo.oportunidades_abiertas(instante=T1) == ()
    assert recalcular(c.repo, nueva.id).coincide is True


@pytest.mark.integracion
def test_dec_284_contra_postgres(repo_postgres, monkeypatch):
    """DEC-284 contra PostgreSQL: la carga de B1 falla en la 3.ª evaluación; la recarga evalúa
    las pendientes una vez cada una y B1 queda abierta."""
    c = Carga(repo=repo_postgres)
    renglones = [*_historial_b1(), _oferta_b1()]
    n_origen = sum(1 for r in renglones if "amazonListing" not in r)
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEn(3, original))
    with pytest.raises(RuntimeError):
        c.cargar("b1.jsonl", *renglones, en=T0)
    monkeypatch.setattr(motor, "evaluar", original)
    assert len(c.repo.observaciones_sin_evaluacion(instante=T1)) == n_origen - 2

    otra = c.cargar("b1.jsonl", *renglones, en=T1)

    assert otra.evaluaciones == () and len(otra.reevaluaciones) == n_origen - 2
    assert c.repo.observaciones_sin_evaluacion(instante=T1) == ()
    (abierta,) = c.repo.oportunidades_abiertas(instante=T1)
    assert abierta.id_observacion_oferta == c.id_obs(_oferta_b1())
