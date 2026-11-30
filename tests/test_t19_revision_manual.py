"""Pruebas del developer para T19: revisión manual con ``nivel_calculado`` y "evitar siempre"
(REQ-2026-0001 v2.9 §3.2 paso 2, §3.2.3 y §3.2.4; RN-004, RN-009, RN-012, RN-013, RN-015;
S-21; DEC-137, DEC-290, DEC-294, DEC-297, DEC-298).

Escenarios B5, B8, B11 y B19; el caso de B27 con la venta local cerrada (DEC-294); B5 y B19
por el cargador real (la coincidencia sale de la columna ``identification`` de la
observación, design.md §10 punto 7; las listas de PAR-05 por marca y modelo del producto,
DEC-290); la cotización de envío contra todos los GTIN del producto (DEC-298).

Fixtures sintéticos: los de B1 de ``test_t14_canales`` (motor), de B27 de ``test_t17_tester``
y de B1 por archivo de ``test_t22_tester`` (comercios de example.com; el dominio de la ficha de
Amazon sale de PAR-02). Ninguna prueba abre una URL; el instante es explícito; los ids son
deterministas.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import json
import typing

import pytest

import test_t14_canales as t14
import test_t17_tester as t17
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
from oip.dinero import formatear_porcentaje
from oip.evaluacion import _tipos, identificacion, motor
from oip.evaluacion.contexto import ContextoEvaluacion, ObservacionRegistrada
from oip.persistencia import tablas
from oip.persistencia.ensamblador import recalcular
from test_t22_tester import (
    SIERRA,
    T0,
    Carga,
    _abrir_b1,
    _afirmar_b1,
    _config_restringida,
    _historial_b1,
    jsonl,
)
from test_t22_tester import _oferta_b1 as _oferta_b1_archivo

D = t14.D
_canal = t14._canal


def _registro(oferta=None, *, fichas=None, configuracion=t14.CONFIG, **contexto):
    base = t14._contexto(oferta=oferta, fichas=fichas, configuracion=configuracion)
    return motor.evaluar(dataclasses.replace(base, **contexto))


def _amazon_como_b1(registro) -> None:
    """Las cuentas por unidad de B1 en Amazon (REQ B1): compra $31.25, neto $53.90, ajustado
    $44.73 (143.1%) y ``nivel_calculado`` Muy recomendable."""
    assert registro.costo_compra == D("31.25")
    assert formatear_porcentaje(registro.descuento_real) == "75.6 %"
    amazon = _canal(registro, Canal.AMAZON)
    assert (amazon.margen_neto, amazon.margen_ajustado) == (D("53.90"), D("44.73"))
    assert formatear_porcentaje(amazon.margen_ajustado_pct) == "143.1 %"
    assert amazon.nivel_calculado is Nivel.MUY_RECOMENDABLE


def _sin_aviso(registro) -> None:
    assert registro.nivel_aviso is None and registro.canal_aviso is None


# =========================================================================================
# B5 — Coincidencia no confirmada → revisión (RN-009, RN-013)
# =========================================================================================


@pytest.mark.scenario("B5")
def test_b5_coincidencia_no_confirmada_va_a_revision_con_nivel_calculado():
    """B1 sin código ni modelo (solo nombre): las métricas son las de B1, motivo
    `COINCIDENCIA NO CONFIRMADA`, `nivel_calculado` = Muy recomendable (Amazon) y
    `REVISION_MANUAL` sin aviso."""
    registro = _registro(t14._oferta_b1(gtin=None, model=None))
    _amazon_como_b1(registro)
    assert registro.identificacion is Identificacion.UNCONFIRMED
    assert registro.motivos == (Motivo.COINCIDENCIA_NO_CONFIRMADA,)
    assert registro.motivo_principal is Motivo.COINCIDENCIA_NO_CONFIRMADA
    assert registro.resultado is Resultado.REVISION_MANUAL
    _sin_aviso(registro)
    t14._local_como_b1(_canal(registro, Canal.LOCAL))  # el canal conserva su nivel


def test_b1_con_codigo_queda_confirmada_y_lo_guarda_el_registro():
    """Control: B1 (GTIN con dígito verificador válido) es `confirmed` en el registro."""
    registro = _registro()
    assert registro.identificacion is Identificacion.CONFIRMED
    assert registro.resultado is Resultado.NIVEL_ASIGNADO


@pytest.mark.parametrize(
    ("cambios", "esperada"),
    [
        pytest.param({}, Identificacion.CONFIRMED, id="gtin-valido"),
        pytest.param({"gtin": None}, Identificacion.CONFIRMED, id="marca-y-modelo"),
        pytest.param({"gtin": "036000291453"}, Identificacion.CONFIRMED, id="gtin-malo-con-modelo"),
        pytest.param(
            {"gtin": "036000291453", "model": None}, Identificacion.UNCONFIRMED, id="gtin-malo"
        ),
        pytest.param({"gtin": None, "brand": None}, Identificacion.UNCONFIRMED, id="sin-marca"),
    ],
)
def test_coincidencia_con_la_evidencia_de_la_observacion(cambios, esperada):
    """RN-013: GTIN con dígito verificador válido, o marca + modelo → confirmada; si no, no
    confirmada (la misma regla del cargador)."""
    assert identificacion.coincidencia(t14._oferta_b1(**cambios)) is esperada


def test_la_coincidencia_guardada_manda_sobre_la_marca_y_el_modelo_del_producto():
    """design.md §10 punto 7: con la coincidencia guardada de la observación (TAB-05), la
    marca, el modelo y el GTIN de la oferta (que son los del producto, DEC-290) no la
    cambian."""
    oferta = dataclasses.replace(t14._oferta_b1(), identificacion=Identificacion.UNCONFIRMED)
    assert identificacion.coincidencia(oferta) is Identificacion.UNCONFIRMED
    registro = _registro(oferta)
    assert registro.motivo_principal is Motivo.COINCIDENCIA_NO_CONFIRMADA


@pytest.mark.scenario("B5")
def test_b5_por_archivo_la_coincidencia_sale_de_la_columna_de_la_observacion():
    """B5 por el cargador: la publicación de B1 ya es conocida (una observación de hace 120
    días, fuera de los 90 del contexto) y la oferta llega sin código ni modelo. El producto
    sale de la publicación (design.md §10 punto 7), así que B5 conserva el historial de B1 y
    la oferta del contexto lleva marca, modelo y GTIN del producto (DEC-290); aun así la
    coincidencia es la guardada de esa observación: `unconfirmed`. Recalcular coincide."""
    c = Carga()
    vieja = _oferta_b1_archivo(extractedAt=(T0 - dt.timedelta(days=120)).isoformat())
    reporte = c.cargar("b1-viejo.jsonl", vieja, en=T0 - dt.timedelta(days=120))
    assert reporte.rechazados == 0
    oferta = {k: v for k, v in _oferta_b1_archivo().items() if k not in ("gtin", "model")}
    reporte = c.cargar("b5.jsonl", *_historial_b1(), oferta, en=T0)
    assert reporte.rechazados == 0
    registro = c.evaluacion_de(reporte, oferta)

    assert registro.id_producto == c.repo.leer_observacion(c.id_obs(vieja)).id_producto
    o = registro.entrada.oferta
    assert (o.observacion.brand, o.observacion.model) == (SIERRA["brand"], SIERRA["model"])
    assert o.observacion.gtin is not None
    assert o.identificacion is Identificacion.UNCONFIRMED
    assert registro.identificacion is Identificacion.UNCONFIRMED
    assert registro.motivo_principal is Motivo.COINCIDENCIA_NO_CONFIRMADA
    assert registro.resultado is Resultado.REVISION_MANUAL
    _sin_aviso(registro)
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.margen_ajustado == D("44.73")
    assert amazon.nivel_calculado is Nivel.MUY_RECOMENDABLE
    snapshot = json.loads(registro.entrada.a_json())["oferta"]
    assert snapshot["identificacion"] == "unconfirmed"
    assert recalcular(c.repo, registro.id).coincide is True


@pytest.mark.scenario("B1")
def test_b1_por_archivo_queda_confirmada():
    """Control por archivo: B1 completo es `confirmed` y no cambia (REQ B1)."""
    registro, _ = _abrir_b1(Carga())
    _afirmar_b1(registro)
    assert registro.identificacion is Identificacion.CONFIRMED
    assert registro.entrada.oferta.identificacion is Identificacion.CONFIRMED


def test_snapshot_viejo_sin_identificacion_se_lee_y_recalcula():
    """CTR-06: un `input_snapshot` guardado antes de T19, sin `identificacion`, se lee como
    `None` (la coincidencia sale entonces de la evidencia de la observación); cualquier otra
    clave que falte sigue rechazándose (DEC-238)."""
    contexto = t14._contexto()
    datos = json.loads(contexto.a_json())
    assert datos["oferta"]["identificacion"] is None
    del datos["oferta"]["identificacion"]
    leido = ContextoEvaluacion.desde_json(json.dumps(datos))
    assert leido == contexto
    assert motor.evaluar(leido).identificacion is Identificacion.CONFIRMED
    del datos["oferta"]["id_producto"]
    with pytest.raises(ValueError):
        ContextoEvaluacion.desde_json(json.dumps(datos))


# =========================================================================================
# B8 — Vendedor externo → revisión (RN-009, RN-012, RN-015)
# =========================================================================================


def _oferta_b8(**cambios) -> ObservacionRegistrada:
    """B1 en línea en la tienda (envío al PO Box, disponible confirmada), vendida por un
    vendedor externo."""
    datos = {
        "storeCode": None,
        "isClearance": None,
        "purchaseMode": "envio",
        "availability": {"state": "in_stock_confirmed"},
        "seller": "externo",
        **cambios,
    }
    return t14._oferta_b1(**datos)


@pytest.mark.scenario("B8")
def test_b8_vendedor_externo_va_a_revision_con_riesgo_de_procedencia():
    registro = _registro(_oferta_b8())
    _amazon_como_b1(registro)
    assert registro.motivos == (Motivo.VENDEDOR_EXTERNO, Motivo.RIESGO_DE_PROCEDENCIA)
    assert registro.motivo_principal is Motivo.VENDEDOR_EXTERNO
    assert registro.calidad_precio is CalidadPrecio.DESCUENTO_CUESTIONABLE
    assert registro.resultado is Resultado.REVISION_MANUAL
    _sin_aviso(registro)


def test_b8_control_el_comercio_no_tiene_motivos_ni_calidad_cuestionable():
    """La misma oferta vendida por el comercio: sin motivos y Buena oferta (B1)."""
    registro = _registro(_oferta_b8(seller="comercio"))
    assert registro.motivos == ()
    assert registro.calidad_precio is CalidadPrecio.BUENA_OFERTA
    assert registro.resultado is Resultado.NIVEL_ASIGNADO


def test_vendedor_desconocido_se_trata_como_externo():
    """RN-015 §11: "No se sabe quién vende → se trata como vendedor externo": `VENDEDOR
    EXTERNO`, `RIESGO DE PROCEDENCIA` (herramientas) y calidad Descuento cuestionable."""
    registro = _registro(_oferta_b8(seller="desconocido"))
    assert registro.motivos == (Motivo.VENDEDOR_EXTERNO, Motivo.RIESGO_DE_PROCEDENCIA)
    assert registro.calidad_precio is CalidadPrecio.DESCUENTO_CUESTIONABLE
    assert registro.resultado is Resultado.REVISION_MANUAL


def test_vendedor_externo_en_categoria_sin_riesgo_solo_vendedor_externo():
    registro = _registro(_oferta_b8(category="home_lighting"))
    assert registro.motivos == (Motivo.VENDEDOR_EXTERNO,)


@pytest.mark.parametrize(
    ("clave", "valor"),
    [
        pytest.param("luxury_brands", "MarcaP", id="marca-de-lujo-S-21"),
        pytest.param("provenance_risk_brands", "marcap", id="marca-con-riesgo"),
        pytest.param(
            "provenance_risk_products", "{gtin: '036000291452'}", id="producto-con-riesgo"
        ),
    ],
)
def test_riesgo_de_procedencia_por_marca_o_producto_con_vendedor_externo(clave, valor):
    """RN-015 §4 y S-21: en una categoría sin riesgo, la marca (de lujo o con riesgo) o el
    producto de PAR-05 con un vendedor externo agregan `RIESGO DE PROCEDENCIA`; vendido por el
    comercio, no."""
    config = t14._config((f"  {clave}: []\n", f"  {clave}: [{valor}]\n"))
    externo = _registro(_oferta_b8(category="home_lighting"), configuracion=config)
    assert externo.motivos == (Motivo.VENDEDOR_EXTERNO, Motivo.RIESGO_DE_PROCEDENCIA)
    comercio = _registro(
        _oferta_b8(category="home_lighting", seller="comercio"), configuracion=config
    )
    assert Motivo.RIESGO_DE_PROCEDENCIA not in comercio.motivos


# =========================================================================================
# B11 y B27 — Demanda desconocida sin otro canal con nivel (RN-004, RN-009; DEC-294)
# =========================================================================================


@pytest.mark.scenario("B11")
def test_b11_demanda_desconocida_sin_otro_canal_va_a_revision():
    """B10 (a) (sin ranking) y demanda local de herramientas baja: local cerrado; Amazon por
    revisar con ajustado $44.73 (143.1%), `nivel_calculado` Muy recomendable, sin unidades,
    días ni rendimiento; `REVISION_MANUAL`, motivo `DEMANDA DESCONOCIDA`."""
    registro = _registro(
        fichas=t14._fichas(t14._SIN_RANKING, t14._SIN_RANKING),
        demanda_local=(t17._demanda_local_baja("tools"),),
    )
    assert _canal(registro, Canal.LOCAL).estado is EstadoCanal.CERRADO
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.POR_REVISAR
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert amazon.margen_ajustado == D("44.73")
    assert formatear_porcentaje(amazon.margen_ajustado_pct) == "143.1 %"
    assert amazon.nivel_calculado is Nivel.MUY_RECOMENDABLE
    assert amazon.nivel is None
    assert (amazon.unidades, amazon.dias_para_recuperar, amazon.rendimiento_mensual_pct) == (
        None,
        None,
        None,
    )
    assert registro.motivos == (Motivo.DEMANDA_DESCONOCIDA,)
    assert registro.motivo_principal is Motivo.DEMANDA_DESCONOCIDA
    assert registro.resultado is Resultado.REVISION_MANUAL
    _sin_aviso(registro)


@pytest.mark.scenario("B10 (a)")
def test_b10a_con_nivel_en_venta_local_demanda_desconocida_no_es_motivo():
    """Control (B10 a): con la venta local con nivel, Amazon solo se muestra por revisar."""
    registro = _registro(fichas=t14._fichas(t14._SIN_RANKING, t14._SIN_RANKING))
    assert registro.motivos == ()
    assert registro.resultado is Resultado.NIVEL_ASIGNADO


@pytest.mark.scenario("B27")
def test_b27_sin_umbral_de_demanda_y_venta_local_cerrada_va_a_revision():
    """DEC-294: la consola de B27 (sin umbral de demanda, DEC-225) con la venta local cerrada
    (demanda baja) da `REVISION_MANUAL` con `DEMANDA DESCONOCIDA`, no `SIN_NIVEL` sin canal
    disponible (REQ §3.2.2)."""
    registro = motor.evaluar(
        t17._contexto_consola(demanda_local=(t17._demanda_local_baja("video_game_consoles"),))
    )
    assert {c.canal: c.estado for c in registro.canales} == {
        Canal.AMAZON: EstadoCanal.POR_REVISAR,
        Canal.LOCAL: EstadoCanal.CERRADO,
    }
    assert registro.motivo_principal is Motivo.DEMANDA_DESCONOCIDA
    assert registro.resultado is Resultado.REVISION_MANUAL
    assert _canal(registro, Canal.AMAZON).nivel_calculado is not None


# =========================================================================================
# B19 — Evitar siempre descarta (RN-015; S-16, S-21)
# =========================================================================================

#: Configuración con el asiento para auto en "evitar siempre" (PAR-05), por marca + modelo.
_EVITAR = ("  avoid_always: []\n", "  avoid_always: [{brand: MarcaAsiento, model: AA-70}]\n")
_ASIENTO = {"title": "Asiento para auto de prueba", "brand": "MarcaAsiento", "model": "AA-70"}


@pytest.mark.scenario("B19")
def test_b19_evitar_siempre_descarta():
    """Un asiento para auto con 70% de descuento real y margen ajustado positivo (el "Dado"
    parcial lo completa el fixture de B1, design.md §12): `DESCARTADA`, motivo `EVITAR`."""
    oferta = t14._oferta_b1(gtin=None, price={"current": "35.70", "currency": "USD"}, **_ASIENTO)
    registro = _registro(oferta, configuracion=t14._config(_EVITAR))
    assert formatear_porcentaje(registro.descuento_real) == "70.0 %"
    assert all(c.margen_ajustado > 0 for c in registro.canales)
    assert registro.motivos == (Motivo.EVITAR,)
    assert registro.motivo_principal is Motivo.EVITAR
    assert registro.resultado is Resultado.DESCARTADA
    _sin_aviso(registro)


def test_evitar_siempre_por_cualquier_gtin_del_producto():
    """DEC-297: la lista se compara contra todos los GTIN del producto."""
    config = t14._config(("  avoid_always: []\n", "  avoid_always: [{gtin: '012345678905'}]\n"))
    oferta = dataclasses.replace(
        t14._oferta_b1(), gtins_producto=("00012345678905", "00036000291452")
    )
    assert _registro(oferta, configuracion=config).motivo_principal is Motivo.EVITAR
    assert _registro(t14._oferta_b1(), configuracion=config).motivos == ()


def test_evitar_va_primero_y_se_guardan_todos_los_motivos_en_orden():
    """REQ §3.2.3 y §3.2.4: con EVITAR, coincidencia no confirmada, vendedor externo, riesgo de
    procedencia y demanda desconocida, el principal es EVITAR y se guardan todos, en orden."""
    config = t14._config(("  avoid_always: []\n", "  avoid_always: [{gtin: '036000291452'}]\n"))
    oferta = dataclasses.replace(
        _oferta_b8(),
        gtins_producto=("00036000291452",),
        identificacion=Identificacion.UNCONFIRMED,
    )
    registro = _registro(
        oferta,
        configuracion=config,
        fichas=t14._fichas(t14._SIN_RANKING, t14._SIN_RANKING),
        demanda_local=(t17._demanda_local_baja("tools"),),
    )
    assert registro.motivos == (
        Motivo.EVITAR,
        Motivo.COINCIDENCIA_NO_CONFIRMADA,
        Motivo.VENDEDOR_EXTERNO,
        Motivo.RIESGO_DE_PROCEDENCIA,
        Motivo.DEMANDA_DESCONOCIDA,
    )
    assert registro.motivo_principal is Motivo.EVITAR
    assert registro.resultado is Resultado.DESCARTADA


@pytest.mark.scenario("B19")
def test_b19_por_oip_cargar_con_la_marca_y_el_modelo_en_evitar_siempre(tmp_path):
    """DEC-290: `oip cargar` (CLI, CTR-07) con la marca + modelo de la sierra de B1 en
    `avoid_always`: la oferta se lee completa en la carga y queda `DESCARTADA` con `EVITAR`; no
    hay oportunidad abierta. Recalcular coincide."""
    lista = f"{{brand: {SIERRA['brand']}, model: {SIERRA['model']}}}"
    c = Carga(_config_restringida("avoid_always", lista))
    archivo = tmp_path / "b19.jsonl"
    archivo.write_bytes(jsonl(*_historial_b1(), _oferta_b1_archivo()))

    def sin_reloj():
        raise AssertionError("con --instante la CLI no lee el reloj")

    codigo = cli.main(
        ["cargar", str(archivo), "--instante", T0.isoformat()],
        repositorio=lambda: c.repo,
        reloj=sin_reloj,
        salida=io.StringIO(),
        errores=io.StringIO(),
    )
    assert codigo == 0
    assert c.repo.oportunidades_abiertas(instante=T0) == ()
    id_obs = c.id_obs(_oferta_b1_archivo())
    (fila,) = [
        f
        for f in c.repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["offer_observation_id"] == id_obs
    ]
    registro = c.repo.leer_evaluacion(fila["id"])
    assert registro.motivo_principal is Motivo.EVITAR
    assert registro.resultado is Resultado.DESCARTADA
    assert recalcular(c.repo, registro.id).coincide is True


# =========================================================================================
# DEC-298 — La cotización de envío se compara contra todos los GTIN del producto
# =========================================================================================

_MENOR, _OTRO = "00012345678905", "00036000291452"


@pytest.mark.parametrize(
    "gtin_de_la_cotizacion",
    [pytest.param("036000291452", id="gtin-no-menor"), pytest.param("012345678905", id="menor")],
)
@pytest.mark.scenario("B26 (b)")
def test_dec_298_cotizacion_con_cualquier_gtin_del_producto(gtin_de_la_cotizacion):
    """Producto con dos GTIN, oferta de 8 kg (B26 b) con el menor en `gtin`, y la cotización de
    $22 registrada con cualquiera de los dos: Amazon DISPONIBLE con ajustado $36.73, igual que
    con el GTIN menor (DEC-297 extendida a PAR-06 `shipping.quotes`)."""
    config = t14._config(
        (
            "  quotes: []\n",
            f'  quotes:\n    - {{product: {{gtin: "{gtin_de_la_cotizacion}"}}, shipping: 22.00, '
            "date: 2026-10-10}\n",
        )
    )
    oferta = dataclasses.replace(
        t14._oferta_b1(weightKg="8", gtin=_MENOR), gtins_producto=(_MENOR, _OTRO)
    )
    amazon = _canal(_registro(oferta, configuracion=config), Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.costo_venta == D("41.85")
    assert amazon.margen_ajustado == D("36.73")


def test_dec_298_cotizacion_de_otro_producto_sigue_sin_contar():
    config = t14._config(
        (
            "  quotes: []\n",
            '  quotes:\n    - {product: {gtin: "042100005264"}, shipping: 22.00, '
            "date: 2026-10-10}\n",
        )
    )
    oferta = dataclasses.replace(
        t14._oferta_b1(weightKg="8", gtin=_MENOR), gtins_producto=(_MENOR, _OTRO)
    )
    amazon = _canal(_registro(oferta, configuracion=config), Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO


# =========================================================================================
# Tipos estrictos (DEC-238) y mensajes sin datos
# =========================================================================================


def test_las_funciones_nuevas_son_estrictas():
    observacion = t14._oferta_b1().observacion
    with pytest.raises(TypeError):
        identificacion.coincidencia(observacion)  # se espera la ObservacionRegistrada
    with pytest.raises(TypeError):
        identificacion.motivos_de_identificacion(t14._oferta_b1(), t14.CONFIG)  # versionada
    with pytest.raises(TypeError):
        identificacion.evitar_siempre(observacion, None)
    with pytest.raises(TypeError):
        identificacion.vendedor_externo({"seller": "externo"})
    with pytest.raises(TypeError):
        ObservacionRegistrada(observacion, None, None, None, identificacion="unconfirmed")


# =========================================================================================
# RNF-1: la introspección de tipos se calcula una vez por anotación (sin cambiar el resultado)
# =========================================================================================


@pytest.mark.parametrize(
    "anotacion",
    [
        int,
        Identificacion | None,
        tuple[str, ...],
        typing.Annotated[dt.datetime, "x"],
        typing.Annotated[int, ["no", "hashable"]],
    ],
)
def test_tipo_y_origen_es_igual_a_sin_annotated_y_get_origin(anotacion):
    limpio = _tipos.sin_annotated(anotacion)
    esperado = (limpio, typing.get_origin(limpio))
    assert _tipos.tipo_y_origen(anotacion) == esperado
    assert _tipos.tipo_y_origen(anotacion) == esperado  # la segunda vez, de la memoria
