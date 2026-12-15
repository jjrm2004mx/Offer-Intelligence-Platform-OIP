"""T56: mensajes de Telegram (CMP-51; guía de estilo §10; design.md §8; DEC-345 20).

Cada tipo de mensaje con su texto exacto, el escenario C6 (un aviso con las dos sucursales,
de punta a punta desde la decisión de T54), el escape de HTML y lo prohibido. Datos
sintéticos con las cifras de B1; ninguna prueba abre la red.
"""

import inspect
import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from oip.avisos import OportunidadParaAviso, TipoDecision, decidir_aviso
from oip.avisos.mensajes import (
    PREFIJO_DESARROLLO,
    AvisoTienda,
    LineaAgrupado,
    LineaResumen,
    MensajeInmediato,
    Resumen,
    SucursalMensaje,
    ViajeMensaje,
    mensaje_agrupado,
    mensaje_inmediato,
    mensaje_resumen,
    mensaje_tienda,
)
from oip.catalogos import Canal, Confianza, EstadoDisponibilidad, ModoCompra, Nivel, Resultado, Zona
from oip.configuracion import cargar_configuracion
from oip.lectura.formato import Momento
from oip.viajes import Recomendacion

RAIZ = Path(__file__).resolve().parents[1]
CONFIG = cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido
TIJUANA = ZoneInfo("America/Tijuana")
AHORA = datetime(2026, 12, 7, 12, 0, tzinfo=TIJUANA)
URL = "https://oip.ejemplo.test"
D = Decimal


def hace(horas):
    return Momento.desde(AHORA - timedelta(hours=horas), TIJUANA, AHORA)


def sucursal(nombre="Chula Vista", confianza=Confianza.ALTA, horas=2, zona=Zona.ZONA_1):
    return SucursalMensaje("homedepot", nombre, zona, confianza, hace(horas))


def b1(**cambios):
    """B1: la sierra en Home Depot, Muy recomendable por Amazon, viaje ir ($79.19 − $55)."""
    base = {
        "evaluacion": 41,
        "nivel": Nivel.MUY_RECOMENDABLE,
        "canal": Canal.AMAZON,
        "cadena": "homedepot",
        "marca": "Makita",
        "modelo": "XSH06",
        "mejor_ganancia": (Canal.AMAZON, D("134.19")),
        "mejor_nivel": Canal.AMAZON,
        "sucursales": (sucursal(),),
        "viaje": ViajeMensaje(Recomendacion.IR, D("79.19"), D("55")),
    }
    base.update(cambios)
    return MensajeInmediato(**base)


B1_ESPERADO = (
    "✅ <b>Muy recomendable</b> · Amazon\n"
    "<b>Makita XSH06</b>\n"
    "Home Depot · Chula Vista (Zona 1) · Confianza Alta · hace 2 h\n"
    "Viaje: ir · ganancia <code>$79.19</code> · costo <code>$55.00</code>\n"
    "Mejor ganancia: Amazon <code>$134.19</code> · Mejor nivel: Amazon\n"
    "⚠️ Revisar retiros antes de comprar\n"
    '<a href="https://oip.ejemplo.test/evaluaciones/41">Abrir en OIP</a>'
)


# --- Aviso inmediato ---------------------------------------------------------------------


def test_inmediato_b1_texto_exacto():
    assert mensaje_inmediato(b1(), url_tablero=URL) == B1_ESPERADO


def test_inmediato_url_con_diagonal_final_y_id_escapado():
    texto = mensaje_inmediato(b1(evaluacion="a/b c"), url_tablero=URL + "/")
    assert '<a href="https://oip.ejemplo.test/evaluaciones/a%2Fb%20c">Abrir en OIP</a>' in texto


def test_inmediato_comprar_ya_con_rayo_y_mejor_nivel_distinto():
    texto = mensaje_inmediato(
        b1(
            nivel=Nivel.COMPRAR_YA,
            canal=Canal.LOCAL,
            mejor_ganancia=(Canal.LOCAL, D("1234.5")),
            mejor_nivel=Canal.AMAZON,
        ),
        url_tablero=URL,
    )
    assert texto.splitlines()[0] == "⚡ <b>Comprar ya</b> · Venta local"
    assert "Mejor ganancia: Venta local <code>$1,234.50</code> · Mejor nivel: Amazon" in texto


def test_inmediato_envio_sin_sucursales_ni_viaje():
    texto = mensaje_inmediato(
        b1(cadena="walmart", sucursales=(), viaje=None), url_tablero=URL
    ).splitlines()
    assert texto[2] == "Walmart en línea"
    assert not any(linea.startswith("Viaje:") for linea in texto)


def test_inmediato_llamar_y_no_confirmado():
    viaje = ViajeMensaje(Recomendacion.IR, D("122.15"), D("55"), llamar=True, no_confirmado=True)
    lineas = mensaje_inmediato(b1(viaje=viaje), url_tablero=URL).splitlines()
    assert (
        "Viaje: ir · ganancia <code>$122.15</code> · costo <code>$55.00</code> · llamar antes de ir"
        in lineas
    )
    assert lineas[-3:-1] == [
        "⚠️ No se pudo confirmar la disponibilidad",
        "⚠️ Revisar retiros antes de comprar",
    ]


def test_inmediato_sucursal_sin_distancia_ni_dato():
    s = SucursalMensaje("homedepot", "Otay", None, None, None)
    texto = mensaje_inmediato(b1(sucursales=(s,)), url_tablero=URL)
    assert "Home Depot · Otay (sin distancia) · Confianza — · —" in texto


def test_inmediato_vigilar_no_se_avisa():
    with pytest.raises(ValueError, match="no se avisa"):
        mensaje_inmediato(b1(nivel=Nivel.VIGILAR), url_tablero=URL)


@pytest.mark.parametrize("url", ["", "javascript:alert(1)", "oip.ejemplo.test", "ftp://x"])
def test_url_del_tablero_invalida(url):
    with pytest.raises(ValueError, match="url_tablero"):
        mensaje_inmediato(b1(), url_tablero=url)


def test_float_en_montos_es_error():
    with pytest.raises(TypeError):
        ViajeMensaje(Recomendacion.IR, 79.19, D("55"))
    with pytest.raises(TypeError):
        b1(mejor_ganancia=(Canal.AMAZON, 134.19))
    with pytest.raises(TypeError):
        LineaAgrupado(Nivel.COMPRAR_YA, "walmart", "A", "B", 10.0)


# --- C6: un aviso por cadena --------------------------------------------------------------


def _oportunidad(evaluacion, tienda, garita_km, confianza):
    return OportunidadParaAviso(
        evaluacion=evaluacion,
        producto="gtin-sierra",
        cadena="homedepot",
        resultado=Resultado.NIVEL_ASIGNADO,
        alert_level=Nivel.MUY_RECOMENDABLE,
        purchase_mode=ModoCompra.TIENDA,
        disponibilidad=EstadoDisponibilidad.IN_STOCK,
        precio=D("29.00"),
        chosen_channel=Canal.AMAZON,
        viaje=Recomendacion.IR,
        tienda=tienda,
        garita_km=D(garita_km),
        confianza=confianza,
    )


@pytest.mark.scenario("C6")
def test_c6_un_aviso_con_las_dos_sucursales_ordenadas_por_garita():
    chula = _oportunidad(41, "hd-chula-vista", "12", Confianza.ALTA)
    national = _oportunidad(42, "hd-national-city", "18", Confianza.MEDIA)
    # Se decide National City primero: el orden del aviso sale de la cercanía a la garita.
    decision = decidir_aviso(national, None, CONFIG, ahora=AHORA, misma_clave=[chula])
    assert decision.tipo is TipoDecision.INMEDIATO
    nombres = {"hd-chula-vista": "Chula Vista", "hd-national-city": "National City"}
    antiguedad = {"hd-chula-vista": 2, "hd-national-city": 5}
    sucursales = tuple(
        SucursalMensaje(
            "homedepot", nombres[s.tienda], Zona.ZONA_1, s.confianza, hace(antiguedad[s.tienda])
        )
        for s in decision.sucursales
    )
    texto = mensaje_inmediato(
        b1(evaluacion=decision.evaluaciones[0], sucursales=sucursales), url_tablero=URL
    )
    assert texto == (
        "✅ <b>Muy recomendable</b> · Amazon\n"
        "<b>Makita XSH06</b>\n"
        "Home Depot · Chula Vista (Zona 1) · Confianza Alta · hace 2 h\n"
        "Home Depot · National City (Zona 1) · Confianza Media · hace 5 h\n"
        "Viaje: ir · ganancia <code>$79.19</code> · costo <code>$55.00</code>\n"
        "Mejor ganancia: Amazon <code>$134.19</code> · Mejor nivel: Amazon\n"
        "⚠️ Revisar retiros antes de comprar\n"
        '<a href="https://oip.ejemplo.test/evaluaciones/41">Abrir en OIP</a>'
    )


# --- Agrupado ----------------------------------------------------------------------------


def test_agrupado_texto_exacto():
    texto = mensaje_agrupado(
        [
            LineaAgrupado(Nivel.COMPRAR_YA, "walmart", "Ninja", "BN701", D("31.4")),
            LineaAgrupado(Nivel.MUY_RECOMENDABLE, "homedepot", "Makita", "XSH06", D("79.19")),
        ],
        url_tablero=URL,
    )
    assert texto == (
        "⚡ 2 oportunidades en la última hora\n"
        "\n"
        "1. ⚡ <b>Comprar ya</b> · Ninja BN701 · Walmart · ganancia <code>$31.40</code>\n"
        "2. ✅ <b>Muy recomendable</b> · Makita XSH06 · Home Depot · ganancia <code>$79.19</code>\n"
        "\n"
        "⚠️ Revisar retiros antes de comprar\n"
        '<a href="https://oip.ejemplo.test/">Ver todas en OIP</a>'
    )


def test_agrupado_de_una_y_vacio():
    linea = LineaAgrupado(Nivel.COMPRAR_YA, "target", "LEGO", None, D("5"))
    assert mensaje_agrupado([linea], url_tablero=URL).startswith(
        "⚡ 1 oportunidad en la última hora\n"
    )
    with pytest.raises(ValueError):
        mensaje_agrupado([], url_tablero=URL)


# --- Resumen -----------------------------------------------------------------------------


def _recomendable(marca, rendimiento, cadena="walmart", en_linea=True):
    return LineaResumen(cadena, marca, "X1", D("31.4"), D("38.24"), D(rendimiento), en_linea)


def test_resumen_texto_exacto_ordenado_por_rendimiento():
    resumen = Resumen(
        hora=time(18, 0),
        recomendables=(
            _recomendable("Ninja", "22.04"),
            _recomendable("Dewalt", "35.55", cadena="homedepot", en_linea=False),
            _recomendable("Sony", "22.04", cadena="bestbuy"),
        ),
        ya_no_recomendadas=(("homedepot", "Makita", "XSH06"),),
        sin_distancia=("Home Depot Otay",),
    )
    assert mensaje_resumen(resumen, url_tablero=URL) == (
        "👍 <b>Resumen 18:00</b> · 3 recomendables\n"
        "\n"
        "1. <b>Dewalt X1</b> · Home Depot\n"
        "   Margen <code>$31.40</code> (38.2 %) · Rinde 35.6 %/mes\n"
        "2. <b>Ninja X1</b> · Walmart en línea\n"
        "   Margen <code>$31.40</code> (38.2 %) · Rinde 22.0 %/mes\n"
        "3. <b>Sony X1</b> · Best Buy en línea\n"
        "   Margen <code>$31.40</code> (38.2 %) · Rinde 22.0 %/mes\n"
        "\n"
        "<b>Ya no recomendado</b>\n"
        "• Makita XSH06 · Home Depot\n"
        "\n"
        "Registra la distancia de Home Depot Otay\n"
        "\n"
        "⚠️ Revisar retiros antes de comprar\n"
        "\n"
        '<a href="https://oip.ejemplo.test/">Ver todas en OIP</a>'
    )


def test_resumen_solo_ya_no_recomendado_a_las_8():
    resumen = Resumen(hora=time(8, 0), ya_no_recomendadas=(("walmart", "Ninja", None),))
    assert mensaje_resumen(resumen, url_tablero=URL) == (
        "👍 <b>Resumen 08:00</b> · 0 recomendables\n"
        "\n"
        "<b>Ya no recomendado</b>\n"
        "• Ninja · Walmart\n"
        "\n"
        '<a href="https://oip.ejemplo.test/">Ver todas en OIP</a>'
    )


def test_resumen_de_una_recomendable_en_singular():
    resumen = Resumen(hora=time(18, 0), recomendables=(_recomendable("Ninja", "1"),))
    assert mensaje_resumen(resumen, url_tablero=URL).startswith(
        "👍 <b>Resumen 18:00</b> · 1 recomendable\n"
    )


# --- Aviso de tienda ---------------------------------------------------------------------


def test_aviso_de_tienda_texto_exacto():
    assert mensaje_tienda(AvisoTienda("Home Depot Chula Vista", 2, 5)) == (
        "🏬 Home Depot Chula Vista: 2 de las últimas 5 visitas con precio distinto al de la página"
    )


@pytest.mark.parametrize(("distintas", "ultimas"), [(0, 5), (6, 5)])
def test_aviso_de_tienda_cuentas_invalidas(distintas, ultimas):
    with pytest.raises(ValueError):
        AvisoTienda("Chula Vista", distintas, ultimas)


# --- Modo desarrollo ---------------------------------------------------------------------


def test_modo_desarrollo_en_todos_los_mensajes():
    mensajes = [
        mensaje_inmediato(b1(), url_tablero=URL, desarrollo=True),
        mensaje_agrupado(
            [LineaAgrupado(Nivel.COMPRAR_YA, "walmart", "A", "B", D("1"))],
            url_tablero=URL,
            desarrollo=True,
        ),
        mensaje_resumen(Resumen(hora=time(8, 0)), url_tablero=URL, desarrollo=True),
        mensaje_tienda(AvisoTienda("Chula Vista", 2, 5), desarrollo=True),
    ]
    assert PREFIJO_DESARROLLO == "🧪 <b>MODO DESARROLLO</b> — datos de prueba"
    for texto in mensajes:
        assert texto.startswith(PREFIJO_DESARROLLO + "\n")
    assert mensajes[0] == PREFIJO_DESARROLLO + "\n" + B1_ESPERADO
    assert not mensaje_inmediato(b1(), url_tablero=URL).startswith("🧪")


# --- Escape y prohibido ------------------------------------------------------------------

_MALO = '<script>alert("x")</script>&'
_ESCAPADO = "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp;"


def test_html_escape_en_todo_texto_variable():
    s = SucursalMensaje("homedepot", _MALO, Zona.ZONA_1, Confianza.ALTA, hace(1))
    textos_generados = [
        mensaje_inmediato(b1(marca=_MALO, sucursales=(s,)), url_tablero=URL),
        mensaje_agrupado(
            [LineaAgrupado(Nivel.COMPRAR_YA, _MALO, _MALO, None, D("1"))], url_tablero=URL
        ),
        mensaje_resumen(
            Resumen(
                hora=time(18, 0),
                recomendables=(LineaResumen(_MALO, _MALO, None, D("1"), D("1"), D("1")),),
                ya_no_recomendadas=((_MALO, _MALO, None),),
                sin_distancia=(_MALO,),
            ),
            url_tablero=URL,
        ),
        mensaje_tienda(AvisoTienda(_MALO, 2, 5)),
    ]
    for texto in textos_generados:
        assert "<script>" not in texto
        assert _ESCAPADO in texto
        # Solo las etiquetas que Telegram acepta en parse_mode=HTML (guía §10.2).
        etiquetas = set(re.findall(r"</?([a-z]+)", texto))
        assert etiquetas <= {"b", "i", "code", "a"}


def test_href_escapado():
    texto = mensaje_inmediato(b1(), url_tablero='https://oip.ejemplo.test/"x')
    assert 'href="https://oip.ejemplo.test/&quot;x/evaluaciones/41"' in texto


def test_ningun_mensaje_lleva_chat_id_token_ni_url_de_comercio():
    # Los mensajes no reciben chat_id ni token: ninguna función los acepta.
    for funcion in (mensaje_inmediato, mensaje_agrupado, mensaje_resumen, mensaje_tienda):
        parametros = set(inspect.signature(funcion).parameters)
        assert not parametros & {"chat_id", "token", "configuracion"}
    textos_generados = [
        mensaje_inmediato(b1(), url_tablero=URL),
        mensaje_agrupado(
            [LineaAgrupado(Nivel.COMPRAR_YA, "walmart", "A", "B", D("1"))], url_tablero=URL
        ),
        mensaje_resumen(
            Resumen(hora=time(18, 0), recomendables=(_recomendable("Ninja", "1"),)),
            url_tablero=URL,
        ),
        mensaje_tienda(AvisoTienda("Chula Vista", 2, 5)),
    ]
    for texto in textos_generados:
        assert "chat_id" not in texto
        assert "bot" not in texto.lower()
        # Las únicas URL están dentro de un href y son del tablero.
        sin_href = re.sub(r'href="[^"]*"', "", texto)
        assert "http" not in sin_href
        assert all(u.startswith(URL) for u in re.findall(r'href="([^"]*)"', texto))
