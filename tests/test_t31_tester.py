"""Pruebas del tester para T31 (PR #79): ``canal_elegido`` y ``nivel`` coherentes con el
estado (REQ-2026-0001 v2.9 §3.2.1, §3.2.2, §7; S-30; DEC-306 y DEC-309; design.md §10.6;
CTR-06 y RNF-3).

Escritas sin partir del código: los resultados esperados se copian del REQ (§3.2.2 y la
tabla "lleva a" de §3.2.3) y de las DEC:

- DEC-306: canal elegido solo con ``NIVEL_ASIGNADO`` o ``SIN_NIVEL``; con cualquier otro
  resultado del catálogo (``RECHAZADA_VALIDACION``, ``DESCARTADA``, ``SOLO_REFERENCIA``,
  ``REVISION_MANUAL``) queda nulo en el motor y ``RegistroEvaluacion`` lo rechaza.
- DEC-309: un canal ``POR_REVISAR`` no tiene ``nivel`` (solo ``nivel_calculado``).
- Lectura de filas viejas (decisión de lectura del developer, a confirmar en G4): la
  compatibilidad no debe tragarse una diferencia real en una fila ``NIVEL_ASIGNADO``.

Fixtures sintéticos de las pruebas existentes (comercios de example.com). Sin red, reloj fijo
(el instante va en el contexto), ids deterministas.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from decimal import Decimal

import pytest

import test_t14_canales as t14
import test_t19_revision_manual as t19
from oip.catalogos import Canal, EstadoCanal, Motivo, Nivel, Resultado
from oip.evaluacion import motor
from oip.evaluacion.contexto import EvaluacionCanal, RegistroEvaluacion
from oip.persistencia import tablas
from oip.persistencia.ensamblador import recalcular
from test_contexto import _contexto
from test_t22_tester import SIERRA, T0, Carga, _config_restringida, _historial_b1
from test_t22_tester import _oferta_b1 as _oferta_b1_archivo

D = Decimal

# REQ §3.2.2 (catálogo de resultados) y DEC-306: los que llevan canal elegido.
_CON_CANAL_REQ = {"NIVEL_ASIGNADO", "SIN_NIVEL"}
_SIN_CANAL_REQ = {"RECHAZADA_VALIDACION", "DESCARTADA", "SOLO_REFERENCIA", "REVISION_MANUAL"}

# REQ §3.2.3, copiado a mano: motivo → "lleva a".
_LLEVA_A_REQ = {
    "EVITAR": "DESCARTADA",
    "MERCADO YA BARATO": "DESCARTADA",
    "SIN CANAL DISPONIBLE": "DESCARTADA",
    "MARGEN NEGATIVO": "DESCARTADA",
    "SOLO REFERENCIA": "SOLO_REFERENCIA",
    "SIN HISTORIAL SUFICIENTE": "REVISION_MANUAL",
    "SIN REFERENCIA DE USADOS": "REVISION_MANUAL",
    "COINCIDENCIA NO CONFIRMADA": "REVISION_MANUAL",
    "VENDEDOR EXTERNO": "REVISION_MANUAL",
    "PARTICULAR": "REVISION_MANUAL",
    "RIESGO DE PROCEDENCIA": "REVISION_MANUAL",
    "DEMANDA DESCONOCIDA": "REVISION_MANUAL",
}

_MENSAJE_306 = "canal_elegido: solo con NIVEL_ASIGNADO o SIN_NIVEL (DEC-306)"
_MENSAJE_309 = "un canal por revisar no tiene nivel, solo nivel_calculado (DEC-309)"


def test_el_catalogo_de_resultados_es_el_de_req_3_2_2():
    """Las pruebas por resultado recorren el catálogo completo de REQ §3.2.2."""
    assert {r.value for r in Resultado} == _CON_CANAL_REQ | _SIN_CANAL_REQ


# =========================================================================================
# DEC-306 en el motor: con cada motivo de §3.2.3 y canales con nivel
# =========================================================================================


def _canales_con_nivel(contexto, avance):
    """Los dos canales disponibles con nivel, margen positivo, ganancia y rendimiento: la
    elección (RN-018) daría Amazon (ganancia 200 contra 100, diferencia de 50 % ≥ 10 %)."""
    canales = (
        EvaluacionCanal(
            Canal.AMAZON,
            EstadoCanal.DISPONIBLE,
            margen_ajustado=D("40.00"),
            nivel=Nivel.COMPRAR_YA,
            nivel_calculado=Nivel.COMPRAR_YA,
            ganancia_total=D("200.00"),
            rendimiento_mensual_pct=D("50.0"),
        ),
        EvaluacionCanal(
            Canal.LOCAL,
            EstadoCanal.DISPONIBLE,
            margen_ajustado=D("20.00"),
            nivel=Nivel.RECOMENDABLE,
            nivel_calculado=Nivel.RECOMENDABLE,
            ganancia_total=D("100.00"),
            rendimiento_mensual_pct=D("40.0"),
        ),
    )
    return dataclasses.replace(avance, canales=canales)


def _sin_cambios(contexto, avance):
    return avance


def _evaluar_con(monkeypatch, motivo: Motivo | None):
    def identificar(contexto, avance):
        if motivo is None:
            return avance
        return dataclasses.replace(avance, motivos=(*avance.motivos, motivo))

    reemplazos = {
        "identificar": identificar,
        # El contexto base no trae historial: sin esto, el paso 4 agrega SIN HISTORIAL.
        "calcular_descuento": _sin_cambios,
        "evaluar_canales": _canales_con_nivel,
        "asignar_nivel": _sin_cambios,
        "calcular_unidades_y_rendimiento": _sin_cambios,
    }
    pasos = tuple(reemplazos.get(p.__name__, p) for p in motor.PASOS)
    monkeypatch.setattr(motor, "PASOS", pasos)
    return motor.evaluar(_contexto())


@pytest.mark.parametrize("motivo", list(Motivo), ids=lambda m: m.value)
def test_el_motor_deja_nulo_el_canal_elegido_con_cada_motivo(monkeypatch, motivo):
    """Con cualquier motivo de §3.2.3 el resultado es su "lleva a" (DESCARTADA,
    SOLO_REFERENCIA o REVISION_MANUAL) y el registro no lleva canal elegido ni aviso, aunque
    los dos canales tienen nivel (DEC-306). Los canales conservan su nivel."""
    registro = _evaluar_con(monkeypatch, motivo)
    assert registro.resultado.value == _LLEVA_A_REQ[motivo.value]
    assert registro.resultado.value in _SIN_CANAL_REQ
    assert registro.canal_elegido is None
    assert registro.nivel_aviso is None and registro.canal_aviso is None
    assert [c.nivel for c in registro.canales] == [Nivel.COMPRAR_YA, Nivel.RECOMENDABLE]


def test_el_motor_sin_motivos_conserva_el_canal_elegido(monkeypatch):
    """Control: sin motivos y con nivel → NIVEL_ASIGNADO con el canal de RN-018 (Amazon) y
    el nivel del aviso más alto (Comprar ya, Amazon; S-33)."""
    registro = _evaluar_con(monkeypatch, None)
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.AMAZON
    assert (registro.nivel_aviso, registro.canal_aviso) == (Nivel.COMPRAR_YA, Canal.AMAZON)


def test_el_motor_en_un_rechazo_no_lleva_canal_elegido():
    """RECHAZADA_VALIDACION (B20 a, precio $0.00): sin canal elegido."""
    registro = t19._registro(t14._oferta_b1(price={"current": "0.00", "currency": "USD"}))
    assert registro.resultado is Resultado.RECHAZADA_VALIDACION
    assert registro.motivo_rechazo == "PRECIO INVÁLIDO"
    assert registro.canal_elegido is None


# =========================================================================================
# B19 y las descartadas / revisión manual reales del motor
# =========================================================================================


def _b19():
    oferta = t14._oferta_b1(
        gtin=None, price={"current": "35.70", "currency": "USD"}, **t19._ASIENTO
    )
    return t19._registro(oferta, configuracion=t14._config(t19._EVITAR))


def _b5():
    return t19._registro(t14._oferta_b1(gtin=None, model=None))


def _b1():
    return t19._registro(t14._oferta_b1())


@pytest.mark.scenario("B19")
def test_b19_tester_descartada_evitar_sin_canal_elegido_y_json_canonico():
    """B19 (REQ): `DESCARTADA`, motivo `EVITAR`. DEC-306: sin canal elegido; en el JSON
    canónico `canal_elegido` es null y el registro hace ida y vuelta idéntico."""
    registro = _b19()
    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.EVITAR
    assert registro.canal_elegido is None
    texto = registro.a_json()
    assert json.loads(texto)["canal_elegido"] is None
    leido = RegistroEvaluacion.desde_json(texto)
    assert leido == registro
    assert leido.a_json() == texto


@pytest.mark.scenario("B5")
def test_b5_tester_revision_manual_sin_canal_elegido_y_json_canonico():
    """B5 (REQ): `REVISION_MANUAL`, `COINCIDENCIA NO CONFIRMADA`; DEC-306: sin canal elegido."""
    registro = _b5()
    assert registro.resultado is Resultado.REVISION_MANUAL
    assert registro.motivo_principal is Motivo.COINCIDENCIA_NO_CONFIRMADA
    assert registro.canal_elegido is None
    assert RegistroEvaluacion.desde_json(registro.a_json()) == registro


@pytest.mark.parametrize("registro_de", [_b19, _b5], ids=["B19", "B5"])
@pytest.mark.parametrize("canal", list(Canal))
def test_el_json_canonico_con_canal_elegido_en_una_descartada_o_revision_se_rechaza(
    registro_de, canal
):
    """La invariante vale al leer el JSON canónico del registro (estricto, DEC-238)."""
    datos = json.loads(registro_de().a_json())
    datos["canal_elegido"] = canal.value
    with pytest.raises(ValueError) as error:
        RegistroEvaluacion.desde_json(json.dumps(datos))
    assert _MENSAJE_306 in str(error.value)


# =========================================================================================
# DEC-306: invariante de RegistroEvaluacion con los seis resultados del catálogo
# =========================================================================================


def _registro_con_resultado(resultado: str) -> RegistroEvaluacion:
    """Un registro válido, sin canal elegido salvo en NIVEL_ASIGNADO, con ``resultado``."""
    b19 = _b19()
    if resultado == "RECHAZADA_VALIDACION":
        return dataclasses.replace(
            b19,
            resultado=Resultado.RECHAZADA_VALIDACION,
            motivo_principal=None,
            motivos=(),
            motivo_rechazo="PRECIO INVÁLIDO",
        )
    if resultado == "DESCARTADA":
        return b19
    if resultado == "SOLO_REFERENCIA":
        return dataclasses.replace(
            b19,
            resultado=Resultado.SOLO_REFERENCIA,
            motivo_principal=Motivo.SOLO_REFERENCIA,
            motivos=(Motivo.SOLO_REFERENCIA,),
        )
    if resultado == "REVISION_MANUAL":
        return _b5()
    if resultado == "SIN_NIVEL":
        return dataclasses.replace(
            _b1(),
            resultado=Resultado.SIN_NIVEL,
            canal_elegido=None,
            nivel_aviso=None,
            canal_aviso=None,
        )
    assert resultado == "NIVEL_ASIGNADO"
    return _b1()


@pytest.mark.parametrize("resultado", sorted(_SIN_CANAL_REQ))
@pytest.mark.parametrize("canal", list(Canal))
def test_con_canal_elegido_fuera_de_nivel_asignado_y_sin_nivel_da_value_error(resultado, canal):
    base = _registro_con_resultado(resultado)
    assert base.resultado.value == resultado
    assert base.canal_elegido is None  # el registro sin canal elegido es válido
    with pytest.raises(ValueError) as error:
        dataclasses.replace(base, canal_elegido=canal)
    mensaje = str(error.value)
    assert mensaje == _MENSAJE_306
    # Sin datos del registro: ni el canal, ni el id, ni la marca o el modelo del producto.
    assert canal.value not in mensaje
    assert str(base.id) not in mensaje
    assert "MarcaAsiento" not in mensaje and SIERRA["brand"] not in mensaje


@pytest.mark.parametrize("canal", list(Canal))
def test_sin_nivel_admite_canal_elegido_o_nulo(canal):
    """DEC-306 permite canal elegido con SIN_NIVEL; nulo también es válido."""
    base = _registro_con_resultado("SIN_NIVEL")
    assert dataclasses.replace(base, canal_elegido=canal).canal_elegido is canal


def test_nivel_asignado_sigue_exigiendo_canal_elegido():
    """REQ §3.2.2: NIVEL_ASIGNADO lleva canal elegido; nulo sigue dando ValueError."""
    base = _registro_con_resultado("NIVEL_ASIGNADO")
    assert base.canal_elegido is not None
    with pytest.raises(ValueError, match="NIVEL_ASIGNADO"):
        dataclasses.replace(base, canal_elegido=None)


# =========================================================================================
# DEC-309: EvaluacionCanal con cada estado y cada nivel
# =========================================================================================


@pytest.mark.parametrize("canal", list(Canal))
@pytest.mark.parametrize("nivel", list(Nivel))
@pytest.mark.parametrize("con_calculado", [False, True])
def test_por_revisar_con_nivel_da_value_error(canal, nivel, con_calculado):
    extra = {"nivel_calculado": nivel} if con_calculado else {}
    with pytest.raises(ValueError) as error:
        EvaluacionCanal(canal, EstadoCanal.POR_REVISAR, nivel=nivel, **extra)
    mensaje = str(error.value)
    assert mensaje == _MENSAJE_309
    assert canal.value not in mensaje and nivel.value not in mensaje


@pytest.mark.parametrize("nivel", list(Nivel))
def test_por_revisar_con_solo_nivel_calculado_y_disponible_con_nivel_son_validos(nivel):
    revisar = EvaluacionCanal(Canal.AMAZON, EstadoCanal.POR_REVISAR, nivel_calculado=nivel)
    assert (revisar.nivel, revisar.nivel_calculado) == (None, nivel)
    disponible = EvaluacionCanal(
        Canal.LOCAL, EstadoCanal.DISPONIBLE, nivel=nivel, nivel_calculado=nivel
    )
    assert disponible.nivel is nivel


def test_un_canal_del_motor_no_pasa_a_por_revisar_con_su_nivel():
    """`dataclasses.replace` también valida: el canal de Amazon de B1 (con nivel) no puede
    quedar por revisar conservando su nivel."""
    (amazon,) = [c for c in _b1().canales if c.canal is Canal.AMAZON]
    assert amazon.nivel is not None
    with pytest.raises(ValueError, match="DEC-309"):
        dataclasses.replace(amazon, estado=EstadoCanal.POR_REVISAR)
    assert dataclasses.replace(amazon, estado=EstadoCanal.POR_REVISAR, nivel=None).nivel is None


def test_el_json_del_registro_con_un_canal_por_revisar_con_nivel_se_rechaza():
    """En el JSON canónico de un registro, un canal POR_REVISAR con nivel no se lee."""
    datos = json.loads(_b5().a_json())
    (amazon,) = [c for c in datos["canales"] if c["canal"] == Canal.AMAZON.value]
    amazon["estado"] = EstadoCanal.POR_REVISAR.value
    amazon["nivel"] = Nivel.VIGILAR.value
    with pytest.raises(ValueError, match="DEC-309"):
        RegistroEvaluacion.desde_json(json.dumps(datos))


def test_ningun_canal_por_revisar_del_motor_lleva_nivel():
    """DEC-309 ("hoy el motor ya lo cumple"): en B1, B5 y B19 ningún canal por revisar
    lleva nivel."""
    for registro in (_b1(), _b5(), _b19()):
        for c in registro.canales:
            if c.estado is EstadoCanal.POR_REVISAR:
                assert c.nivel is None


# =========================================================================================
# Filas guardadas antes de T31 en el repositorio en memoria (CTR-06, RNF-3)
# =========================================================================================


def _fila_de(c: Carga, renglon) -> dict:
    id_obs = c.id_obs(renglon)
    (fila,) = [
        f
        for f in c.repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["offer_observation_id"] == id_obs
    ]
    return fila


def _canales_de(c: Carga, fila) -> list[dict]:
    return [
        f
        for f in c.repo._t(tablas.evaluation_channel).filas  # noqa: SLF001
        if f["evaluation_id"] == fila["id"]
    ]


def _b5_guardado():
    """B5 por el cargador (como test_t19_revision_manual): `REVISION_MANUAL`."""
    c = Carga()
    vieja = _oferta_b1_archivo(extractedAt=(T0 - dt.timedelta(days=120)).isoformat())
    c.cargar("b1-viejo.jsonl", vieja, en=T0 - dt.timedelta(days=120))
    oferta = {k: v for k, v in _oferta_b1_archivo().items() if k not in ("gtin", "model")}
    c.cargar("b5.jsonl", *_historial_b1(), oferta, en=T0)
    return c, _fila_de(c, oferta)


def _b19_guardado():
    lista = f"{{brand: {SIERRA['brand']}, model: {SIERRA['model']}}}"
    c = Carga(_config_restringida("avoid_always", lista))
    c.cargar("b19.jsonl", *_historial_b1(), _oferta_b1_archivo(), en=T0)
    return c, _fila_de(c, _oferta_b1_archivo())


def _b1_guardado():
    c = Carga()
    c.cargar("b1.jsonl", *_historial_b1(), _oferta_b1_archivo(), en=T0)
    return c, _fila_de(c, _oferta_b1_archivo())


@pytest.mark.parametrize("guardado", [_b5_guardado, _b19_guardado], ids=["B5", "B19"])
@pytest.mark.parametrize("canal", list(Canal))
def test_fila_vieja_con_canal_elegido_se_lee_nula_y_recalcula_sin_reescribirse(guardado, canal):
    c, fila = guardado()
    assert fila["result"] in _SIN_CANAL_REQ
    assert fila["chosen_channel"] is None  # T31 ya no lo guarda
    fila["chosen_channel"] = canal.value  # la fila como la guardaba el motor antes de T31
    antes = dict(fila)
    leido = c.repo.leer_evaluacion(fila["id"])
    assert leido.canal_elegido is None
    resultado = recalcular(c.repo, fila["id"])
    assert (resultado.coincide, resultado.diferencias) == (True, ())
    assert fila == antes  # ni leer ni recalcular reescriben la fila


def test_fila_vieja_nivel_asignado_con_otro_canal_elegido_sigue_dando_diferencia():
    """RNF-3: la lectura de compatibilidad solo aplica fuera de NIVEL_ASIGNADO y SIN_NIVEL.
    En B1 una fila con un canal elegido distinto del que da el motor no se oculta:
    recalcular reporta la diferencia en `chosen_channel`."""
    c, fila = _b1_guardado()
    assert fila["result"] == "NIVEL_ASIGNADO"
    original = Canal(fila["chosen_channel"])
    otro = next(k for k in Canal if k is not original)
    fila["chosen_channel"] = otro.value
    assert c.repo.leer_evaluacion(fila["id"]).canal_elegido is otro
    resultado = recalcular(c.repo, fila["id"])
    assert resultado.coincide is False
    assert any(
        "chosen_channel" in str(d) or "canal_elegido" in str(d) for d in resultado.diferencias
    )


def test_fila_vieja_descartada_sigue_validando_el_resto_de_la_fila():
    """La compatibilidad es solo para `chosen_channel`: un `alert_level` en una descartada
    sigue siendo un dato inválido (design.md §10.6: aviso solo con NIVEL_ASIGNADO)."""
    c, fila = _b19_guardado()
    fila["chosen_channel"] = Canal.AMAZON.value
    fila["alert_level"] = Nivel.VIGILAR.value
    fila["alert_channel"] = Canal.AMAZON.value
    with pytest.raises(ValueError):
        c.repo.leer_evaluacion(fila["id"])


def test_fila_con_un_canal_por_revisar_con_nivel_no_se_lee():
    """Documentado en el PR: un POR_REVISAR con `level` guardado es un dato corrupto (el
    motor nunca lo produjo) y su lectura falla con ValueError (DEC-309)."""
    c, fila = _b5_guardado()
    con_nivel = [f for f in _canales_de(c, fila) if f["level"] is not None]
    assert con_nivel, "B5 tiene un canal con nivel"
    con_nivel[0]["state"] = EstadoCanal.POR_REVISAR.value
    with pytest.raises(ValueError, match="DEC-309"):
        c.repo.leer_evaluacion(fila["id"])
