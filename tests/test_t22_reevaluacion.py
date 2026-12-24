"""Pruebas de T22: reevaluación de oportunidades abiertas (CMP-18, CMP-21; REQ §3.2.5,
design.md §10 punto 5 y Pendiente 6; DEC-261, DEC-265, DEC-284), con B2 (b) y B9 (b).

- B9 (b): B1 abierta y avisada (Muy recomendable, Amazon); llega una ficha de Amazon con el
  botón de compra en $60 → se reevalúa, da ``SIN_NIVEL`` y sale "ya no recomendado".
- B2 (b): B2 abierta en Vigilar; llega una ficha con el botón en $105 → ``SIN_NIVEL``, sin
  "ya no recomendado" (Vigilar nunca tuvo aviso).
- B9: con B1 abierta, una observación de otra cadena a $99 (cargada por archivo) cambia el
  precio de mercado hoy → B1 se reevalúa con el resultado de B9 y el aviso sigue en Muy
  recomendable.
- La oferta de la reevaluación es la del ``input_snapshot`` (DEC-265): una marca restringida
  reevaluada da el mismo resultado.
- El mercado hoy sigue el orden del filtro de DEC-261: un agotado reciente saca a la
  publicación y eso es un cambio de referencia.
- Una observación del mismo día no cambia el precio habitual (excluye el día evaluado).
- DEC-284: la reevaluación evalúa las observaciones guardadas sin evaluación; una ya evaluada
  no se vuelve a evaluar por esta vía.

Fixtures sintéticos: comercios ficticios con dominios de example.com y example.net y las
sucursales de ``config_tienda_prueba``; ninguna prueba abre una URL. Instante explícito, sin
reloj ni zona de la máquina; ids deterministas. Las pruebas con ``integracion`` corren
también contra PostgreSQL y se saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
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
from oip.catalogos import (
    Canal,
    Categoria,
    CausaCanalCerrado,
    EstadoCanal,
    Identificacion,
    Marca,
    Nivel,
    ReferenciaPrecio,
    Resultado,
    TipoRegistro,
)
from oip.configuracion import cargar_configuracion_texto
from oip.dinero import formatear_porcentaje
from oip.entradas.capturas import leer_captura
from oip.entradas.cargador import cargar, huella_captura
from oip.entradas.contrato import leer_observacion
from oip.entradas.validacion import url_canonica
from oip.evaluacion import motor, reevaluacion
from oip.evaluacion.contexto import ContextoEvaluacion, EvaluacionCanal, ObservacionRegistrada
from oip.persistencia import ensamblador
from oip.persistencia.ensamblador import recalcular, reevaluar_carga, reevaluar_por_observacion
from oip.persistencia.repositorios import (
    CapturaNueva,
    Carga,
    IdentificadorProducto,
    ObservacionNueva,
    Producto,
    Publicacion,
    RepositorioMemoria,
)

D = Decimal
RAIZ = Path(__file__).resolve().parent.parent
ZONA = ZoneInfo("America/Tijuana")
#: Instante de la evaluación anterior (fuera de la temporada de juguetes).
T0 = dt.datetime(2026, 10, 14, 13, 0, tzinfo=ZONA)
#: Instante de la reevaluación: 30 min después (la oferta de B1 sigue con confianza Alta).
T1 = T0 + dt.timedelta(minutes=30)
CONFIG_EN = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)

PRODUCTO = UUID(int=0x2200)
PUB_OFERTA = UUID(int=0x2201)
PUB_AMAZON = UUID(int=0x2202)
PUB_OTRA = UUID(int=0x2203)  # tienda-prueba-2 (Walmart en B1 y B2)
PUB_TERCERA = UUID(int=0x2204)  # tienda-b (Target en B9)

_EXTRA = "  tienda-b: {chain: cadena-b, domains: [example.net], amazon_listing: false}\n"
_SIN_MARCAS_RESTRINGIDAS = "  amazon_restricted_brands: []\n"
_TALADRO = {"title": "Taladro de prueba", "brand": "MarcaT", "model": "TD-2"}
_SIERRA = {"title": "Sierra circular de prueba", "brand": "MarcaP", "model": "SC-1"}
_GTIN_SIERRA = "036000291452"
_URL = {
    TIENDA_PRUEBA: f"https://tienda.{DOMINIO_PRUEBA}/p/22",
    TIENDA_PRUEBA_2: f"https://{DOMINIO_PRUEBA_2}/p/22",
    "tienda-b": "https://example.net/p/22",
    "amazon": "https://amazon.example.com/dp/T22",
}


def _config(*reemplazos: tuple[str, str]):
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    texto = texto.replace("\nretailers:\n", "\nretailers:\n" + _EXTRA, 1)
    for viejo, nuevo in reemplazos:
        assert texto.count(viejo) == 1, viejo
        texto = texto.replace(viejo, nuevo)
    return cargar_configuracion_texto(texto, origen="t22")


CONFIG = _config()
#: Marca de la sierra restringida en Amazon (PAR-05): Amazon cerrado, NO VENDIBLE.
CONFIG_RESTRINGIDA = _config(
    (_SIN_MARCAS_RESTRINGIDAS, f"  amazon_restricted_brands: [{_SIERRA['brand']}]\n")
)


class Ids:
    """``nuevo_id`` determinista y creciente; guarda los ids que dio."""

    def __init__(self, base: int) -> None:
        self.n = base
        self.dados: list[UUID] = []

    def __call__(self) -> UUID:
        self.n += 1
        nuevo = UUID(int=self.n)
        self.dados.append(nuevo)
        return nuevo


def _momento(dias: int = 0, horas_antes: int = 0, minutos: int = 0) -> dt.datetime:
    return T0 + dt.timedelta(days=dias, minutes=minutos) - dt.timedelta(hours=horas_antes)


class Escenario:
    """Un repositorio en memoria con la configuración guardada, donde se guardan las
    observaciones de un escenario y su evaluación anterior (la oportunidad abierta)."""

    def __init__(self, config=CONFIG, repo=None) -> None:
        self.repo = RepositorioMemoria() if repo is None else repo
        self.version, _ = self.repo.guardar_version_configuracion(config, cargada_en=CONFIG_EN)
        self.obs_ids = Ids(0x22_0000)
        self.ids = Ids(0x22_F000)
        self.publicaciones: set[UUID] = set()
        self.producto = False
        self.carga: UUID | None = None

    # Observaciones --------------------------------------------------------------------

    def obs(
        self,
        precio: str,
        *,
        comercio: str,
        publicacion: UUID,
        momento: dt.datetime,
        producto: dict[str, str],
        **cambios: Any,
    ) -> ObservacionRegistrada:
        datos: dict[str, Any] = {
            "retailerCode": comercio,
            "productUrl": _URL[comercio],
            "category": "tools",
            "price": {"current": precio, "currency": "USD"},
            "seller": "comercio",
            "condition": "new",
            "availability": {"state": "in_stock_confirmed"},
            "purchaseMode": "envio",
            "extractedAt": momento.isoformat(),
            "blocked": False,
            **producto,
        }
        datos.update(cambios)
        return ObservacionRegistrada(leer_observacion(datos), self.obs_ids(), publicacion, PRODUCTO)

    def ficha(self, producto, buy_box: str | None, momento: dt.datetime, **listing):
        return self.obs(
            "999.00",
            comercio="amazon",
            publicacion=PUB_AMAZON,
            momento=momento,
            producto=producto,
            amazonListing={"buyBoxPrice": buy_box, **listing},
        )

    def guardar(self, *registradas: ObservacionRegistrada) -> None:
        for r in registradas:
            o = r.observacion
            producto = None
            if not self.producto:
                producto = Producto(
                    id=PRODUCTO,
                    creado_en=o.extracted_at,
                    marca=o.brand,
                    modelo=o.model,
                    categoria=Categoria("tools"),
                )
                self.producto = True
            publicacion = None
            if r.id_publicacion not in self.publicaciones:
                publicacion = Publicacion(
                    id=r.id_publicacion,
                    id_producto=PRODUCTO,
                    comercio=o.retailer_code,
                    url_canonica=url_canonica(str(o.product_url)),
                    vista_por_primera_vez=o.extracted_at,
                    tienda=o.store_code,
                )
                self.publicaciones.add(r.id_publicacion)
            identificadores = ()
            if producto is not None and o.gtin is not None:
                identificadores = (IdentificadorProducto("gtin", o.gtin.zfill(14)),)
            guardada = self.repo.guardar_observacion(
                ObservacionNueva(
                    registrada=r,
                    identificacion=Identificacion.CONFIRMED,
                    clave_idempotencia=f"t22|{r.id}",
                    origen="worker",
                    recibida_en=o.extracted_at,
                    producto=producto,
                    identificadores=identificadores,
                    publicacion=publicacion,
                )
            )
            assert guardada

    def capturas(self, tipo: TipoRegistro, *capturas_: Any, en: dt.datetime) -> None:
        if not self.producto:
            self.repo.guardar_producto(
                Producto(id=PRODUCTO, creado_en=en, categoria=Categoria("tools"))
            )
            self.producto = True
        if self.carga is None:
            self.carga = self.ids()
            self.repo.iniciar_carga(
                Carga(
                    id=self.carga,
                    archivo="capturas_t22.jsonl",
                    sha256_archivo="0" * 64,
                    formato="jsonl",
                    iniciada_en=en,
                    id_version_configuracion=self.version.id,
                )
            )
        for captura in capturas_:
            assert self.repo.guardar_captura(
                CapturaNueva(
                    id=self.ids(),
                    captura=captura,
                    huella=huella_captura(tipo, captura),
                    id_carga=self.carga,
                    capturada_en=en,
                    id_producto=PRODUCTO,
                )
            )

    # La oportunidad abierta -----------------------------------------------------------

    def abrir(self, oferta, historial, fichas, *, instante: dt.datetime = T0, **capturas_: Any):
        """Guarda las observaciones y la evaluación anterior: la del motor con la oferta
        exacta (la que guarda su ``input_snapshot``) al ``instante``."""
        self.guardar(oferta, *historial, *fichas)
        contexto = ContextoEvaluacion(
            id_evaluacion=self.ids(),
            instante=instante,
            configuracion=self.version.configuracion,
            id_version_configuracion=self.version.id,
            oferta=oferta,
            historial=tuple(historial),
            fichas_amazon=tuple(fichas),
            **capturas_,
        )
        registro = motor.evaluar(contexto)
        self.repo.guardar_evaluacion(registro)
        return self.repo.leer_evaluacion(registro.id)

    def reevaluar(self, *nuevas: ObservacionRegistrada, instante: dt.datetime = T1):
        """Guarda las observaciones nuevas y corre la reevaluación de §3.2.5 de cada una (sin
        la parte de DEC-284: el historial del escenario se guarda sin evaluaciones propias)."""
        self.guardar(*nuevas)
        registros = []
        for nueva in nuevas:
            registros += reevaluar_por_observacion(
                self.repo, nueva.id, instante, self.version, nuevo_id=self.ids
            )
        return tuple(registros)


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    (encontrado,) = [c for c in registro.canales if c.canal is canal]
    return encontrado


def _pct(valor: Decimal) -> str:
    return formatear_porcentaje(valor)


# --- B1 (la oportunidad de B9 b) ----------------------------------------------------------


def _oferta_b1(esc: Escenario) -> ObservacionRegistrada:
    """B1: tienda física en liquidación, herramientas, 4 kg, $29.00 con tachado $129.00,
    "3 disponibles" hace 2 h, tienda a 7.75%."""
    return esc.obs(
        "29.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_momento(horas_antes=2),
        producto=_SIERRA,
        storeCode=SUCURSAL_PRUEBA,
        gtin=_GTIN_SIERRA,
        weightKg="4",
        price={"current": "29.00", "was": "129.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 3},
        isClearance=True,
        purchaseMode="tienda",
        taxLocation="tienda_prueba",
    )


def _historial_b1(esc: Escenario) -> list[ObservacionRegistrada]:
    """La segunda cadena (Walmart): $124 hoy (hace 8 h) y hace 60 días."""
    return [
        esc.obs("124.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA, momento=_momento(-60),
                producto=_SIERRA),
        esc.obs("124.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA,
                momento=_momento(horas_antes=8), producto=_SIERRA),
    ]  # fmt: skip


def _fichas_b1(esc: Escenario) -> list[ObservacionRegistrada]:
    """Botón de compra $119 hoy (hace 2 h) y los 6 días anteriores; ranking 6,000 los 7 días
    que terminan hoy y hace 30 días; 5 vendedores; 200 comprados; mínimo de 60 días $109."""
    hoy = {"rankMain": 6000, "sellersNew": 5, "boughtLastMonth": 200}
    fichas = [esc.ficha(_SIERRA, "119.00", _momento(horas_antes=2), **hoy)]
    fichas += [
        esc.ficha(_SIERRA, "119.00", _momento(-d), rankMain=6000, sellersNew=5) for d in range(1, 7)
    ]
    fichas += [
        esc.ficha(_SIERRA, None, _momento(-d), rankMain=6000, sellersNew=5) for d in range(30, 37)
    ]
    fichas.append(esc.ficha(_SIERRA, "109.00", _momento(-20), sellersNew=5))
    return fichas


def _target_b9(esc: Escenario, *, momento=None, **cambios) -> ObservacionRegistrada:
    """B9: otra cadena (Target) a $99 hoy (hace 10 h)."""
    return esc.obs(
        "99.00",
        comercio="tienda-b",
        publicacion=PUB_TERCERA,
        momento=_momento(horas_antes=10) if momento is None else momento,
        producto=_SIERRA,
        **cambios,
    )


def _abrir_b1(esc: Escenario, *extra: ObservacionRegistrada):
    anterior = esc.abrir(_oferta_b1(esc), [*_historial_b1(esc), *extra], _fichas_b1(esc))
    return anterior


def _afirmar_b1_abierta(anterior) -> None:
    assert anterior.resultado is Resultado.NIVEL_ASIGNADO
    assert anterior.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert anterior.canal_elegido is Canal.AMAZON
    assert anterior.referencias.precio_habitual == D("119")
    assert _canal(anterior, Canal.AMAZON).margen_ajustado == D("44.73")


def _ficha_b9_b(esc: Escenario) -> ObservacionRegistrada:
    """B9 (b): la ficha de Amazon con el botón de compra en $60 (después de abrir B1)."""
    hoy = {"rankMain": 6000, "sellersNew": 5, "boughtLastMonth": 200}
    return esc.ficha(_SIERRA, "60.00", _momento(minutos=20), **hoy)


@pytest.mark.scenario("B9 (b)")
def test_b9_b_pierde_el_nivel_y_sale_ya_no_recomendado():
    """REQ B9 (b): con B1 abierta y avisada (Muy recomendable, Amazon), la ficha de Amazon con
    el botón en $60 cambia el precio de mercado hoy, el mínimo de 60 días y el precio de venta
    esperado en Amazon → B1 se reevalúa: mercado hoy $60, real 75.6% (el habitual sigue en
    $119); Amazon neto $3.75 (12.0%), devoluciones $2.10, castigo $0, ajustado $1.65 (5.3%) →
    sin nivel; local $45.90, neto $5.15 (16.5%), ajustado $5.15 → sin nivel; ``SIN_NIVEL`` y
    "ya no recomendado" (la anterior tenía aviso)."""
    esc = Escenario()
    anterior = _abrir_b1(esc)
    _afirmar_b1_abierta(anterior)
    ficha = _ficha_b9_b(esc)

    (nueva,) = esc.reevaluar(ficha)

    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.referencias_cambiadas == (
        ReferenciaPrecio.PRECIO_MERCADO_HOY,
        ReferenciaPrecio.MINIMO_60_DIAS_AMAZON,
        ReferenciaPrecio.PRECIO_VENTA_AMAZON,
    )
    assert nueva.evaluado_en == T1
    assert nueva.id_observacion_oferta == anterior.id_observacion_oferta
    assert nueva.id_publicacion == PUB_OFERTA
    refs = nueva.referencias
    assert refs.precio_mercado_hoy == D("60")
    assert refs.minimo_60_dias_amazon == D("60")
    assert refs.precio_venta_amazon == D("60")
    assert refs.precio_habitual == D("119")
    assert _pct(nueva.descuento_real) == "75.6 %"
    assert Marca.COMPETENCIA_MAS_BARATA.value not in nueva.marcas  # 60 ≥ 60 × 85% = 51

    amazon = _canal(nueva, Canal.AMAZON)
    assert amazon.costo_venta == D("25.00")  # 9.00 + 14 + 2
    assert amazon.margen_neto == D("3.75")
    assert _pct(amazon.margen_neto_pct) == "12.0 %"
    assert amazon.costo_devoluciones == D("2.10")
    assert amazon.castigo == D("0.00")
    assert amazon.margen_ajustado == D("1.65")
    assert _pct(amazon.margen_ajustado_pct) == "5.3 %"
    assert amazon.nivel is None

    local = _canal(nueva, Canal.LOCAL)
    assert local.precio_venta == D("45.90")
    assert local.margen_neto == D("5.15")
    assert _pct(local.margen_neto_pct) == "16.5 %"
    assert local.castigo == D("0.00")
    assert local.margen_ajustado == D("5.15")
    assert local.nivel is None

    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.nivel_aviso is None
    assert nueva.ya_no_recomendado is True

    # La anterior se conserva; la oportunidad ya no está abierta; RNF-3 vale.
    assert esc.repo.leer_evaluacion(anterior.id) == anterior
    assert esc.repo.leer_evaluacion(nueva.id) == nueva
    assert esc.repo.oportunidades_abiertas(instante=T1, id_producto=PRODUCTO) == ()
    assert recalcular(esc.repo, nueva.id).coincide is True


@pytest.mark.scenario("B9 (base)")  # DEC-325: comprueba el último punto de B9 base del REQ
def test_b9_otra_cadena_a_99_reevalua_b1_y_el_aviso_sigue_en_muy_recomendable():
    """REQ B9 y §3.2.5: con B1 abierta y avisada, una observación de otra cadena a $99 (hace
    10 h), **cargada por archivo**, cambia el precio de mercado hoy → B1 se reevalúa con el
    resultado de B9: ``COMPETENCIA MÁS BARATA`` (99 < 101.15), Amazon baja a Recomendable
    ($134.19), local $75.74, neto $34.99 (112.0%), Muy recomendable ($69.98); Recomendable,
    Amazon; el nivel del aviso sigue en Muy recomendable (venta local): no es "ya no
    recomendado". El reporte de la carga trae el id de la reevaluación."""
    esc = Escenario()
    anterior = _abrir_b1(esc)
    _afirmar_b1_abierta(anterior)
    renglon = {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": TIENDA_PRUEBA_2,
        "productUrl": f"https://{DOMINIO_PRUEBA_2}/p/22-b9",
        "gtin": _GTIN_SIERRA,
        "category": "tools",
        "price": {"current": "99.00", "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": (T1 - dt.timedelta(hours=10)).isoformat(),
        "blocked": False,
        **_SIERRA,
    }
    contenido = json.dumps(renglon).encode("utf-8") + b"\n"

    reporte = cargar("b9.jsonl", contenido, esc.repo, esc.version, T1, nuevo_id=esc.ids)

    assert reporte.cargados == 1 and len(reporte.evaluaciones) == 1
    reevaluadas = [esc.repo.leer_evaluacion(i) for i in reporte.reevaluaciones]
    # Las observaciones del historial del escenario no tenían evaluación propia: DEC-284 las
    # evalúa primero; después va la reevaluación de B1 (la única con evaluación anterior).
    (nueva,) = [r for r in reevaluadas if r.id_evaluacion_anterior is not None]
    assert reevaluadas[-1] == nueva
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.id_carga == reporte.id_carga
    assert nueva.referencias_cambiadas == (ReferenciaPrecio.PRECIO_MERCADO_HOY,)
    assert nueva.referencias.precio_mercado_hoy == D("99")
    assert Marca.COMPETENCIA_MAS_BARATA.value in _canal(nueva, Canal.AMAZON).marcas
    amazon, local = _canal(nueva, Canal.AMAZON), _canal(nueva, Canal.LOCAL)
    assert (amazon.nivel, amazon.unidades, amazon.ganancia_total) == (
        Nivel.RECOMENDABLE,
        3,
        D("134.19"),
    )
    assert (local.precio_venta, local.margen_neto) == (D("75.74"), D("34.99"))
    assert _pct(local.margen_neto_pct) == "112.0 %"
    assert (local.nivel, local.unidades, local.ganancia_total) == (
        Nivel.MUY_RECOMENDABLE,
        2,
        D("69.98"),
    )
    assert nueva.resultado is Resultado.NIVEL_ASIGNADO
    assert nueva.canal_elegido is Canal.AMAZON
    assert (nueva.nivel_aviso, nueva.canal_aviso) == (Nivel.MUY_RECOMENDABLE, Canal.LOCAL)
    assert nueva.ya_no_recomendado is False
    # La oportunidad sigue abierta, ahora con la reevaluación.
    abiertas = esc.repo.oportunidades_abiertas(instante=T1, id_producto=PRODUCTO)
    assert anterior.id not in {a.id for a in abiertas}
    assert nueva.id in {a.id for a in abiertas}


# --- B2 (b) -------------------------------------------------------------------------------


def _oferta_b2(esc: Escenario) -> ObservacionRegistrada:
    """B2: tienda física (no liquidación), 2 kg, $79.00 con tachado $199.00, "4 disponibles"
    hace 2 h, tienda a 7.75%."""
    return esc.obs(
        "79.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_momento(horas_antes=2),
        producto=_TALADRO,
        storeCode=SUCURSAL_PRUEBA,
        gtin="036000291469",
        weightKg="2",
        price={"current": "79.00", "was": "199.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 4},
        isClearance=False,
        purchaseMode="tienda",
        taxLocation="tienda_prueba",
    )


def _historial_b2(esc: Escenario) -> list[ObservacionRegistrada]:
    """Precio típico de la tienda $149 (8 observaciones en 6 días y 60 días de historial); la
    segunda cadena a $152 hoy (hace 6 h)."""
    propia = [
        esc.obs("149.00", comercio=TIENDA_PRUEBA, publicacion=PUB_OFERTA, momento=_momento(-d),
                producto=_TALADRO, storeCode=SUCURSAL_PRUEBA, purchaseMode="tienda")
        for d in (1, 2, 3, 4, 5, 6, 6, 60)
    ]  # fmt: skip
    otra = esc.obs("152.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA,
                   momento=_momento(horas_antes=6), producto=_TALADRO)  # fmt: skip
    return [*propia, otra]


def _fichas_b2(esc: Escenario) -> list[ObservacionRegistrada]:
    """Botón de compra $149 hoy (hace 2 h) y los 6 días anteriores; ranking 8,500 los 7 días
    que terminan hoy y 8,000 hace 30 días; 9 vendedores; 300 comprados; mínimo $139."""
    hoy = {"rankMain": 8500, "sellersNew": 9, "boughtLastMonth": 300}
    fichas = [esc.ficha(_TALADRO, "149.00", _momento(horas_antes=2), **hoy)]
    fichas += [
        esc.ficha(_TALADRO, "149.00", _momento(-d), rankMain=8500, sellersNew=9)
        for d in range(1, 7)
    ]
    fichas += [
        esc.ficha(_TALADRO, None, _momento(-d), rankMain=8000, sellersNew=9) for d in range(30, 37)
    ]
    fichas.append(esc.ficha(_TALADRO, "139.00", _momento(-20), sellersNew=9))
    return fichas


def _capturas_b2():
    comparables = tuple(
        leer_captura(
            "local_comparable",
            {
                "brand": _TALADRO["brand"],
                "model": _TALADRO["model"],
                "condition": "new",
                "askingPrice": precio,
                "currency": "USD",
                "city": "san_diego",
                "date": "2026-10-10",
                "sold": False,
            },
            zona=ZONA,
        )
        for precio in ("135", "139", "150")
    )
    estimado = leer_captura(
        "local_estimate",
        {
            "brand": _TALADRO["brand"],
            "model": _TALADRO["model"],
            "price": "129",
            "date": "2026-10-10",
        },
        zona=ZONA,
    )
    return comparables, estimado


@pytest.mark.scenario("B2 (b)")
def test_b2_b_vigilar_que_pierde_el_nivel_no_es_ya_no_recomendado():
    """REQ B2 (b): con B2 abierta en Vigilar (sin aviso), la ficha de Amazon con el botón en
    $105 (y el mínimo de 60 días en $105) → se reevalúa: real sigue en 47.0% (el habitual no
    incluye el día evaluado); Amazon comisión $15.75, costo de venta $29.75, neto −$9.87
    (−11.6%) → sin nivel; local $116.10, neto $21.48 (25.2%), castigo 50% × (116.10 − 105) =
    $5.55, ajustado $15.93 (18.7%) → sin nivel; sin ``MARGEN NEGATIVO`` → ``SIN_NIVEL``. La
    anterior estaba en Vigilar: **no** es "ya no recomendado"."""
    esc = Escenario()
    comparables, estimado = _capturas_b2()
    esc.capturas(TipoRegistro.LOCAL_COMPARABLE, *comparables, en=_momento(-1))
    esc.capturas(TipoRegistro.LOCAL_ESTIMATE, estimado, en=_momento(-1))
    anterior = esc.abrir(
        _oferta_b2(esc),
        _historial_b2(esc),
        _fichas_b2(esc),
        comparables=comparables,
        estimados=(estimado,),
    )
    assert anterior.resultado is Resultado.NIVEL_ASIGNADO
    assert (anterior.nivel_aviso, anterior.canal_elegido) == (Nivel.VIGILAR, Canal.LOCAL)
    assert _canal(anterior, Canal.LOCAL).castigo == D("0.00")
    hoy = {"rankMain": 8500, "sellersNew": 9, "boughtLastMonth": 300}
    ficha = esc.ficha(_TALADRO, "105.00", _momento(minutos=20), **hoy)

    (nueva,) = esc.reevaluar(ficha)

    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.referencias_cambiadas == (
        ReferenciaPrecio.PRECIO_MERCADO_HOY,
        ReferenciaPrecio.MINIMO_60_DIAS_AMAZON,
        ReferenciaPrecio.PRECIO_VENTA_AMAZON,
    )
    assert nueva.referencias.precio_habitual == D("149")
    assert nueva.referencias.minimo_60_dias_amazon == D("105")
    assert _pct(nueva.descuento_real) == "47.0 %"
    assert nueva.costo_compra == D("85.12")
    amazon = _canal(nueva, Canal.AMAZON)
    assert amazon.costo_venta == D("29.75")
    assert amazon.margen_neto == D("-9.87")
    assert _pct(amazon.margen_neto_pct) == "-11.6 %"
    assert amazon.nivel is None
    local = _canal(nueva, Canal.LOCAL)
    assert local.precio_venta == D("116.10")
    assert local.margen_neto == D("21.48")
    assert _pct(local.margen_neto_pct) == "25.2 %"
    assert local.castigo == D("5.55")
    assert local.margen_ajustado == D("15.93")
    assert _pct(local.margen_ajustado_pct) == "18.7 %"
    assert local.nivel is None
    assert nueva.motivos == ()  # sin MARGEN NEGATIVO
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is False
    assert recalcular(esc.repo, nueva.id).coincide is True


# --- DEC-265: la oferta del input_snapshot -------------------------------------------------


def test_dec_265_una_marca_restringida_reevaluada_da_el_mismo_resultado():
    """DEC-265: la oferta de la reevaluación es la del ``input_snapshot``, con su marca (sin
    columna en TAB-05). B1 con la marca restringida en Amazon (PAR-05): Amazon cerrado
    (``NO VENDIBLE EN AMAZON (POR AHORA)``), venta local Muy recomendable. Una ficha con el
    botón en $118 cambia el mercado hoy y el precio de venta esperado; la reevaluación sigue
    con Amazon cerrado y el mismo resultado. Control: la oferta leída de las columnas no trae
    la marca y Amazon no se cerraría."""
    esc = Escenario(CONFIG_RESTRINGIDA)
    anterior = _abrir_b1(esc)
    cerrado = _canal(anterior, Canal.AMAZON)
    assert cerrado.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in cerrado.causas_cerrado
    assert anterior.resultado is Resultado.NIVEL_ASIGNADO
    assert (anterior.canal_elegido, anterior.nivel_aviso) == (Canal.LOCAL, Nivel.MUY_RECOMENDABLE)
    hoy = {"rankMain": 6000, "sellersNew": 5, "boughtLastMonth": 200}
    ficha = esc.ficha(_SIERRA, "118.00", _momento(minutos=20), **hoy)

    (nueva,) = esc.reevaluar(ficha)

    assert nueva.entrada.oferta == anterior.entrada.oferta
    assert nueva.entrada.oferta.observacion.brand == _SIERRA["brand"]
    assert nueva.referencias_cambiadas == (
        ReferenciaPrecio.PRECIO_MERCADO_HOY,
        ReferenciaPrecio.PRECIO_VENTA_AMAZON,
    )
    amazon = _canal(nueva, Canal.AMAZON)
    assert (amazon.estado, amazon.causas_cerrado) == (cerrado.estado, cerrado.causas_cerrado)
    assert (nueva.resultado, nueva.canal_elegido, nueva.nivel_aviso) == (
        anterior.resultado,
        anterior.canal_elegido,
        anterior.nivel_aviso,
    )
    assert nueva.ya_no_recomendado is False

    # Control: con la oferta de las columnas (sin marca), Amazon no se cerraría por la marca.
    de_columnas = esc.repo.leer_observacion(anterior.id_observacion_oferta)
    assert de_columnas.observacion.brand is None
    control = motor.evaluar(dataclasses.replace(nueva.entrada, oferta=de_columnas))
    assert (
        CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON not in _canal(control, Canal.AMAZON).causas_cerrado
    )


# --- DEC-261: el orden del filtro del mercado hoy ------------------------------------------


def test_dec_261_un_agotado_reciente_saca_a_la_publicacion_y_reevalua():
    """DEC-261: de cada publicación se toma la observación más reciente dentro de 48 h y
    después se exige que esté disponible. Con B1 abierta en la situación de B9 (otra cadena a
    $99 hace 10 h), esa publicación aparece agotada hace 10 min → sale del mercado hoy, que
    vuelve a $119 → B1 se reevalúa con el resultado de B1 (Muy recomendable, Amazon)."""
    esc = Escenario()
    anterior = _abrir_b1(esc, _target_b9(esc))
    assert anterior.referencias.precio_mercado_hoy == D("99")
    assert (anterior.canal_elegido, anterior.nivel_aviso) == (Canal.AMAZON, Nivel.MUY_RECOMENDABLE)
    agotado = _target_b9(esc, momento=_momento(minutos=20), availability={"state": "out_of_stock"})

    (nueva,) = esc.reevaluar(agotado)

    assert nueva.referencias_cambiadas == (ReferenciaPrecio.PRECIO_MERCADO_HOY,)
    assert nueva.referencias.precio_mercado_hoy == D("119")
    assert _canal(nueva, Canal.AMAZON).nivel is Nivel.MUY_RECOMENDABLE
    assert (nueva.canal_elegido, nueva.nivel_aviso) == (Canal.AMAZON, Nivel.MUY_RECOMENDABLE)
    assert nueva.ya_no_recomendado is False


# --- Qué se reevalúa y qué no --------------------------------------------------------------


def test_sin_referencia_cambiada_no_hay_reevaluacion_ni_se_pide_un_id():
    """Una observación de otra cadena a $130 hoy no cambia ninguna referencia (el mercado hoy
    sigue en $119; el habitual excluye el día evaluado) → nada se reevalúa y ``nuevo_id`` no
    se llama."""
    esc = Escenario()
    _abrir_b1(esc)
    caro = esc.obs("130.00", comercio="tienda-b", publicacion=PUB_TERCERA,
                   momento=_momento(minutos=10), producto=_SIERRA)  # fmt: skip
    dados = len(esc.ids.dados)

    assert esc.reevaluar(caro) == ()
    assert len(esc.ids.dados) == dados


def test_la_publicacion_de_la_observacion_nueva_no_se_reevalua_por_esta_via():
    """design.md §10 punto 5: la publicación de la observación nueva recibe su propia
    evaluación; su oportunidad abierta no se reevalúa por la reevaluación."""
    esc = Escenario()
    anterior = _abrir_b1(esc)
    misma = esc.obs("29.00", comercio=TIENDA_PRUEBA, publicacion=PUB_OFERTA,
                    momento=_momento(minutos=10), producto=_SIERRA, storeCode=SUCURSAL_PRUEBA,
                    purchaseMode="tienda")  # fmt: skip
    esc.guardar(misma)

    assert reevaluar_por_observacion(esc.repo, misma.id, T1, esc.version, nuevo_id=esc.ids) == ()
    assert reevaluacion.oportunidades_a_reevaluar((anterior,), misma) == ()


def test_una_oportunidad_que_ya_uso_la_observacion_no_se_reevalua():
    """Si la evaluación abierta ya usó la observación (``observaciones_usadas``), sus
    referencias ya la contaban: no se reevalúa. B1 abierta a ``T1`` con la otra cadena a $99
    (hace 10 h) y después agotada (hace 10 min): ya vio el agotado. Control: con y sin el
    agotado el mercado hoy sí cambia, así que lo que evita la reevaluación es que ya lo usó."""
    esc = Escenario()
    target = _target_b9(esc)
    agotado = _target_b9(esc, momento=_momento(minutos=20), availability={"state": "out_of_stock"})
    anterior = esc.abrir(
        _oferta_b1(esc), [*_historial_b1(esc), target, agotado], _fichas_b1(esc), instante=T1
    )
    assert anterior.resultado is Resultado.NIVEL_ASIGNADO
    assert agotado.id in {u.id for u in anterior.observaciones_usadas}

    assert reevaluacion.oportunidades_a_reevaluar((anterior,), agotado) == ()
    assert reevaluar_por_observacion(esc.repo, agotado.id, T1, esc.version, nuevo_id=esc.ids) == ()
    assert reevaluacion.referencias_cambiadas(anterior.entrada, agotado.id) == (
        ReferenciaPrecio.PRECIO_MERCADO_HOY,
    )


# --- Mismo día: el habitual excluye el día evaluado -------------------------------------------


def _contexto_habitual(esc: Escenario, nueva: ObservacionRegistrada) -> ContextoEvaluacion:
    """Historial chico para que una observación más mueva la mediana: la segunda cadena a
    $100 y la tercera a $120, los días −1 a −3 (6 observaciones diarias → mediana $110)."""
    historial = [
        esc.obs("100.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA, momento=_momento(-d),
                producto=_SIERRA)
        for d in (1, 2, 3)
    ] + [
        esc.obs("120.00", comercio="tienda-b", publicacion=PUB_TERCERA, momento=_momento(-d),
                producto=_SIERRA)
        for d in (1, 2, 3)
    ]  # fmt: skip
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=1),
        instante=T0,
        configuracion=CONFIG,
        id_version_configuracion=1,
        oferta=_oferta_b1(esc),
        historial=(*historial, nueva),
    )


def test_una_observacion_del_mismo_dia_no_cambia_el_habitual():
    """design.md §3 y DEC-224 b: el precio habitual usa los 60 días anteriores **sin** el día
    evaluado. Una observación de hoy a $130 (otra publicación) no cambia el habitual ($110) ni
    el mercado hoy ($100): no cambia ninguna referencia. Control: la misma observación hace 4
    días (fuera de las 48 h del mercado hoy) sí mueve la mediana a $120."""
    esc = Escenario()
    hoy = esc.obs("130.00", comercio="tienda-b", publicacion=UUID(int=0x2298),
                  momento=_momento(horas_antes=1), producto=_SIERRA)  # fmt: skip
    contexto = _contexto_habitual(esc, hoy)
    assert reevaluacion.referencias_cambiadas(contexto, hoy.id) == ()

    antes = esc.obs("130.00", comercio="tienda-b", publicacion=UUID(int=0x2298),
                    momento=_momento(-4), producto=_SIERRA)  # fmt: skip
    contexto = _contexto_habitual(esc, antes)
    assert reevaluacion.referencias_cambiadas(contexto, antes.id) == (
        ReferenciaPrecio.PRECIO_HABITUAL,
    )


def test_una_observacion_que_no_esta_en_el_contexto_no_cambia_nada():
    esc = Escenario()
    hoy = esc.obs("130.00", comercio="tienda-b", publicacion=UUID(int=0x2298),
                  momento=_momento(-4), producto=_SIERRA)  # fmt: skip
    contexto = _contexto_habitual(esc, hoy)
    assert reevaluacion.referencias_cambiadas(contexto, UUID(int=0xFFFF)) == ()


# --- Ya no recomendado (PAR-13) ------------------------------------------------------------


def _b1_registrado() -> Any:
    esc = Escenario()
    return _abrir_b1(esc)


def test_ya_no_recomendado_segun_el_tipo_de_aviso_de_par_13():
    """REQ §3.2.5: con aviso = nivel del aviso con aviso inmediato o de resumen (PAR-13). De
    Muy recomendable a Vigilar (solo tablero) o a sin nivel → "ya no recomendado"; de Muy
    recomendable a Recomendable (resumen), no. Vigilar que pierde el nivel, no."""
    b1 = _b1_registrado()
    vigilar = dataclasses.replace(b1, nivel_aviso=Nivel.VIGILAR)
    recomendable = dataclasses.replace(b1, nivel_aviso=Nivel.RECOMENDABLE)
    assert reevaluacion.tiene_aviso(b1) is True
    assert reevaluacion.tiene_aviso(recomendable) is True
    assert reevaluacion.tiene_aviso(vigilar) is False
    assert reevaluacion.ya_no_recomendado(b1, vigilar) is True
    assert reevaluacion.ya_no_recomendado(b1, recomendable) is False
    assert reevaluacion.ya_no_recomendado(recomendable, vigilar) is True
    assert reevaluacion.ya_no_recomendado(vigilar, vigilar) is False
    assert reevaluacion.ya_no_recomendado(b1, b1) is False


def test_el_tipo_de_aviso_sale_de_la_configuracion_de_cada_registro():
    """PAR-13 no se fija en el código: con Recomendable configurado solo para el tablero, una
    anterior en Recomendable no tenía aviso y no sale "ya no recomendado"."""
    viejo = (
        "    RECOMENDABLE: {min_real_discount_pct: 50, min_adjusted_margin_pct: 30, "
        "alert: digest}\n"
    )
    config = _config((viejo, viejo.replace("digest", "dashboard")))
    esc = Escenario(config)
    b1 = _abrir_b1(esc)
    recomendable = dataclasses.replace(b1, nivel_aviso=Nivel.RECOMENDABLE)
    assert reevaluacion.tiene_aviso(recomendable) is False
    assert reevaluacion.tiene_aviso(b1) is True


# --- DEC-284: las observaciones guardadas sin evaluación -----------------------------------


def _renglon(n: int, extraido: dt.datetime) -> dict[str, Any]:
    return {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": TIENDA_PRUEBA,
        "productUrl": f"https://www.{DOMINIO_PRUEBA}/p/t22-{n}",
        "title": f"Producto sintético T22 {n}",
        "brand": "MARCA-T22",
        "model": f"T22-{n}",
        "category": "tools",
        "price": {"current": f"{40 + n}.00", "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock"},
        "purchaseMode": "envio",
        "extractedAt": extraido.isoformat(),
        "blocked": False,
    }


class _FallaEn:
    """``motor.evaluar`` que falla en la llamada número ``k`` (1 = la primera)."""

    def __init__(self, k: int, original) -> None:
        self.k, self.original, self.llamadas = k, original, 0

    def __call__(self, contexto):
        self.llamadas += 1
        if self.llamadas == self.k:
            raise RuntimeError("falla sintética del motor")
        return self.original(contexto)


def test_dec_284_la_reevaluacion_evalua_las_observaciones_que_quedaron_sin_evaluacion(monkeypatch):
    """DEC-284: la evaluación de una carga falla en la observación k = 2 de 4 → la 1 queda
    evaluada y la 2, 3 y 4 guardadas sin evaluación. Volver a cargar el archivo no las evalúa
    como nuevas (son duplicados), pero la reevaluación de esa carga sí, en orden de
    ``observed_at``; la 1 no se vuelve a evaluar. Una tercera carga ya no evalúa nada."""
    esc = Escenario()
    renglones = [_renglon(n, _momento(horas_antes=5 - n)) for n in range(1, 5)]
    contenido = b"".join(json.dumps(r).encode("utf-8") + b"\n" for r in renglones)
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEn(2, original))

    with pytest.raises(RuntimeError):
        cargar("dec284.jsonl", contenido, esc.repo, esc.version, T0, nuevo_id=esc.ids)

    monkeypatch.setattr(motor, "evaluar", original)
    pendientes = esc.repo.observaciones_sin_evaluacion(instante=T0)
    assert [p.observacion.title for p in pendientes] == [
        "Producto sintético T22 2",
        "Producto sintético T22 3",
        "Producto sintético T22 4",
    ]
    # La evaluación de la 1 sí quedó guardada.
    evaluadas_antes = _evaluaciones_guardadas(esc)
    assert len(evaluadas_antes) == 1

    otra = cargar("dec284.jsonl", contenido, esc.repo, esc.version, T1, nuevo_id=esc.ids)

    assert (otra.cargados, otra.duplicados, otra.evaluaciones) == (0, 4, ())
    registros = [esc.repo.leer_evaluacion(i) for i in otra.reevaluaciones]
    assert [r.id_observacion_oferta for r in registros] == [p.id for p in pendientes]
    assert all(r.evaluado_en == T1 and r.id_carga == otra.id_carga for r in registros)
    assert all(r.id_evaluacion_anterior is None for r in registros)
    assert esc.repo.observaciones_sin_evaluacion(instante=T1) == ()
    # La 1 conserva su única evaluación.
    ofertas = [r.id_observacion_oferta for r in _evaluaciones_guardadas(esc)]
    assert len(ofertas) == 4 and len(set(ofertas)) == 4

    tercera = cargar("dec284.jsonl", contenido, esc.repo, esc.version, T1, nuevo_id=esc.ids)
    assert tercera.reevaluaciones == ()


def _evaluaciones_guardadas(esc: Escenario):
    return [
        r
        for r in (esc.repo.leer_evaluacion(i) for i in esc.ids.dados)
        if r is not None and hasattr(r, "id_observacion_oferta")
    ]


def test_dec_284_una_observacion_ya_evaluada_no_se_vuelve_a_evaluar_por_esta_via():
    """DEC-284: con todas las observaciones evaluadas, la reevaluación no evalúa ninguna otra
    vez, aunque se llame sin observaciones nuevas; una ficha de Amazon nunca cuenta como
    pendiente (DEC-203)."""
    esc = Escenario()
    anterior = _abrir_b1(esc)
    # Las observaciones del historial de B1 no tienen evaluación propia: son pendientes.
    pendientes = esc.repo.observaciones_sin_evaluacion(instante=T0)
    assert anterior.id_observacion_oferta not in {p.id for p in pendientes}
    assert all(not p.observacion.es_ficha_amazon for p in pendientes)
    assert {p.id_publicacion for p in pendientes} == {PUB_OTRA}

    primera = reevaluar_carga(esc.repo, [], T1, esc.version, nuevo_id=esc.ids)
    assert [r.id_observacion_oferta for r in primera] == [p.id for p in pendientes]

    assert reevaluar_carga(esc.repo, [], T1, esc.version, nuevo_id=esc.ids) == ()
    assert esc.repo.observaciones_sin_evaluacion(instante=T1) == ()


# --- Repositorio: observaciones_sin_evaluacion (memoria y PostgreSQL) -----------------------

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


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def repo_vacio(request):
    if request.param == "memoria":
        yield RepositorioMemoria()
        return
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


def test_observaciones_sin_evaluacion_a_un_instante(repo_vacio):
    """Contrato de ``observaciones_sin_evaluacion`` (DEC-284): de un origen de compra (sin
    fichas de Amazon), con ``observed_at ≤ instante``, sin ninguna evaluación guardada, en
    orden de ``observed_at`` e id."""
    esc = Escenario(repo=repo_vacio)
    anterior = _abrir_b1(esc)
    tarde = esc.obs("124.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA,
                    momento=T1 + dt.timedelta(hours=1), producto=_SIERRA)  # fmt: skip
    esc.guardar(tarde)
    walmart = [
        r.id for r in esc.repo.observaciones_del_producto(PRODUCTO, instante=T0)
        if r.id_publicacion == PUB_OTRA
    ]  # fmt: skip

    pendientes = esc.repo.observaciones_sin_evaluacion(instante=T1)

    assert [p.id for p in pendientes] == walmart
    assert anterior.id_observacion_oferta not in {p.id for p in pendientes}
    assert tarde.id not in {p.id for p in pendientes}
    assert tarde.id in {
        p.id for p in esc.repo.observaciones_sin_evaluacion(instante=tarde.observacion.extracted_at)
    }
    with pytest.raises(TypeError):
        esc.repo.observaciones_sin_evaluacion(instante=dt.datetime(2026, 10, 14, 13))  # noqa: DTZ001


def test_b9_b_contra_postgres(repo_vacio):
    """B9 (b) con el mismo resultado sobre ``RepositorioPostgres`` (TAB-12 a un instante)."""
    esc = Escenario(repo=repo_vacio)
    anterior = _abrir_b1(esc)
    (nueva,) = esc.reevaluar(_ficha_b9_b(esc))
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.resultado is Resultado.SIN_NIVEL and nueva.ya_no_recomendado is True
    leida = esc.repo.leer_evaluacion(nueva.id)
    assert leida.ya_no_recomendado is True
    assert leida.referencias_cambiadas == nueva.referencias_cambiadas
    assert esc.repo.oportunidades_abiertas(instante=T1, id_producto=PRODUCTO) == ()


# --- Tipos estrictos, errores sin valores, reproducible ------------------------------------


def test_reevaluar_errores_de_entrada():
    esc = Escenario()
    anterior = _abrir_b1(esc)
    ficha = _ficha_b9_b(esc)
    esc.guardar(ficha)
    contexto = ensamblador.armar_contexto(
        esc.repo, anterior.id_observacion_oferta, T1, esc.version, id_evaluacion=UUID(int=7)
    )
    cambiadas = (ReferenciaPrecio.PRECIO_MERCADO_HOY,)
    snapshot = dataclasses.replace(contexto, oferta=anterior.entrada.oferta)

    with pytest.raises(ValueError, match="DEC-265"):
        reevaluacion.reevaluar(anterior, contexto, cambiadas)  # oferta de las columnas
    with pytest.raises(ValueError, match="sin referencias cambiadas"):
        reevaluacion.reevaluar(anterior, snapshot, ())
    with pytest.raises(ValueError, match="id de evaluación nuevo"):
        reevaluacion.reevaluar(
            anterior, dataclasses.replace(snapshot, id_evaluacion=anterior.id), cambiadas
        )
    with pytest.raises(TypeError):
        reevaluacion.reevaluar(anterior, snapshot, ("precio_mercado_hoy",))
    with pytest.raises(TypeError):
        reevaluacion.reevaluar(anterior.a_json(), snapshot, cambiadas)
    with pytest.raises(ValueError, match="NIVEL_ASIGNADO"):
        sin_nivel = reevaluacion.reevaluar(anterior, snapshot, cambiadas)
        reevaluacion.reevaluar(
            sin_nivel, dataclasses.replace(snapshot, id_evaluacion=UUID(int=8)), cambiadas
        )
    with pytest.raises(TypeError):
        reevaluacion.referencias_cambiadas(snapshot, str(ficha.id))
    with pytest.raises(TypeError):
        reevaluacion.referencias_cambiadas(snapshot.a_json(), ficha.id)
    with pytest.raises(TypeError):
        reevaluacion.oportunidades_a_reevaluar((anterior.a_json(),), ficha)
    with pytest.raises(TypeError):
        reevaluacion.tiene_aviso(None)
    with pytest.raises(TypeError, match="desfase"):
        reevaluar_carga(esc.repo, [], dt.datetime(2026, 10, 14, 13), esc.version)  # noqa: DTZ001
    with pytest.raises(ensamblador.EvaluacionNoEncontrada):
        reevaluar_por_observacion(esc.repo, UUID(int=0xDEAD), T1, esc.version)


def test_los_mensajes_de_error_no_llevan_valores():
    esc = Escenario()
    anterior = _abrir_b1(esc)
    contexto = ensamblador.armar_contexto(
        esc.repo, anterior.id_observacion_oferta, T1, esc.version, id_evaluacion=UUID(int=7)
    )
    with pytest.raises(ValueError) as error:
        reevaluacion.reevaluar(anterior, contexto, (ReferenciaPrecio.PRECIO_MERCADO_HOY,))
    mensaje = str(error.value)
    for valor in ("29.00", "MarcaP", "SC-1", str(anterior.id), DOMINIO_PRUEBA):
        assert valor not in mensaje


def test_reproducible_sin_reloj():
    """Dos veces el mismo escenario con los mismos ids da el mismo registro, byte a byte."""

    def una_vez() -> str:
        esc = Escenario()
        _abrir_b1(esc)
        (nueva,) = esc.reevaluar(_ficha_b9_b(esc))
        return nueva.a_json()

    assert una_vez() == una_vez()


def test_sin_float_en_la_reevaluacion():
    esc = Escenario()
    _abrir_b1(esc)
    (nueva,) = esc.reevaluar(_ficha_b9_b(esc))
    for canal in nueva.canales:
        for campo in dataclasses.fields(canal):
            valor = getattr(canal, campo.name)
            assert not isinstance(valor, float), campo.name


def test_oportunidades_a_reevaluar_solo_abiertas_del_mismo_producto():
    """Solo una oportunidad abierta (``NIVEL_ASIGNADO``) del producto de la observación nueva
    se reevalúa; una observación sin sus ids no es una observación guardada."""
    esc = Escenario()
    anterior = _abrir_b1(esc)
    ficha = _ficha_b9_b(esc)
    assert reevaluacion.oportunidades_a_reevaluar((anterior,), ficha) == (anterior,)
    otro_producto = dataclasses.replace(ficha, id_producto=UUID(int=0xBEEF))
    assert reevaluacion.oportunidades_a_reevaluar((anterior,), otro_producto) == ()
    (sin_nivel,) = esc.reevaluar(ficha)
    assert reevaluacion.oportunidades_a_reevaluar((sin_nivel,), ficha) == ()
    with pytest.raises(ValueError, match="sus ids"):
        reevaluacion.oportunidades_a_reevaluar((anterior,), dataclasses.replace(ficha, id=None))
    with pytest.raises(TypeError):
        reevaluacion.oportunidades_a_reevaluar((anterior,), ficha.observacion)
