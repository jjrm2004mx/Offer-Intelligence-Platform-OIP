"""T79: lo guardado se sigue leyendo cuando la configuración crece (DEC-363; CTR-06, TAB-01).

Cada evaluación lleva dentro la configuración con que se hizo. Si una deja de leerse, el Detalle,
los avisos, las cargas y el recálculo de esas ofertas fallan: le pasó al tablero de Rocky el 22 de
diciembre de 2026, al instalar la configuración "4".

Si una de estas pruebas falla por un parámetro nuevo, hazlo opcional o pide un ``schemaVersion``
nuevo: lo que ya está en la base no lo trae. Un dato nuevo de la entrada va en ``CAMPOS_AGREGADOS``.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest

from config_v4 import configuracion_v4
from configurable_datos import AL, NIVELES, Tablero
from configuracion_guardada import (
    ENTRADA,
    MUESTRAS,
    como_ese_dia,
    esquema,
    forma,
    parametros,
    se_lee,
)
from oip.configurable.impacto import Simulador
from oip.configurable.recalculo import Recalculador
from oip.configurable.servicio import Configurador
from oip.configuracion import Configuracion, datos_de_configuracion
from oip.evaluacion._canonico import ErrorSerializacion, a_json, desde_json
from oip.evaluacion.contexto import ContextoEvaluacion
from oip.persistencia.ensamblador import recalcular
from oip.web.acceso import generar_token, linea_usuario
from test_t79_vistas_configuracion import CLAVE, MIN, Sitio

MUY = "levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct"
cada_muestra = pytest.mark.parametrize("muestra", MUESTRAS)


def _evaluado_ese_dia(muestra: str) -> Tablero:
    """Las cinco ofertas de prueba, guardadas como lo hacía el código de ese día."""
    t = Tablero()
    t.reescribir(
        "evaluation",
        "input_snapshot",
        lambda entrada: como_ese_dia(entrada["configuracion"]["contenido"], muestra),
    )
    return t


# --- La configuración sola -------------------------------------------------------------------


def _solo_agrega_nulos(guardado: Any, escrito: Any) -> bool:
    if isinstance(guardado, dict):
        return guardado.keys() <= escrito.keys() and all(
            _solo_agrega_nulos(guardado[k], v) if k in guardado else v is None
            for k, v in escrito.items()
        )
    if isinstance(guardado, list):
        return len(guardado) == len(escrito) and all(map(_solo_agrega_nulos, guardado, escrito))
    return bool(guardado == escrito)


@cada_muestra
def test_cada_configuracion_que_se_ha_guardado_se_lee(muestra):
    guardado = json.loads(MUESTRAS[muestra])
    leida = desde_json(MUESTRAS[muestra], Configuracion)
    assert (leida.version, leida.schema_version) == (muestra, esquema(muestra))
    # Los mismos valores; lo que ese día no existía queda en nulo y no cuenta como escrito.
    assert _solo_agrega_nulos(guardado, json.loads(a_json(leida, Configuracion)))
    assert datos_de_configuracion(leida).keys() == guardado.keys()


def test_las_muestras_cubren_los_cuatro_esquemas_sin_repetir_ninguna_forma():
    assert {esquema(m) for m in MUESTRAS} == {"1", "2", "3", "4"}
    assert len({forma(m) for m in MUESTRAS}) == len(MUESTRAS) == 10


#: Opcionales que las reglas de la configuración sí piden en la última muestra: su esquema es el
#: "4", Home Depot se consulta por SerpApi y un producto necesita su código o su marca y modelo.
SI_SE_PIDEN = {
    "acquisition",
    "acquisition.tracking.sources",
    "acquisition.worker.end_hour",
    "acquisition.worker.start_hour",
    "alerts",
    "categories.*.return_rate",
    "client_search",
    "lists.amazon_restricted_products.*.brand",
    "lists.amazon_restricted_products.*.gtin",
    "lists.amazon_restricted_products.*.model",
    "records",
    "retailers.*.access_mode",
    "retailers.*.active",
    "retailers.*.robots_exception",
    "retailers.*.stealth",
    "retailers.*.terms_reviewed_on",
    "shipping.quotes.*.product.brand",
    "shipping.quotes.*.product.model",
    "trips",
}


def test_un_parametro_opcional_puede_faltar_y_uno_obligatorio_no():
    datos = json.loads(MUESTRAS[max(MUESTRAS)])
    obligatorios, opcionales, pedidos = set(), set(), set()
    for ruta, seccion, nombre, puede_faltar in list(parametros(datos)):
        completa = dict(seccion)
        del seccion[nombre]
        if puede_faltar:
            opcionales.add(ruta)
            if not se_lee(datos):
                pedidos.add(ruta)
        else:
            obligatorios.add(ruta)
            assert not se_lee(datos), ruta
        seccion.clear()
        seccion.update(completa)
    assert pedidos == SI_SE_PIDEN
    assert {"acquisition.amazon.source", "stores.*.garita_km"} <= opcionales - pedidos
    assert {"version", "levels.min_per_unit.amount"} <= obligatorios


def test_un_parametro_desconocido_no_se_acepta():
    datos = json.loads(MUESTRAS[max(MUESTRAS)])
    datos["levels"]["de_otro_dia"] = 1
    with pytest.raises(ErrorSerializacion, match=r"levels: .*sobran \['de_otro_dia'\]"):
        desde_json(json.dumps(datos), Configuracion)


# --- Las ofertas evaluadas con ella ----------------------------------------------------------


@cada_muestra
def test_una_oferta_evaluada_ese_dia_se_lee_y_da_lo_mismo(muestra):
    ese_dia = _evaluado_ese_dia(muestra)
    de_hoy = Tablero().registros()
    for modelo, registro in ese_dia.registros().items():
        assert registro.entrada.configuracion.contenido.schema_version == esquema(muestra)
        assert registro.canales == de_hoy[modelo].canales
        # Repetir la cuenta con sus datos da el mismo resultado (RNF-3).
        assert recalcular(ese_dia.repo, registro.id).coincide, modelo


@cada_muestra
def test_la_vista_previa_y_el_recalculo_incluyen_las_de_ese_dia(muestra):
    movimientos = []
    for t in (Tablero(), _evaluado_ese_dia(muestra)):
        c = Configurador(t.cambios)
        propuesta = c.proponer("compra", t.version.id, {MUY.replace("__", "."): ["60"]}, AL)
        impacto = c.impacto(propuesta.activa, propuesta.edicion.configuracion, AL)
        assert impacto.completo and impacto.fallidas == 0
        movimientos.append([(m.producto, m.antes, m.despues) for m in impacto.movimientos])
        c.guardar(propuesta.activa, propuesta.edicion.configuracion, AL, autor="jesus")
        assert not Recalculador(t.repo, t.cambios, nuevo_id=t.ids).tick(AL + MIN)
        assert t.niveles(AL + MIN) == {**NIVELES, "T-79B": "MUY_RECOMENDABLE"}
    assert movimientos[0] == movimientos[1] != []


@pytest.fixture(scope="module")
def credenciales():
    token, linea_token = generar_token("lector")
    return linea_usuario("jesus", CLAVE), token, linea_token


@pytest.mark.scenario("C12")
@cada_muestra
def test_su_detalle_y_su_articulo_se_ven_igual(tmp_path, credenciales, muestra):
    paginas = []
    for nombre, t in (("hoy", Tablero()), ("ese-dia", _evaluado_ese_dia(muestra))):
        carpeta = tmp_path / nombre
        carpeta.mkdir()
        sitio, registro = Sitio(carpeta, credenciales, t=t), t.registros()["T-79A"]
        rutas = (f"/evaluaciones/{registro.id}", f"/articulos/{registro.id_producto}")
        paginas.append([sitio.abrir(ruta) for ruta in rutas])
    assert paginas[0] == paginas[1]
    assert "Sierra circular sintética" in paginas[0][0]


@cada_muestra
def test_el_historial_compara_y_regresa_a_las_versiones_de_ese_dia(tmp_path, credenciales, muestra):
    t = Tablero()
    t.reescribir("config_version", "content", lambda contenido: como_ese_dia(contenido, muestra))
    # La activa es la de hoy, con otra ganancia mínima por pieza.
    hoy = configuracion_v4(version="2026-12-18.1", levels__min_per_unit__amount=5)
    activa, _ = t.repo.guardar_version_configuracion(hoy, cargada_en=AL - MIN)
    sitio = Sitio(tmp_path, credenciales, t=t)
    pagina = sitio.abrir("/configuracion/historial")
    assert "No se puede comparar" not in pagina and "$5.00" in pagina
    pagina = sitio.abrir(f"/configuracion/historial/{t.version.id}")
    assert "1 valor cambia" in pagina and "Volver a estos valores" in pagina
    formulario = {"version": [str(t.version.id)], "base": [str(activa.id)]}
    sitio.enviar("/configuracion/regresar", formulario, 303)
    contenido = t.cambios.activa(sitio.ahora).configuracion.contenido
    # Vuelve el valor; los parámetros que ese día no existían se quedan como están.
    assert contenido.levels.min_per_unit == t.version.configuracion.contenido.levels.min_per_unit
    assert contenido.schema_version == "4" and contenido.client_search is not None


def test_una_evaluacion_completa_del_primer_dia_se_lee():
    leida = ContextoEvaluacion.desde_json(ENTRADA)
    assert _solo_agrega_nulos(json.loads(ENTRADA), json.loads(leida.a_json()))


def test_a_la_observacion_no_le_puede_faltar_ningun_dato():
    """Ahí no es un parámetro sin escribir: lo que falta cambiaría el resultado (DEC-238)."""
    entrada = json.loads(ENTRADA)
    observacion = entrada["oferta"]["observacion"]
    for nombre, dato in list(observacion.items()):
        del observacion[nombre]
        assert not se_lee(entrada, ContextoEvaluacion), nombre
        observacion[nombre] = dato
    assert se_lee(entrada, ContextoEvaluacion)


# --- Una que de verdad no se puede leer ------------------------------------------------------


def _romper(t: Tablero, modelo: str) -> None:
    mala = str(t.registros()[modelo].id)

    def sin_niveles(entrada: dict[str, Any]) -> None:
        if entrada["id_evaluacion"] == mala:
            del entrada["configuracion"]["contenido"]["levels"]

    t.reescribir("evaluation", "input_snapshot", sin_niveles)


def test_una_evaluacion_ilegible_no_detiene_a_las_demas(caplog):
    t = Tablero()
    ids = {modelo: r.id for modelo, r in t.registros().items()}
    _romper(t, "T-79A")
    with pytest.raises(ErrorSerializacion):
        t.repo.leer_evaluacion(ids["T-79A"])
    with caplog.at_level(logging.WARNING, logger="oip.configurable"):
        contextos = t.cambios.contextos(ids.values())
        assert contextos.keys() == set(ids.values()) - {ids["T-79A"]}
        t.guardar("compra", AL, **{MUY: "60"})
        assert not Recalculador(t.repo, t.cambios, nuevo_id=t.ids).tick(AL + MIN)
    assert t.niveles(AL + MIN) == {**NIVELES, "T-79B": "MUY_RECOMENDABLE"}
    # El log dice qué falta y dónde, sin ningún valor (DEC-181).
    assert len(caplog.messages) == 2
    assert all("faltan ['levels']" in mensaje for mensaje in caplog.messages)


def test_la_vista_previa_dice_cuantas_no_pudo_calcular(tmp_path, credenciales):
    t = Tablero()
    _romper(t, "T-79A")
    impacto = Simulador(t.cambios).medir(t.version.configuracion, AL)
    assert (impacto.total, impacto.revisadas, impacto.fallidas) == (5, 5, 1)
    sitio = Sitio(tmp_path, credenciales, t=t)
    formulario = sitio.llenar("compra", **{MUY: "60"})
    pagina = sitio.enviar("/configuracion/compra/vista-previa", formulario, 200).text
    assert "De tus 5 ofertas, 1 sube de nivel." in pagina
    assert "1 no se pudo calcular: se queda como está." in pagina
