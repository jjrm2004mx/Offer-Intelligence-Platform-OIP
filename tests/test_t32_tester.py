"""Pruebas independientes de oip-tester para T32 (``req-2026-0001-b-evaluacion``, PR #81).

T32 (tasks.md §32; DEC-308, DEC-310, DEC-311): documentación y pruebas. Escenarios B4 y
B9 (base), en regresión. Comportamientos esperados:

- B4 con ``taxLocation: po_box_san_diego`` da $2.09 de impuesto y $29.09 de compra
  (REQ §5 B4 e Impuesto: "Con envío al PO Box, la ubicación del PO Box (San Diego, 7.75%)").
- Una prueba que cambie la tasa del PO Box cambia B4 (DEC-311 (3)).
- B9 (base) sigue en verde con su marcador (DEC-311 (1)).
- ``design.md`` documenta DEC-308, DEC-310 y DEC-311 (2) y (3).

Los números esperados salen del REQ y de la aritmética de sus fórmulas, no del código. Los
datos de B4 son los de ``tests/test_t13_tester.py`` (mismo tester, fixtures sintéticos con
dominios ``example.com``); aquí solo cambia la tabla de impuestos. Sin red ni reloj real.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

import test_t13_tester as t13
import test_t20_tester as t20
import test_t25_tester as t25
from config_tienda_prueba import BASE
from oip.catalogos import (
    Canal,
    CausaCanalPorRevisar,
    EstadoCanal,
    Marca,
    Motivo,
    Nivel,
    Resultado,
)
from oip.configuracion import cargar_configuracion, cargar_configuracion_texto
from oip.evaluacion import canales, motor

D = Decimal
RAIZ = Path(__file__).resolve().parents[1]
PRODUCCION = RAIZ / "config" / "oip-config.yaml"
DESIGN = RAIZ / "openspec" / "changes" / "req-2026-0001-b-evaluacion" / "design.md"
PO_BOX = "po_box_san_diego"

#: Renglón del PO Box en ``locations`` (cualquier fuente y vigencia; solo cambia la tasa).
_RENGLON_PO_BOX = re.compile(r"^(    po_box_san_diego: \{rate_pct: )7\.75(,.*)$", re.MULTILINE)
_RESPALDO = re.compile(r"^(  fallback_rate_pct: )7\.75$", re.MULTILINE)


def _config_b4(*, po_box: str | None = "7.75", respaldo: str = "7.75"):
    """Configuración de B4 del tester de T13 con la tasa del PO Box (``None`` = sin la
    ubicación cargada) y la de respaldo indicadas."""
    texto = t13._texto((t13._LISTA_HAZMAT_VACIA, t13._LISTA_HAZMAT_PERFUME))
    assert len(_RENGLON_PO_BOX.findall(texto)) == 1, "base.yaml debe traer el PO Box a 7.75"
    assert len(_RESPALDO.findall(texto)) == 1
    if po_box is None:
        texto = _RENGLON_PO_BOX.sub("", texto)
    else:
        texto = _RENGLON_PO_BOX.sub(rf"\g<1>{po_box}\g<2>", texto)
    texto = _RESPALDO.sub(rf"\g<1>{respaldo}", texto)
    return cargar_configuracion_texto(texto, origen="t32-tester")


def _evaluar_b4(configuracion):
    return motor.evaluar(t13._contexto_b4(configuracion=configuracion))


# =========================================================================================
# B4 con la ubicación del PO Box (DEC-311 (3))
# =========================================================================================


def test_base_trae_el_po_box_a_7_75_y_la_oferta_de_b4_lo_usa():
    """DEC-311 (3): ``po_box_san_diego: 7.75`` en base.yaml y la oferta de B4 lo usa como
    ``taxLocation`` (no cae al respaldo por una ubicación desconocida)."""
    contenido = yaml.safe_load(BASE.read_text(encoding="utf-8"))
    assert str(contenido["taxes"]["locations"][PO_BOX]["rate_pct"]) == "7.75"
    oferta = t13._oferta_b4()
    assert oferta.observacion.tax_location == PO_BOX
    assert PO_BOX in t13.PARAMS.taxes.locations


@pytest.mark.scenario("B4")
def test_b4_compra_con_el_po_box_impuesto_2_09_y_total_29_09():
    """REQ B4: "Compra: impuesto $2.09 → $29.09" (27 × 7.75% = 2.0925 → 2.09)."""
    compra = canales.costo_compra(t13._oferta_b4().observacion, t13.PARAMS)
    assert compra.tasa_impuesto_pct == D("7.75")
    assert (compra.impuesto, compra.total) == (D("2.09"), D("29.09"))


@pytest.mark.scenario("B4")
def test_b4_completo_con_el_po_box():
    """REQ B4 completo con ``taxLocation: po_box_san_diego``: real 70.0%; Amazon cerrado con
    ``MATERIAL PELIGROSO`` en el canal (DEC-267, DEC-311 (2)); compra $29.09; local $49.50,
    neto $10.91 (37.5%), castigo $0, 2 unidades, Recomendable; resultado Recomendable, local."""
    registro = _evaluar_b4(_config_b4())
    assert t13._pct(registro.descuento_real) == "70.0 %"
    assert registro.costo_compra == D("29.09")
    amazon = t13._canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    # DEC-267 y DEC-311 (2): MATERIAL PELIGROSO es marca del canal Amazon, no de la oferta.
    assert Marca.MATERIAL_PELIGROSO.value in amazon.marcas
    assert Marca.MATERIAL_PELIGROSO.value not in registro.marcas
    local = t13._canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("49.50")
    assert local.margen_neto == D("10.91")
    assert t13._pct(local.margen_neto_pct) == "37.5 %"
    assert local.castigo == D("0.00")
    assert local.unidades == 2
    assert local.nivel is Nivel.RECOMENDABLE
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert (registro.nivel_aviso, registro.canal_aviso) == (Nivel.RECOMENDABLE, Canal.LOCAL)


@pytest.mark.parametrize(
    ("tasa", "impuesto", "total", "neto"),
    [
        # 27 × 8.75% = 2.3625 → 2.36; 49.50 − 29.36 − 9.50 = 10.64
        ("8.75", "2.36", "29.36", "10.64"),
        # 27 × 7% = 1.89; 49.50 − 28.89 − 9.50 = 11.11
        ("7", "1.89", "28.89", "11.11"),
        # 27 × 0% = 0; 49.50 − 27.00 − 9.50 = 13.00
        ("0", "0.00", "27.00", "13.00"),
    ],
)
def test_b4_cambia_si_cambia_la_tasa_del_po_box(tasa, impuesto, total, neto):
    """DEC-311 (3): la tasa del PO Box es la que mueve B4 (PAR-07, RNF-2)."""
    config = _config_b4(po_box=tasa)
    compra = canales.costo_compra(t13._oferta_b4().observacion, config.contenido)
    assert (compra.impuesto, compra.total) == (D(impuesto), D(total))
    registro = _evaluar_b4(config)
    assert registro.costo_compra == D(total)
    assert t13._canal(registro, Canal.LOCAL).margen_neto == D(neto)


def test_b4_con_un_po_box_de_12_por_ciento_pierde_el_nivel_local():
    """27 × 12% = 3.24 → compra $30.24; neto 49.50 − 30.24 − 9.50 = $9.76, castigo $0: no
    alcanza el mínimo por unidad (mayor de $10 y 10% de la compra, RN-005), así que la venta
    local queda sin nivel: el resultado de B4 depende de la tasa del PO Box."""
    registro = _evaluar_b4(_config_b4(po_box="12"))
    assert registro.costo_compra == D("30.24")
    local = t13._canal(registro, Canal.LOCAL)
    assert local.margen_neto == D("9.76")
    assert local.nivel is None
    assert registro.nivel_aviso is None


def test_b4_con_el_po_box_cargado_no_usa_el_respaldo():
    """DEC-220: el respaldo es para una ubicación no cargada. Con el PO Box a 7.75% y un
    respaldo de 9%, B4 sigue en $29.09."""
    registro = _evaluar_b4(_config_b4(respaldo="9"))
    assert registro.costo_compra == D("29.09")


def test_b4_sin_el_po_box_cargado_cae_al_respaldo():
    """Control: si se quita ``po_box_san_diego`` de ``locations``, B4 usa el respaldo (DEC-220).
    Con 9%: 27 × 9% = 2.43 → $29.43. Prueba que la ubicación del PO Box es la que se usa."""
    config = _config_b4(po_box=None, respaldo="9")
    assert PO_BOX not in config.contenido.taxes.locations
    registro = _evaluar_b4(config)
    assert registro.costo_compra == D("29.43")


def test_produccion_trae_el_po_box_y_b4_da_29_09():
    """DEC-311 (3) en ``config/oip-config.yaml``: carga, trae el PO Box a 7.75% y la compra de
    la oferta de B4 da $2.09 y $29.09 (envío hacia mí $0, REQ §5). Chula Vista y National City
    siguen sin cargar (REQ §9: se confirman en la CDTFA antes)."""
    produccion = cargar_configuracion(PRODUCCION)
    ubicaciones = produccion.contenido.taxes.locations
    assert set(ubicaciones) == {PO_BOX}
    assert ubicaciones[PO_BOX].rate_pct == D("7.75")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", produccion.version)
    compra = canales.costo_compra(t13._oferta_b4().observacion, produccion.contenido)
    assert (compra.impuesto, compra.total) == (D("2.09"), D("29.09"))


# =========================================================================================
# B9 (base): marcador con el ID de la matriz (DEC-311 (1))
# =========================================================================================


def _escenarios(funcion) -> list[str]:
    return [m.args[0] for m in getattr(funcion, "pytestmark", []) if m.name == "scenario"]


def test_b9_base_de_t25_lleva_el_id_de_la_matriz():
    """DEC-311 (1): ``test_t25_tester.py::test_b9_competencia_mas_barata`` lleva
    ``scenario("B9 (base)")`` y ya no ``"B9"``."""
    assert _escenarios(t25.test_b9_competencia_mas_barata) == ["B9 (base)"]


@pytest.mark.scenario("B9 (base)")
def test_b9_base_sigue_en_verde():
    """REQ B9 (base), regresión: la prueba de T25 se ejecuta aquí también, con su marcador."""
    t25.test_b9_competencia_mas_barata()


# =========================================================================================
# design.md: DEC-308, DEC-310 y DEC-311 (2) y (3)
# =========================================================================================

_DESIGN = DESIGN.read_text(encoding="utf-8")


def _fila(clave: str) -> str:
    filas = [r for r in _DESIGN.splitlines() if r.startswith(f"| {clave} ")]
    assert len(filas) == 1, clave
    return filas[0]


def test_design_10_punto_16_tres_limitaciones_del_inc_1():
    """DEC-308: §10 documenta las tres limitaciones y lo que queda para después."""
    inicio = _DESIGN.index("16. **Limitaciones del Inc. 1** (DEC-308)")
    fin = _DESIGN.index("### 11.", inicio)
    punto = _DESIGN[inicio:fin]
    assert '"Evitar siempre" por producto y sin reevaluar' in punto
    assert "Carga que falla a la mitad" in punto
    assert "Cargas concurrentes" in punto
    assert "parte A" in punto
    assert "previous_evaluation_id" in punto


def test_design_tab10_nombra_valor_referencia_usados():
    """DEC-310 (T20-3): TAB-10 ``references`` nombra la clave que el código guarda."""
    assert "`valor_referencia_usados`" in _fila("TAB-10")


def test_design_9_convencion_de_causas_por_revisar_en_canal_cerrado():
    """DEC-310 (T20-5): §9 escribe la convención."""
    fila = _fila("Causa de canal por revisar")
    assert "DEC-310" in fila
    assert "`CERRADO`" in fila and "`review_causes`" in fila


def test_design_material_peligroso_en_la_lista_de_dec_267():
    """DEC-311 (2): ``MATERIAL PELIGROSO`` está entre las marcas de canal de DEC-267."""
    renglon = next(r for r in _DESIGN.splitlines() if r.startswith("- **Dónde van las marcas**"))
    canal = renglon.split("van solo en `evaluation_channel.marks`")[0]
    assert "`MATERIAL PELIGROSO`" in canal


def test_design_par07_nombra_el_po_box():
    """DEC-311 (3): PAR-07 nombra ``po_box_san_diego``."""
    assert "`po_box_san_diego`" in _fila("PAR-07")


def test_convencion_t20_5_en_b18_y_b24():
    """DEC-310 (T20-5), lo que §9 escribe: en B18 y B24 Amazon queda ``CERRADO`` con
    ``DEMANDA DESCONOCIDA`` registrada en sus causas de por revisar, sin efecto: sin
    ``nivel_calculado`` y sin el motivo ``DEMANDA DESCONOCIDA``."""
    for contexto in (t20._contexto(), t20._contexto_b24()):
        registro = motor.evaluar(contexto)
        amazon = t20._canal(registro, Canal.AMAZON)
        assert amazon.estado is EstadoCanal.CERRADO
        assert amazon.causas_cerrado
        assert CausaCanalPorRevisar.DEMANDA_DESCONOCIDA in amazon.causas_por_revisar
        assert amazon.nivel_calculado is None
        assert Motivo.DEMANDA_DESCONOCIDA not in registro.motivos
