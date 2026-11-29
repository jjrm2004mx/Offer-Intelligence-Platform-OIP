"""Pruebas independientes de oip-tester para T26 (DEC-290: la oferta se lee completa en la
carga; CMP-21, CMP-04 lectura, CTR-06, RNF-3).

Escritas desde REQ-2026-0001 v2.9 (§3.2 pasos 2 y 7, §3.2.1, §3.2.3, §3.2.5, §6 "Listas",
S-07, S-09, S-21; B1, B4, B9 b, B18), RN-006 (restricciones en tres niveles: categoría, marca y
producto), RN-013 (el producto se identifica por código de barras o por marca + modelo),
design.md §10 puntos 5 y 7 y DEC-265, DEC-284 y DEC-290. Los valores esperados se copian del
REQ.

Fixture propio, sintético y distinto del de T22: una lijadora (marca ``MarcaLijaT26T``, GTIN-12
con dígito verificador válido) con los datos de B1, cargada **por archivo** con ``cargar``
(CMP-08) o ``oip cargar`` (CLI) sobre ``RepositorioMemoria``. Comercios ``tienda-prueba`` y
``tienda-prueba-2`` de example.com; el dominio de la ficha de Amazon y el de la plataforma de
particulares se leen de la configuración (PAR-02, PAR-09), no se escriben aquí. Ninguna prueba
abre una URL; el instante es explícito (zona de PAR-01); los ids son deterministas.
"""

from __future__ import annotations

import datetime as dt
import io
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
from oip.catalogos import Canal, CausaCanalCerrado, EstadoCanal, Motivo, Nivel, Resultado
from oip.configuracion import cargar_configuracion_texto
from oip.dinero import formatear_porcentaje
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import motor
from oip.evaluacion.contexto import ContextoEvaluacion
from oip.persistencia.ensamblador import recalcular
from oip.persistencia.repositorios import RepositorioMemoria

D = Decimal
TIJUANA = ZoneInfo("America/Tijuana")
T0 = dt.datetime(2026, 10, 6, 11, 0, tzinfo=TIJUANA)
T1 = T0 + dt.timedelta(minutes=30)
CONFIG_EN = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)

LIJA = {"title": "Lijadora sintetica T26T", "brand": "MarcaLijaT26T", "model": "LJ-T26T"}
#: GTIN-12 sintéticos con dígito verificador válido; ``GTIN_A`` < ``GTIN_B`` como GTIN-14.
GTIN_A = "072640001266"
GTIN_B = "088123004563"
GTIN_A14 = GTIN_A.zfill(14)
GTIN_B14 = GTIN_B.zfill(14)
#: Otro artículo comercial (indicador 1 delante del GTIN-13): no es el mismo producto.
GTIN_A_CAJA = "1" + GTIN_A.zfill(13)


def _config(**listas: str):
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    for clave, valor in listas.items():
        viejo = f"  {clave}: []\n"
        assert texto.count(viejo) == 1, clave
        texto = texto.replace(viejo, f"  {clave}: [{valor}]\n")
    return cargar_configuracion_texto(texto, origen="t26-tester")


PARAMS = _config().contenido
FICHA = next(c for c, r in PARAMS.retailers.items() if r.amazon_listing)
DOMINIO_FICHA = PARAMS.retailers[FICHA].domains[0]
PLATAFORMA, _PLAT = next(iter(PARAMS.private_sellers.platforms.items()))
DOMINIO_PLATAFORMA = _PLAT.domains[0]
PREFIJO_PLATAFORMA = _PLAT.path_prefix or ""
CIUDAD = next(iter(PARAMS.private_sellers.cities))


class _Ids:
    def __init__(self) -> None:
        self.n = 0x7260_0000

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=self.n)


def _jsonl(*renglones: dict[str, Any]) -> bytes:
    return b"".join(json.dumps(r, ensure_ascii=False).encode("utf-8") + b"\n" for r in renglones)


def _hace(dias: float = 0, horas: float = 0, base: dt.datetime = T0) -> str:
    return (base - dt.timedelta(days=dias, hours=horas)).isoformat()


def _obs(comercio, url, precio, extraido, gtin=GTIN_A, producto=LIJA, **cambios):
    datos: dict[str, Any] = {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": comercio,
        "productUrl": url,
        **producto,
        "category": "tools",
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


def _otra_cadena(precio, extraido, gtin=GTIN_A, **cambios):
    url = f"https://{DOMINIO_PRUEBA_2}/item/{LIJA['model']}"
    return _obs(TIENDA_PRUEBA_2, url, precio, extraido, gtin, **cambios)


def _ficha(buy_box, extraido, **listing):
    url = f"https://www.{DOMINIO_FICHA}/dp/{LIJA['model']}"
    return _obs(
        FICHA, url, buy_box or "999.00", extraido, amazonListing={"buyBoxPrice": buy_box, **listing}
    )


def _historial() -> list[dict[str, Any]]:
    """El "Dado" de B1 sin la oferta: habitual $119 = mediana de 109 (Amazon, día −25) y cinco
    observaciones de la otra cadena a $119 (días −50 a −10; 6 observaciones en 6 días); hoy
    Amazon $119 (hace 2 h) y la otra cadena $124 (hace 8 h) → mercado hoy $119; mínimo de 60
    días en Amazon $109; ranking 6,000 hoy y hace 30 días; 5 vendedores; 200 comprados."""
    renglones = [_otra_cadena("119.00", _hace(d)) for d in (50, 40, 30, 20, 10)]
    renglones.append(_otra_cadena("124.00", _hace(horas=8)))
    renglones.append(_ficha("109.00", _hace(25), sellersNew=5))
    renglones.append(_ficha(None, _hace(30), rankMain=6000, sellersNew=5))
    renglones.append(
        _ficha("119.00", _hace(horas=2), rankMain=6000, sellersNew=5, boughtLastMonth=200)
    )
    return renglones


def _oferta(gtin=GTIN_A, **cambios):
    """B1: sucursal, liquidación, herramientas, 4 kg, código confirmado, vendida por el
    comercio, $29.00 con tachado $129.00, "3 disponibles" hace 2 h, tienda a 7.75%."""
    return _obs(
        TIENDA_PRUEBA,
        f"https://www.{DOMINIO_PRUEBA}/p/{LIJA['model']}",
        "29.00",
        _hace(horas=2),
        gtin,
        storeCode=SUCURSAL_PRUEBA,
        weightKg="4",
        price={"current": "29.00", "was": "129.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 3},
        isClearance=True,
        purchaseMode="tienda",
        taxLocation="tienda_prueba",
        **cambios,
    )


def _ficha_60():
    """B9 (b): la ficha de Amazon con el botón y el mínimo de 60 días en $60."""
    return _ficha("60.00", _hace(horas=-0.25), rankMain=6000, sellersNew=5, boughtLastMonth=200)


class _Carga:
    def __init__(self, **listas: str) -> None:
        self.repo = RepositorioMemoria()
        self.version, _ = self.repo.guardar_version_configuracion(
            _config(**listas), cargada_en=CONFIG_EN
        )
        self.ids = _Ids()

    def cargar(self, *renglones, en=T0):
        return cargar(
            "t26.jsonl", _jsonl(*renglones), self.repo, self.version, en, nuevo_id=self.ids
        )

    def id_obs(self, renglon) -> UUID:
        datos = {k: v for k, v in renglon.items() if k != "recordType"}
        encontrado = self.repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))
        assert encontrado is not None
        return encontrado

    def de(self, ids, renglon):
        objetivo = self.id_obs(renglon)
        (registro,) = [
            r for r in map(self.repo.leer_evaluacion, ids) if r.id_observacion_oferta == objetivo
        ]
        return registro

    def b1(self, oferta=None, historial=None):
        oferta = _oferta() if oferta is None else oferta
        historial = _historial() if historial is None else historial
        reporte = self.cargar(*historial, oferta)
        assert reporte.rechazados == 0
        return self.de(reporte.evaluaciones, oferta)


def _canal(registro, canal):
    (encontrado,) = [c for c in registro.canales if c.canal is canal]
    return encontrado


def _pct(valor) -> str:
    assert isinstance(valor, Decimal)
    return formatear_porcentaje(valor)


def _afirmar_local_b1(registro) -> None:
    """REQ B1, venta local: 119 × 85% × 90% = $91.04; neto $50.29 (160.9%); 2 unidades;
    Muy recomendable; total $100.58. Compra $31.25."""
    assert registro.costo_compra == D("31.25")
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert (local.precio_venta, local.margen_neto, local.unidades) == (D("91.04"), D("50.29"), 2)
    assert _pct(local.margen_neto_pct) == "160.9 %"
    assert (local.nivel, local.ganancia_total) == (Nivel.MUY_RECOMENDABLE, D("100.58"))


def _afirmar_b1(registro) -> None:
    """REQ B1: real 75.6%; Amazon neto $53.90, ajustado $44.73 (143.1%), 3 unidades, Muy
    recomendable, total $134.19; local $100.58; Amazon (25.0%)."""
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.referencias.precio_habitual == D("119")
    assert registro.referencias.precio_mercado_hoy == D("119")
    assert registro.referencias.minimo_60_dias_amazon == D("109")
    assert _pct(registro.descuento_real) == "75.6 %"
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert (amazon.margen_neto, amazon.margen_ajustado) == (D("53.90"), D("44.73"))
    assert _pct(amazon.margen_ajustado_pct) == "143.1 %"
    assert (amazon.unidades, amazon.nivel, amazon.ganancia_total) == (
        3,
        Nivel.MUY_RECOMENDABLE,
        D("134.19"),
    )
    _afirmar_local_b1(registro)
    assert (registro.canal_elegido, registro.nivel_aviso) == (Canal.AMAZON, Nivel.MUY_RECOMENDABLE)


def _afirmar_restringido(registro) -> None:
    """REQ §3.2 paso 7, §3.2.1 y S-09 (como B4): Amazon cerrado con ``NO VENDIBLE EN AMAZON
    (POR AHORA)``, sin nivel ni unidades (solo el neto informativo); se evalúa la venta local:
    los números de B1 → ``NIVEL_ASIGNADO`` Muy recomendable, venta local."""
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in amazon.causas_cerrado
    assert (amazon.nivel, amazon.unidades, amazon.ganancia_total) == (None, None, None)
    _afirmar_local_b1(registro)
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert (registro.canal_elegido, registro.nivel_aviso) == (Canal.LOCAL, Nivel.MUY_RECOMENDABLE)


def _oferta_del_snapshot(registro) -> dict[str, Any]:
    return json.loads(registro.entrada.a_json())["oferta"]["observacion"]


# =========================================================================================
# Control del fixture y oferta completa (DEC-290; CTR-06; RNF-3)
# =========================================================================================


@pytest.mark.scenario("B1")
def test_b1_por_archivo_sin_listas_y_snapshot_con_marca_modelo_y_gtin():
    """Sin listas, mi B1 por archivo da los números del REQ; el ``input_snapshot`` lleva la
    marca y el modelo del producto y el GTIN como GTIN-14; ``content`` ausente (sin columna);
    ida y vuelta del contexto y ``recalcular`` coinciden (RNF-3)."""
    c = _Carga()
    registro = c.b1()
    _afirmar_b1(registro)
    oferta = _oferta_del_snapshot(registro)
    assert (oferta["brand"], oferta["model"], oferta["gtin"]) == (
        LIJA["brand"],
        LIJA["model"],
        GTIN_A14,
    )
    assert oferta.get("content") is None
    assert ContextoEvaluacion.desde_json(registro.entrada.a_json()) == registro.entrada
    assert recalcular(c.repo, registro.id).coincide is True


# =========================================================================================
# Restringidos en Amazon (S-09): marca, producto por GTIN y por marca + modelo
# =========================================================================================


@pytest.mark.parametrize(
    "listas",
    [
        pytest.param({"amazon_restricted_brands": LIJA["brand"]}, id="marca"),
        pytest.param(
            {"amazon_restricted_brands": f"'  {LIJA['brand'].lower()} '"}, id="marca-normalizada"
        ),
        pytest.param({"amazon_restricted_products": f"{{gtin: '{GTIN_A}'}}"}, id="gtin-12"),
        pytest.param(
            {"amazon_restricted_products": f"{{gtin: '{GTIN_A.zfill(13)}'}}"}, id="gtin-13"
        ),
        pytest.param({"amazon_restricted_products": f"{{gtin: '{GTIN_A14}'}}"}, id="gtin-14"),
        pytest.param(
            {
                "amazon_restricted_products": (
                    f"{{brand: {LIJA['brand'].upper()}, model: {LIJA['model'].lower()}}}"
                )
            },
            id="marca-y-modelo",
        ),
    ],
)
@pytest.mark.scenario("B4")
def test_restringido_en_amazon_por_archivo_cierra_amazon(listas):
    """S-09: marca o producto en la tabla de restricciones → no vendible; RN-006: se evalúa la
    venta local. Por archivo, con mi fixture; recalcular coincide."""
    c = _Carga(**listas)
    registro = c.b1()
    _afirmar_restringido(registro)
    assert recalcular(c.repo, registro.id).coincide is True


@pytest.mark.parametrize(
    "listas",
    [
        pytest.param({"amazon_restricted_brands": "OtraMarcaT26T"}, id="otra-marca"),
        pytest.param({"amazon_restricted_products": f"{{gtin: '{GTIN_B}'}}"}, id="otro-gtin"),
        pytest.param(
            {"amazon_restricted_products": f"{{gtin: '{GTIN_A_CAJA}'}}"},
            id="gtin-14-con-indicador-1",
        ),
        pytest.param(
            {"amazon_restricted_products": f"{{brand: {LIJA['brand']}, model: LJ-OTRO}}"},
            id="misma-marca-otro-modelo",
        ),
        pytest.param(
            {"amazon_restricted_products": f"{{brand: OtraMarcaT26T, model: {LIJA['model']}}}"},
            id="mismo-modelo-otra-marca",
        ),
    ],
)
def test_lista_de_otro_producto_no_cierra_amazon(listas):
    """Falsos positivos: otra marca, otro GTIN, un GTIN-14 con indicador 1 (otro artículo
    comercial, no el mismo con ceros a la izquierda) o un modelo/marca distintos no tocan B1."""
    c = _Carga(**listas)
    _afirmar_b1(c.b1())


@pytest.mark.scenario("B4")
def test_oip_cargar_por_la_cli_cierra_amazon_por_gtin(tmp_path):
    """``oip cargar`` (CLI) con ``--instante``: la oportunidad abierta queda en venta local con
    Amazon cerrado por el producto restringido (GTIN-12 en la lista)."""
    c = _Carga(amazon_restricted_products=f"{{gtin: '{GTIN_A}'}}")
    archivo = tmp_path / "b1.jsonl"
    archivo.write_bytes(_jsonl(*_historial(), _oferta()))
    salida, errores = io.StringIO(), io.StringIO()
    codigo = cli.main(
        ["cargar", str(archivo), "--instante", T0.isoformat()],
        repositorio=lambda: c.repo,
        reloj=lambda: (_ for _ in ()).throw(AssertionError("no debe leer el reloj")),
        salida=salida,
        errores=errores,
    )
    assert codigo == 0, errores.getvalue()
    (abierta,) = c.repo.oportunidades_abiertas(instante=T0)
    _afirmar_restringido(abierta)
    assert _oferta_del_snapshot(abierta)["gtin"] == GTIN_A14


# =========================================================================================
# Material peligroso (S-07): marca informativa, no cierra
# =========================================================================================


@pytest.mark.parametrize(
    "listas",
    [
        pytest.param({"hazmat_brands": LIJA["brand"]}, id="marca"),
        pytest.param({"hazmat_products": f"{{gtin: '{GTIN_A.zfill(13)}'}}"}, id="producto-gtin"),
        pytest.param(
            {"hazmat_products": f"{{brand: {LIJA['brand']}, model: {LIJA['model']}}}"},
            id="producto-marca-y-modelo",
        ),
    ],
)
@pytest.mark.scenario("B1")
def test_material_peligroso_por_archivo_marca_sin_cerrar(listas):
    """S-07: ``MATERIAL PELIGROSO`` solo, no cierra Amazon: B1 sigue Muy recomendable, Amazon,
    con la marca en el canal Amazon."""
    c = _Carga(**listas)
    registro = c.b1()
    assert "MATERIAL PELIGROSO" in _canal(registro, Canal.AMAZON).marcas
    _afirmar_b1(registro)
    assert recalcular(c.repo, registro.id).coincide is True


# =========================================================================================
# Riesgo de procedencia (RN-015, S-21) de un particular
# =========================================================================================


def _particular(gtin: str | None = None) -> dict[str, Any]:
    """Publicación sintética de un particular (como B18) en una categoría sin riesgo propio
    (``home_lighting``): el riesgo solo puede venir de la lista por marca o producto."""
    datos: dict[str, Any] = {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": "particular",
        "productUrl": f"https://{DOMINIO_PLATAFORMA}{PREFIJO_PLATAFORMA}/item/t26-sintetico",
        "brand": "MarcaLuzT26T",
        "model": "LZ-T26T",
        "category": "home_lighting",
        "price": {"current": "70.00", "currency": "USD"},
        "seller": "particular",
        "condition": "used",
        "availability": {"state": "listed"},
        "purchaseMode": "particular",
        "pickupLocation": CIUDAD,
        "extractedAt": _hace(horas=1),
        "blocked": False,
    }
    if gtin is not None:
        datos["gtin"] = gtin
    return datos


@pytest.mark.parametrize(
    ("listas", "gtin", "esperados"),
    [
        pytest.param({}, None, (Motivo.PARTICULAR,), id="sin-lista"),
        pytest.param(
            {"provenance_risk_brands": "marcaluzt26t"},
            None,
            (Motivo.PARTICULAR, Motivo.RIESGO_DE_PROCEDENCIA),
            id="marca",
        ),
        pytest.param(
            {"provenance_risk_products": "{brand: MarcaLuzT26T, model: LZ-T26T}"},
            None,
            (Motivo.PARTICULAR, Motivo.RIESGO_DE_PROCEDENCIA),
            id="marca-y-modelo",
        ),
        pytest.param(
            {"provenance_risk_products": f"{{gtin: '{GTIN_B}'}}"},
            GTIN_B,
            (Motivo.PARTICULAR, Motivo.RIESGO_DE_PROCEDENCIA),
            id="gtin",
        ),
    ],
)
@pytest.mark.scenario("B18")
def test_riesgo_de_procedencia_de_particular_por_archivo(listas, gtin, esperados):
    """REQ §3.2.3 y S-21: de particular, una marca o producto propenso a falsificación o robo
    lleva ``RIESGO DE PROCEDENCIA`` además de ``PARTICULAR`` → ``REVISION_MANUAL``."""
    c = _Carga(**listas)
    oferta = _particular(gtin)
    reporte = c.cargar(oferta)
    assert reporte.rechazados == 0
    registro = c.de(reporte.evaluaciones, oferta)
    de_particular = (Motivo.PARTICULAR, Motivo.RIESGO_DE_PROCEDENCIA)
    assert tuple(m for m in registro.motivos if m in de_particular) == esperados
    assert registro.resultado is Resultado.REVISION_MANUAL
    snap = _oferta_del_snapshot(registro)
    assert (snap["brand"], snap["model"], snap.get("gtin")) == (
        "MarcaLuzT26T",
        "LZ-T26T",
        None if gtin is None else gtin.zfill(14),
    )
    assert recalcular(c.repo, registro.id).coincide is True


# =========================================================================================
# DEC-284 (pendiente) y reevaluación (DEC-265, §3.2.5)
# =========================================================================================


class _FallaEnLaOferta:
    """``motor.evaluar`` que falla la primera vez que evalúa la oferta de B1 (sucursal)."""

    def __init__(self, original) -> None:
        self.original, self.fallo = original, False

    def __call__(self, contexto):
        tienda = contexto.oferta.observacion.store_code
        if tienda == SUCURSAL_PRUEBA and not self.fallo:
            self.fallo = True
            raise RuntimeError("falla sintética del motor")
        return self.original(contexto)


@pytest.mark.scenario("B4")
def test_pendiente_de_dec_284_cierra_amazon_por_gtin(monkeypatch):
    """DEC-284: la carga falla al evaluar la oferta, que queda guardada sin evaluación; la
    carga siguiente (la ficha de las 11:15, que no cambia las referencias de B1) la evalúa como
    pendiente con la oferta completa: Amazon cerrado por el GTIN restringido."""
    c = _Carga(amazon_restricted_products=f"{{gtin: '{GTIN_A14}'}}")
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEnLaOferta(original))
    with pytest.raises(RuntimeError):
        c.cargar(*_historial(), _oferta())
    monkeypatch.setattr(motor, "evaluar", original)
    assert c.repo.oportunidades_abiertas(instante=T0) == ()

    ficha = _ficha("119.00", _hace(horas=1), rankMain=6000, sellersNew=5, boughtLastMonth=200)
    reporte = c.cargar(ficha, en=T0)
    pendiente = c.de(reporte.reevaluaciones, _oferta())
    assert pendiente.id_evaluacion_anterior is None
    snap = _oferta_del_snapshot(pendiente)
    assert (snap["brand"], snap["model"], snap["gtin"]) == (LIJA["brand"], LIJA["model"], GTIN_A14)
    _afirmar_restringido(pendiente)
    assert recalcular(c.repo, pendiente.id).coincide is True


@pytest.mark.scenario("B9 (b)")
def test_reevaluacion_b9_b_hereda_la_oferta_completa_y_amazon_sigue_cerrado():
    """B9 (b) con la marca restringida: B1 abierta en venta local (Muy recomendable, con
    aviso); la ficha de $60 cambia el mercado hoy, el mínimo y la venta en Amazon → se
    reevalúa con la misma oferta del ``input_snapshot`` (DEC-265): Amazon sigue cerrado por la
    restricción; local 60 × 85% × 90% = $45.90, neto $5.15 (16.5%), castigo $0, ajustado
    $5.15 < $10 → sin nivel → ``SIN_NIVEL`` y "ya no recomendado"."""
    c = _Carga(amazon_restricted_brands=LIJA["brand"])
    anterior = c.b1()
    _afirmar_restringido(anterior)
    reporte = c.cargar(_ficha_60(), en=T1)
    (nueva,) = [
        r
        for r in map(c.repo.leer_evaluacion, reporte.reevaluaciones)
        if r.id_evaluacion_anterior is not None
    ]
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.entrada.oferta == anterior.entrada.oferta
    assert _oferta_del_snapshot(nueva)["brand"] == LIJA["brand"]
    amazon = _canal(nueva, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in amazon.causas_cerrado
    local = _canal(nueva, Canal.LOCAL)
    assert (local.precio_venta, local.margen_neto, local.margen_ajustado) == (
        D("45.90"),
        D("5.15"),
        D("5.15"),
    )
    assert _pct(local.margen_neto_pct) == "16.5 %"
    assert local.nivel is None
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert recalcular(c.repo, nueva.id).coincide is True
    assert recalcular(c.repo, anterior.id).coincide is True


# =========================================================================================
# Lectura (2) del developer: producto con dos GTIN
# =========================================================================================

_DOS_GTIN = (
    "Defecto (T26-tester): con dos GTIN en el producto, la oferta lleva solo el menor "
    "(ensamblador._oferta_completa) y una lista de PAR-05 con el otro GTIN no la cierra, aunque "
    "el renglón evaluado traiga ese GTIN. S-09 / RN-006: producto en la tabla de restricciones "
    "→ no vendible; RN-013: el código de barras identifica el producto."
)


@pytest.mark.xfail(strict=True, reason=_DOS_GTIN)
@pytest.mark.scenario("B4")
def test_dos_gtin_la_oferta_con_el_gtin_restringido_cierra_amazon():
    """El historial trae la lijadora con ``GTIN_A``; la oferta de la sucursal llega con
    ``GTIN_B`` y la misma marca + modelo (es el mismo producto, design.md §10 punto 7, que gana
    el segundo GTIN). ``GTIN_B`` está en ``amazon_restricted_products``: el producto está en la
    tabla de restricciones (S-09) → Amazon cerrado y se evalúa la venta local."""
    c = _Carga(amazon_restricted_products=f"{{gtin: '{GTIN_B}'}}")
    registro = c.b1(oferta=_oferta(gtin=GTIN_B))
    gtins = {i.valor for i in c.repo.identificadores_del_producto(registro.id_producto)}
    assert {GTIN_A14, GTIN_B14} <= gtins  # el mismo producto con los dos GTIN
    _afirmar_restringido(registro)


def test_dos_gtin_control_la_lista_con_el_menor_si_cierra():
    """Control de la lectura (2): con la misma carga, la lista con el GTIN menor (``GTIN_A``)
    sí cierra Amazon, y la oferta lleva ``GTIN_A`` aunque su renglón traiga ``GTIN_B``."""
    c = _Carga(amazon_restricted_products=f"{{gtin: '{GTIN_A}'}}")
    registro = c.b1(oferta=_oferta(gtin=GTIN_B))
    assert _oferta_del_snapshot(registro)["gtin"] == GTIN_A14
    _afirmar_restringido(registro)
