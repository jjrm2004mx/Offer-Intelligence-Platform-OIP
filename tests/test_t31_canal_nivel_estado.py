"""Pruebas del developer para T31: ``canal_elegido`` y ``nivel`` coherentes con el estado
(REQ-2026-0001 v2.9 §7, §3.2.1 y §3.2.2; S-30; DEC-306 y DEC-309; design.md §10.6).

- DEC-306: el registro lleva canal elegido solo con ``NIVEL_ASIGNADO`` o ``SIN_NIVEL``. El
  motor lo deja nulo en una descartada, de solo referencia o en revisión manual (B19, B5) y
  ``RegistroEvaluacion`` lo exige (``ValueError``).
- DEC-309: ``EvaluacionCanal`` rechaza un canal ``POR_REVISAR`` con ``nivel``; su
  ``nivel_calculado`` (informativo) sigue permitido.
- Lectura de un registro guardado antes de T31 (decisión de lectura para G4): una fila de una
  descartada con ``chosen_channel`` se lee con canal elegido nulo, se recalcula igual
  (coincide) y la fila no se reescribe.

Fixtures sintéticos: los de B1 y B19 de ``test_t14_canales``, ``test_t19_revision_manual`` y
``test_t22_tester`` (comercios de example.com). Ninguna prueba abre una URL; el instante es
explícito; los ids son deterministas.
"""

from __future__ import annotations

import dataclasses

import pytest

import test_t14_canales as t14
import test_t19_revision_manual as t19
from oip.catalogos import Canal, EstadoCanal, Motivo, Nivel, Resultado
from oip.evaluacion import eleccion
from oip.evaluacion.contexto import CON_CANAL_ELEGIDO, EvaluacionCanal
from oip.persistencia import tablas
from oip.persistencia.ensamblador import recalcular
from test_t22_tester import (
    SIERRA,
    T0,
    Carga,
    _config_restringida,
    _historial_b1,
)
from test_t22_tester import _oferta_b1 as _oferta_b1_archivo

_MENSAJE_306 = "canal_elegido: solo con NIVEL_ASIGNADO o SIN_NIVEL (DEC-306)"
_MENSAJE_309 = "un canal por revisar no tiene nivel, solo nivel_calculado (DEC-309)"


def _b19():
    oferta = t14._oferta_b1(
        gtin=None, price={"current": "35.70", "currency": "USD"}, **t19._ASIENTO
    )
    return t19._registro(oferta, configuracion=t14._config(t19._EVITAR))


def _elegido_sin_dec306(registro) -> Canal | None:
    """El canal que la elección (CMP-15) da con los canales del registro."""
    desempate = registro.entrada.configuracion.contenido.levels.channel_tiebreak_pct
    return eleccion.elegir(registro.canales, desempate).canal_elegido


# =========================================================================================
# DEC-306 — El motor deja el canal elegido nulo fuera de NIVEL_ASIGNADO y SIN_NIVEL
# =========================================================================================


@pytest.mark.scenario("B19")
def test_b19_descartada_por_evitar_sin_canal_elegido():
    """B19 (regresión de T19-tester-4): `DESCARTADA · EVITAR`, sin canal elegido ni aviso,
    aunque sus canales tienen nivel y la elección habría dado uno."""
    registro = _b19()
    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivos == (Motivo.EVITAR,)
    assert registro.motivo_principal is Motivo.EVITAR
    assert registro.canal_elegido is None
    assert registro.nivel_aviso is None and registro.canal_aviso is None
    # Los canales conservan sus números y su nivel; solo el registro no lleva canal elegido.
    assert _elegido_sin_dec306(registro) is not None
    assert any(c.nivel is not None for c in registro.canales)


def test_revision_manual_sin_canal_elegido():
    """B5 (`COINCIDENCIA NO CONFIRMADA`): `REVISION_MANUAL` sin canal elegido; el canal local
    conserva su nivel."""
    registro = t19._registro(t14._oferta_b1(gtin=None, model=None))
    assert registro.resultado is Resultado.REVISION_MANUAL
    assert registro.canal_elegido is None
    assert _elegido_sin_dec306(registro) is not None


def test_nivel_asignado_conserva_el_canal_elegido():
    """B1: `NIVEL_ASIGNADO` sigue con su canal elegido."""
    registro = t19._registro(t14._oferta_b1())
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is _elegido_sin_dec306(registro)
    assert registro.canal_elegido is not None


def test_los_resultados_con_canal_elegido_son_nivel_asignado_y_sin_nivel():
    assert CON_CANAL_ELEGIDO == {Resultado.NIVEL_ASIGNADO, Resultado.SIN_NIVEL}


# =========================================================================================
# DEC-306 — Invariante de RegistroEvaluacion
# =========================================================================================


@pytest.mark.parametrize("canal", list(Canal))
def test_una_descartada_con_canal_elegido_da_value_error(canal):
    registro = _b19()
    with pytest.raises(ValueError) as error:
        dataclasses.replace(registro, canal_elegido=canal)
    # El mensaje no lleva datos: ni el canal ni nada del registro.
    assert str(error.value) == _MENSAJE_306


@pytest.mark.parametrize("canal", list(Canal))
def test_una_revision_manual_con_canal_elegido_da_value_error(canal):
    registro = t19._registro(t14._oferta_b1(gtin=None, model=None))
    with pytest.raises(ValueError) as error:
        dataclasses.replace(registro, canal_elegido=canal)
    assert str(error.value) == _MENSAJE_306


def test_solo_referencia_con_canal_elegido_da_value_error():
    registro = dataclasses.replace(
        _b19(),
        resultado=Resultado.SOLO_REFERENCIA,
        motivo_principal=Motivo.SOLO_REFERENCIA,
        motivos=(Motivo.SOLO_REFERENCIA,),
    )
    assert registro.canal_elegido is None
    with pytest.raises(ValueError, match="DEC-306"):
        dataclasses.replace(registro, canal_elegido=Canal.AMAZON)


def test_sin_nivel_puede_llevar_canal_elegido():
    """DEC-306 permite canal elegido con `SIN_NIVEL` (la invariante no lo exige ni lo
    prohíbe)."""
    registro = dataclasses.replace(
        t19._registro(t14._oferta_b1()),
        resultado=Resultado.SIN_NIVEL,
        nivel_aviso=None,
        canal_aviso=None,
    )
    assert registro.canal_elegido is not None
    assert dataclasses.replace(registro, canal_elegido=None).canal_elegido is None


# =========================================================================================
# DEC-309 — EvaluacionCanal rechaza POR_REVISAR con nivel
# =========================================================================================


@pytest.mark.parametrize("canal", list(Canal))
@pytest.mark.parametrize("nivel", list(Nivel))
def test_un_canal_por_revisar_con_nivel_da_value_error(canal, nivel):
    with pytest.raises(ValueError) as error:
        EvaluacionCanal(canal, EstadoCanal.POR_REVISAR, nivel=nivel, nivel_calculado=nivel)
    assert str(error.value) == _MENSAJE_309


def test_un_canal_por_revisar_con_solo_nivel_calculado_es_valido():
    canal = EvaluacionCanal(Canal.AMAZON, EstadoCanal.POR_REVISAR, nivel_calculado=Nivel.COMPRAR_YA)
    assert canal.nivel is None and canal.nivel_calculado is Nivel.COMPRAR_YA


def test_un_canal_disponible_con_nivel_sigue_siendo_valido():
    canal = EvaluacionCanal(
        Canal.LOCAL, EstadoCanal.DISPONIBLE, nivel=Nivel.VIGILAR, nivel_calculado=Nivel.VIGILAR
    )
    assert canal.nivel is Nivel.VIGILAR


def test_un_canal_por_revisar_con_nivel_no_se_arma_desde_json():
    """La invariante vale también al leer el JSON canónico (CTR-06)."""
    texto = EvaluacionCanal(
        Canal.AMAZON, EstadoCanal.POR_REVISAR, nivel_calculado=Nivel.VIGILAR
    ).a_json()
    assert '"nivel": null' in texto or '"nivel":null' in texto
    with pytest.raises(ValueError, match="DEC-309"):
        EvaluacionCanal.desde_json(texto.replace('"nivel":null', '"nivel":"VIGILAR"'))


# =========================================================================================
# Registro guardado antes de T31: se lee y se recalcula (CTR-06, RNF-3)
# =========================================================================================


def _b19_guardado():
    """B19 por el cargador real (`avoid_always` con marca + modelo de la sierra de B1): la
    carga guarda la evaluación `DESCARTADA` y devuelve la fila de TAB-10."""
    lista = f"{{brand: {SIERRA['brand']}, model: {SIERRA['model']}}}"
    c = Carga(_config_restringida("avoid_always", lista))
    c.cargar("b19.jsonl", *_historial_b1(), _oferta_b1_archivo(), en=T0)
    id_obs = c.id_obs(_oferta_b1_archivo())
    (fila,) = [
        f
        for f in c.repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["offer_observation_id"] == id_obs
    ]
    return c, fila


def test_la_carga_guarda_una_descartada_sin_chosen_channel():
    c, fila = _b19_guardado()
    assert fila["result"] == Resultado.DESCARTADA.value
    assert fila["chosen_channel"] is None
    assert recalcular(c.repo, fila["id"]).coincide is True


@pytest.mark.parametrize("canal", list(Canal))
def test_un_registro_viejo_de_una_descartada_con_canal_elegido_se_lee_y_se_recalcula(canal):
    """Una fila guardada antes de T31 (la descartada con `chosen_channel`) se lee con canal
    elegido nulo (DEC-306), sin `ValueError`; recalcular coincide y no reescribe la fila."""
    c, fila = _b19_guardado()
    fila["chosen_channel"] = canal.value  # la fila como la guardaba el motor antes de T31
    leido = c.repo.leer_evaluacion(fila["id"])
    assert leido.resultado is Resultado.DESCARTADA
    assert leido.canal_elegido is None
    resultado = recalcular(c.repo, fila["id"])
    assert resultado.coincide is True
    assert resultado.diferencias == ()
    assert fila["chosen_channel"] == canal.value


def test_un_registro_viejo_con_un_codigo_de_canal_invalido_sigue_fallando():
    """La lectura de compatibilidad no se traga un código fuera del catálogo."""
    c, fila = _b19_guardado()
    fila["chosen_channel"] = "otro"
    with pytest.raises(ValueError):
        c.repo.leer_evaluacion(fila["id"])


def test_una_fila_nivel_asignado_conserva_su_canal_elegido_al_leerse():
    """B1 por el cargador: la fila `NIVEL_ASIGNADO` vuelve con su canal elegido."""
    c = Carga()
    c.cargar("b1.jsonl", *_historial_b1(), _oferta_b1_archivo(), en=T0)
    id_obs = c.id_obs(_oferta_b1_archivo())
    (fila,) = [
        f
        for f in c.repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["offer_observation_id"] == id_obs
    ]
    assert fila["result"] == Resultado.NIVEL_ASIGNADO.value
    leido = c.repo.leer_evaluacion(fila["id"])
    assert leido.canal_elegido is Canal(fila["chosen_channel"])
    assert recalcular(c.repo, fila["id"]).coincide is True
