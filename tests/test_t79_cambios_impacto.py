"""T79: qué cambió y qué pasaría con las ofertas (CMP-90, CMP-91; DEC-361, DEC-362).

Lo que se ve antes de guardar tiene que ser lo que queda después: el impacto se compara con lo que
``Recalculador`` guarda. Las cinco ofertas de ``configurable_datos`` tienen el nivel en su docstring
y nada consulta comercios.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from config_v4 import configuracion_v4
from configurable_datos import AL, NIVELES, Tablero
from oip.adquisicion.filtro import cumple_filtro_previo
from oip.catalogos import Nivel, Resultado
from oip.configurable.cambios import comparar, rutas_distintas
from oip.configurable.catalogo import Tabla, secciones, valor_en
from oip.configurable.edicion import editar
from oip.configurable.impacto import (
    Sentido,
    Simulador,
    mueve_la_evaluacion,
    pasan_el_filtro,
)
from oip.configurable.recalculo import Recalculador
from oip.configuracion import (
    ConfiguracionVersionada,
    cargar_configuracion,
    datos_de_configuracion,
)
from oip.evaluacion.reevaluacion import con_otra_configuracion

D = Decimal
RAIZ = Path(__file__).resolve().parent.parent
BASE = configuracion_v4()
NIVEL = "levels__thresholds__{}__{}"
DESCUENTO = "min_real_discount_pct"
GANANCIA = "min_adjusted_margin_pct"


def _con(**cambios) -> ConfiguracionVersionada:
    return configuracion_v4(version="2026-12-18.T2", **cambios)


def _umbral(nivel: str, cual: str, valor: float) -> dict[str, float]:
    return {NIVEL.format(nivel, cual): valor}


def _cambios(antes: ConfiguracionVersionada, despues: ConfiguracionVersionada):
    return comparar(antes.contenido, despues.contenido)


# --- Qué cambió ------------------------------------------------------------------------------


def test_dos_versiones_iguales_no_tienen_cambios():
    assert _cambios(BASE, _con()) == ()
    assert rutas_distintas(BASE.contenido, _con().contenido) == frozenset()


def test_un_cambio_se_lee_con_el_nombre_de_la_pantalla():
    otra = _con(
        **_umbral("COMPRAR_YA", GANANCIA, 60),
        levels__min_per_unit__amount=12.5,
        alerts__no_repeat_hours=48,
        taxes__private_sellers_exempt=False,
    )
    leidos = {c.nombre: (c.seccion, c.antes, c.despues) for c in _cambios(BASE, otra)}
    assert leidos == {
        "Comprar ya: ganancia mínima": ("compra", "50\u00a0%", "60\u00a0%"),
        "Ganancia mínima en dólares": ("compra", "$10.00", "$12.50"),
        "Particulares sin impuesto": ("costos", "Sí", "No"),
        "No repetir en": ("avisos", "24\u00a0h", "48\u00a0h"),
    }
    # En el orden de las pantallas.
    assert [c.seccion for c in _cambios(BASE, otra)] == ["compra", "compra", "costos", "avisos"]


def test_de_una_lista_importa_que_entro_y_que_salio():
    antes = _con(lists__luxury_brands=["Uno", "Dos", "Tres"])
    despues = _con(lists__luxury_brands=["Dos", "Tres", "Cuatro", "Cinco", "Seis", "Siete"])
    (cambio,) = _cambios(antes, despues)
    assert cambio.antes == "3 en la lista"
    assert cambio.despues == "6: se agregó Cuatro, Cinco, Seis y 1 más; se quitó Uno"
    (cambio,) = _cambios(antes, _con(lists__luxury_brands=["Tres", "Dos", "Uno"]))
    assert cambio.despues == "3: otro orden"
    (cambio,) = _cambios(_con(lists__luxury_brands=[]), antes)
    assert (cambio.antes, cambio.despues) == ("Ninguno", "3: se agregó Uno, Dos, Tres")


def test_lo_que_solo_cambia_por_archivo_tiene_nombre_y_no_ensena_lo_privado():
    otra = _con(
        acquisition__authorized_host="OTRO-EQUIPO",
        alerts__telegram__chat_id=-100200300,
        acquisition__rate__per_minute=4,
        retailers__homedepot__active=True,
        retailers__homedepot__terms_reviewed_on=dt.date(2026, 12, 16),
        acquisition__recheck_timeout_s=400,
    )
    cambios = _cambios(BASE, otra)
    leidos = {c.nombre: (c.antes, c.despues) for c in cambios}
    assert leidos["Home Depot: encendido"] == ("No", "Sí")
    assert leidos["Home Depot: términos revisados"] == ("Sin dato", "16 de diciembre de 2026")
    assert leidos["Consultas por minuto"] == ("6", "4")
    assert leidos["Chat de Telegram"][1] == "Uno nuevo (no se muestra)"
    assert leidos["acquisition.recheck_timeout_s"] == ("300", "400")  # sin nombre: su ruta
    assert {c.seccion for c in cambios} == {""}
    todo = " ".join(f"{a} {d}" for a, d in leidos.values())
    assert "100200300" not in todo and "OTRO-EQUIPO" not in todo


def test_el_peso_que_se_cotiza_no_se_cuenta_aparte():
    seccion = next(s for s in secciones(BASE.contenido) if s.slug == "costos")
    ultimo = len(BASE.contenido.shipping.weight_bands) - 1
    clave = f"shipping.weight_bands.{ultimo}.max_kg"
    edicion = editar(seccion, BASE.contenido, {clave: ["33"]}, "v", "tablero")
    (cambio,) = comparar(BASE.contenido, edicion.configuracion.contenido)
    assert cambio.clave == clave


def test_una_seccion_que_solo_tiene_una_de_las_dos_va_en_un_renglon():
    """El historial de Rocky empieza con versiones del esquema "1", sin viajes ni avisos."""
    vieja = cargar_configuracion(RAIZ / "tests" / "fixtures" / "config" / "base.yaml")
    for antes, despues, textos in (
        (vieja, BASE, ("No estaba", "Se agregó")),
        (BASE, vieja, ("Estaba", "Se quitó")),
    ):
        cambios = _cambios(antes, despues)
        enteras = {c.nombre for c in cambios if (c.antes, c.despues) == textos}
        assert {
            "Viajes",
            "Tiendas",
            "Avisos",
            "Búsqueda automática",
            "Búsquedas de clientes",
        } <= enteras
        nuevas = ("trips.", "alerts.", "acquisition.", "client_search.", "stores.")
        assert not [c.clave for c in cambios if c.clave.startswith(nuevas)]


def test_un_cambio_de_cada_campo_se_puede_leer():
    """Cualquier campo del catálogo, al cambiar, da un renglón con su nombre."""
    from oip.configurable.catalogo import Tipo

    for seccion in secciones(BASE.contenido):
        for campo in seccion.campos():
            if campo.minimo is None or campo.tipo is Tipo.HORAS:
                continue
            valor = valor_en(datos_de_configuracion(BASE.contenido), campo.ruta)
            for otro in (campo.minimo, campo.maximo, (valor or 0) + 1):
                texto = {campo.clave: [format(D(otro), "f")]}
                edicion = editar(seccion, BASE.contenido, texto, "v", "tablero")
                if edicion.valida and D(otro) != (D(valor) if valor is not None else None):
                    (cambio,) = comparar(BASE.contenido, edicion.configuracion.contenido)
                    assert cambio.nombre == campo.nombre and cambio.antes != cambio.despues
                    break


# --- Qué mueve una evaluación ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("rutas", "mueve"),
    [
        ({"levels.min_per_unit.amount"}, True),
        ({"categories.tools.return_rate.pct"}, True),
        ({"stores.tp-cv.max_units_per_customer"}, True),
        ({"records.local_recalibration.min_sales"}, True),
        ({"stores.tp-cv.garita_km"}, False),
        ({"records.visit_history_days"}, False),
        ({"trips.mxn_per_km", "alerts.no_repeat_hours"}, False),
        ({"acquisition.tracking.every_hours", "client_search.max_candidates"}, False),
        ({"alerts.no_repeat_hours", "taxes.locations.tp-cv.rate"}, True),
        (set(), False),
    ],
)
def test_que_parametros_mueven_una_evaluacion(rutas, mueve):
    assert mueve_la_evaluacion(rutas) is mueve


def test_lo_que_no_mueve_la_evaluacion_de_verdad_no_la_mueve():
    """Cada campo que se declara aparte se lleva a otro valor: las ofertas dan exactamente lo mismo.
    Si un parámetro de estos empezara a contar en el motor, esta prueba lo dice."""
    from oip.configurable.catalogo import Tipo

    tablero = Tablero()
    contextos = dict(tablero.registros())
    revisados = 0
    for seccion in secciones(BASE.contenido):
        formulario = {}
        for campo in seccion.campos():
            if mueve_la_evaluacion([campo.clave]) or campo.tipo not in (
                Tipo.ENTERO,
                Tipo.DECIMAL,
                Tipo.MONTO,
                Tipo.PORCENTAJE,
            ):
                continue
            for otro in (campo.maximo, campo.minimo):
                prueba = {campo.clave: [format(otro, "f")]}
                if editar(seccion, BASE.contenido, prueba, "v", "tablero").valida:
                    formulario |= prueba
                    break
        edicion = editar(seccion, BASE.contenido, formulario, "v", "tablero")
        if not edicion.valida:  # dos valores en orden: uno por uno
            formulario = dict([next(iter(formulario.items()))])
            edicion = editar(seccion, BASE.contenido, formulario, "v", "tablero")
        if not formulario:
            continue
        revisados += len(formulario)
        for registro in contextos.values():
            assert (
                con_otra_configuracion(
                    registro,
                    edicion.configuracion,
                    99,
                    id_evaluacion=tablero.ids(),
                    ahora=AL,
                )
                is None
            ), (seccion.slug, sorted(formulario))
    assert revisados > 30


# --- El impacto ------------------------------------------------------------------------------


def _medir(tablero: Tablero, nueva: ConfiguracionVersionada, **opciones):
    return Simulador(tablero.cambios, **opciones).medir(nueva, AL)


def _movidas(impacto) -> dict[str, tuple[str, str, str]]:
    return {
        m.producto.removeprefix("MarcaT "): (m.antes.value, m.despues.value, m.sentido)
        for m in impacto.movimientos
    }


def test_las_ofertas_de_prueba_estan_donde_dice_su_docstring():
    assert Tablero().niveles() == NIVELES


def test_con_los_mismos_valores_nada_se_mueve():
    impacto = _medir(Tablero(), _con())
    assert impacto.movimientos == () and impacto.completo and impacto.fallidas == 0
    assert impacto.total == impacto.revisadas == 5
    assert impacto.antes == impacto.despues
    assert impacto.antes[Nivel.RECOMENDABLE] == 1 and impacto.antes[Resultado.DESCARTADA] == 1
    assert impacto.ganancia_antes == impacto.ganancia_despues > 0


def test_bajar_lo_que_pide_un_nivel_sube_ofertas_y_avisa_solo_de_las_que_suben():
    impacto = _medir(
        Tablero(),
        _con(**_umbral("COMPRAR_YA", DESCUENTO, 70), **_umbral("MUY_RECOMENDABLE", DESCUENTO, 60)),
    )
    assert _movidas(impacto) == {
        "T-79A": ("MUY_RECOMENDABLE", "COMPRAR_YA", Sentido.SUBE),
        "T-79B": ("RECOMENDABLE", "MUY_RECOMENDABLE", Sentido.SUBE),
    }
    assert impacto.cuantas(Sentido.SUBE) == 2 and impacto.cuantas(Sentido.BAJA) == 0
    assert impacto.avisos == 2
    # El taladro sube de nivel y su tope de primera compra pasa de 3 a 5 piezas (RN-005 §4).
    assert impacto.ganancia_antes == D("435.01") and impacto.ganancia_despues == D("518.21")


def test_pedir_mas_baja_ofertas_y_quita_su_ganancia_posible():
    impacto = _medir(Tablero(), _con(**_umbral("VIGILAR", DESCUENTO, 49)))
    assert _movidas(impacto) == {"T-79C": ("VIGILAR", "SIN_NIVEL", Sentido.BAJA)}
    assert impacto.avisos == 0
    tablero = Tablero()
    (vigilar,) = (o for o in tablero.cambios.ofertas(AL) if o.nivel is Nivel.VIGILAR)
    assert impacto.ganancia_antes - impacto.ganancia_despues == vigilar.ganancia


def test_una_que_entra_a_vigilar_no_avisa():
    """Vigilar solo sale en el tablero; Recomendable va en el resumen y sí cuenta como aviso."""
    impacto = _medir(
        Tablero(),
        _con(**_umbral("VIGILAR", DESCUENTO, 40), **_umbral("VIGILAR", GANANCIA, 10)),
    )
    assert _movidas(impacto) == {"T-79D": ("SIN_NIVEL", "VIGILAR", Sentido.SUBE)}
    assert impacto.avisos == 0
    assert impacto.ganancia_despues > impacto.ganancia_antes


def test_las_movidas_van_primero_las_que_suben_y_las_de_mejor_nivel():
    impacto = _medir(
        Tablero(),
        _con(
            **_umbral("COMPRAR_YA", DESCUENTO, 75),
            **_umbral("RECOMENDABLE", DESCUENTO, 65),
            **_umbral("MUY_RECOMENDABLE", DESCUENTO, 70),
        ),
    )
    assert list(_movidas(impacto)) == ["T-79A", "T-79B"]
    assert _movidas(impacto)["T-79B"][2] == Sentido.BAJA


def test_lo_que_se_ve_antes_es_lo_que_queda_despues():
    """El mismo cálculo: el impacto y lo que ``oip-ingesta`` guarda dan lo mismo."""
    tablero = Tablero()
    escrito = {
        "levels__thresholds__COMPRAR_YA__min_real_discount_pct": "70",
        "levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct": "60",
        "levels__min_per_unit__amount": "70",
    }
    ahora = AL + dt.timedelta(minutes=1)
    version = tablero.guardar("compra", ahora, **escrito)
    impacto = Simulador(tablero.cambios).medir(version.configuracion, ahora)
    assert impacto.movimientos
    Recalculador(tablero.repo, tablero.cambios, nuevo_id=tablero.ids).tick(
        ahora + dt.timedelta(minutes=1)
    )
    despues = tablero.cambios.ofertas(ahora + dt.timedelta(minutes=2))
    from collections import Counter

    assert impacto.despues == Counter(o.nivel or o.resultado for o in despues)
    assert impacto.ganancia_despues == sum(
        (o.ganancia for o in despues if o.nivel is not None), D(0)
    )


def test_si_no_alcanza_el_tiempo_lo_dice():
    reloj = iter(range(0, 1000, 2))
    impacto = _medir(
        Tablero(), _con(), limite_s=3.0, por_lote=2, cronometro=lambda: float(next(reloj))
    )
    assert not impacto.completo
    assert (impacto.total, impacto.revisadas) == (5, 2)
    assert sum(impacto.antes.values()) == 2


def test_los_datos_de_una_oferta_se_leen_una_vez():
    tablero = Tablero()
    pedidas: list[int] = []
    original = tablero.cambios.contextos

    def contextos(ids):
        pedidas.append(len(ids))
        return original(ids)

    repo = SimpleNamespace(ofertas=tablero.cambios.ofertas, contextos=contextos)
    simulador = Simulador(repo, por_lote=10)
    primero = simulador.medir(_con(**_umbral("VIGILAR", DESCUENTO, 49)), AL)
    segundo = simulador.medir(_con(**_umbral("VIGILAR", DESCUENTO, 49)), AL)
    assert pedidas == [5] and primero == segundo
    # Con poca memoria se vuelven a leer, sin cambiar el resultado.
    chico = Simulador(repo, por_lote=10, en_memoria=2)
    assert chico.medir(_con(), AL).revisadas == 5
    assert chico.medir(_con(), AL).fallidas == 0
    assert pedidas == [5, 5, 3]


def test_una_oferta_que_no_se_puede_calcular_se_cuenta_aparte():
    tablero = Tablero()
    repo = SimpleNamespace(ofertas=tablero.cambios.ofertas, contextos=lambda ids: {})
    impacto = Simulador(repo).medir(_con(**_umbral("VIGILAR", DESCUENTO, 49)), AL)
    assert impacto.fallidas == 5 and impacto.completo and impacto.movimientos == ()


# --- Recalcular una oferta -------------------------------------------------------------------


def test_recalcular_usa_los_mismos_datos_y_solo_da_registro_si_algo_cambia():
    tablero = Tablero()
    registro = tablero.registros()["T-79B"]
    nada = con_otra_configuracion(registro, _con(), 2, id_evaluacion=tablero.ids(), ahora=AL)
    assert nada is None
    nueva = con_otra_configuracion(
        registro,
        _con(**_umbral("MUY_RECOMENDABLE", DESCUENTO, 60)),
        2,
        id_evaluacion=tablero.ids(),
        ahora=AL,
    )
    assert nueva.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert nueva.id != registro.id and nueva.id_version_configuracion == 2
    assert nueva.evaluado_en == AL
    # Los datos con los que se decidió son los de antes.
    assert nueva.entrada.instante == registro.entrada.instante
    assert nueva.entrada.oferta == registro.entrada.oferta
    assert nueva.entrada.historial == registro.entrada.historial


# --- El filtro previo de lo descubierto ------------------------------------------------------


def _descubierto(descuento, categoria="tools", comercio="homedepot"):
    return SimpleNamespace(
        comercio=SimpleNamespace(codigo=comercio),
        categoria_oip=None if categoria is None else SimpleNamespace(codigo=categoria),
        descuento=None if descuento is None else SimpleNamespace(valor=D(descuento)),
        precio_actual=SimpleNamespace(valor=D(10)),
    )


def test_cuantos_descubiertos_pasarian_el_filtro():
    clave = "acquisition__discovery__homedepot"
    lista = [
        _descubierto("55"),
        _descubierto("40"),
        _descubierto("39.9"),
        _descubierto(None),
        _descubierto("90", categoria="toys"),
        _descubierto("90", categoria=None),
    ]

    def cuantos(minimo):
        filtro = {
            "categories": ["tools"],
            "prefilter_min_discount_pct": minimo,
            "urls": {},
            "source": "external",
        }
        return pasan_el_filtro(lista, _con(**{clave: filtro}).contenido)

    assert [cuantos(m) for m in (0, 39, 40, 41, 56)] == [5, 5, 4, 3, 2]


def test_el_filtro_previo_es_uno_solo():
    """``oip-ingesta`` y la vista previa usan la misma regla (DEC-382, DEC-384)."""
    contenido = BASE.contenido
    # Walmart no tiene descubrimiento configurado.
    assert not cumple_filtro_previo(contenido, "walmart", D(90), D(10))
    assert cumple_filtro_previo(contenido, "homedepot", D(90), D(10))


def test_ninguna_tabla_se_queda_sin_nombre_de_renglon():
    for seccion in secciones(BASE.contenido):
        for grupo in seccion.grupos:
            for pieza in grupo.piezas:
                if isinstance(pieza, Tabla):
                    assert all(fila.titulo for fila in pieza.filas), pieza.titulo
