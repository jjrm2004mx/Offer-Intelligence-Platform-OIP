"""T63: botones del bot (CMP-57; DEC-343; guía de estilo §10.2).

Firma HMAC-SHA256 del ``callback_data``, teclado en línea de los avisos de tienda física y
recoger en tienda, y cada botón procesado como captura ``store_visit`` (C9) o re-consulta
(C8). Reutiliza los datos de T59 (B1 en la sucursal ``tp-cv``). Datos sintéticos: ninguna
prueba abre la red, tampoco hacia Telegram.
"""

from __future__ import annotations

import pickle
from uuid import UUID

import pytest

import test_t59_servicio as t59
from oip.avisos.botones import LARGO_DATO, AccionBoton, DatoBoton, FirmaBotones
from oip.avisos.mensajes import (
    BOTON_RECONSULTAR,
    BOTON_REGISTRAR,
    NO_CONFIRMADO,
    mensaje_pedir_visita,
    mensaje_reconsulta,
    mensaje_visita_registrada,
    teclado_tienda,
    teclado_visita,
)
from oip.avisos.servicio import Servicio
from oip.avisos.telegram import Boton, EmisorFalso
from oip.persistencia.avisos import RepositorioAvisosMemoria
from oip.viajes.reconsulta import ReConsultaSinParteA

TOKEN = "123456:" + "A" * 35
OTRO_TOKEN = "123456:" + "B" * 35
EVAL = UUID(int=0x63_0001)
FIRMA = FirmaBotones(TOKEN)


# --- Firma -------------------------------------------------------------------------------


@pytest.mark.parametrize("accion", list(AccionBoton))
def test_firma_ida_y_vuelta_en_39_bytes(accion):
    dato = FIRMA.firmar(DatoBoton(accion, EVAL))
    assert len(dato.encode("utf-8")) == LARGO_DATO == 39  # Telegram admite 64
    assert dato.isascii()
    assert FIRMA.leer(dato) == DatoBoton(accion, EVAL)


def test_firma_es_determinista_y_depende_de_la_accion_y_la_evaluacion():
    a = FIRMA.firmar(DatoBoton(AccionBoton.FOUND, EVAL))
    assert a == FirmaBotones(TOKEN).firmar(DatoBoton(AccionBoton.FOUND, EVAL))
    assert a != FIRMA.firmar(DatoBoton(AccionBoton.NOT_FOUND, EVAL))
    assert a[1:23] != FIRMA.firmar(DatoBoton(AccionBoton.FOUND, UUID(int=2)))[1:23]


def test_un_dato_de_otro_token_no_se_acepta():
    dato = FirmaBotones(OTRO_TOKEN).firmar(DatoBoton(AccionBoton.FOUND, EVAL))
    assert FIRMA.leer(dato) is None


def test_cambiar_la_accion_rompe_la_firma():
    dato = FIRMA.firmar(DatoBoton(AccionBoton.NOT_FOUND, EVAL))
    assert FIRMA.leer("F" + dato[1:]) is None


def test_cambiar_la_evaluacion_rompe_la_firma():
    dato = FIRMA.firmar(DatoBoton(AccionBoton.FOUND, EVAL))
    otro = FIRMA.firmar(DatoBoton(AccionBoton.FOUND, UUID(int=0x63_0002)))
    assert FIRMA.leer(dato[:23] + otro[23:]) is None
    assert FIRMA.leer(otro[:23] + dato[23:]) is None


@pytest.mark.parametrize("posicion", range(LARGO_DATO))
def test_cualquier_caracter_cambiado_se_rechaza(posicion):
    dato = FIRMA.firmar(DatoBoton(AccionBoton.CONFIRMED_BY_CALL, EVAL))
    for nuevo in ("A", "_", "-", "z", "0"):
        if nuevo == dato[posicion]:
            continue
        alterado = dato[:posicion] + nuevo + dato[posicion + 1 :]
        assert FIRMA.leer(alterado) is None


@pytest.mark.parametrize(
    "texto",
    [
        None,
        3,
        b"F" * 39,
        "",
        "F",
        "X" + "A" * 38,  # acción desconocida
        "F" + "A" * 37,  # corto
        "F" + "A" * 39,  # largo
        "F" + "A" * 21 + "=" + "A" * 16,  # relleno
        "F" + "ñ" * 38,  # no ASCII
        "F" + "+" * 38,  # base64 normal, no url
    ],
)
def test_datos_mal_formados_se_rechazan_sin_levantar(texto):
    assert FIRMA.leer(texto) is None


def test_la_firma_no_muestra_ni_serializa_la_clave():
    assert TOKEN not in repr(FIRMA)
    assert "A" * 10 not in str(FIRMA)
    with pytest.raises(TypeError):
        pickle.dumps(FIRMA)


@pytest.mark.parametrize("token", ["", "   ", None, 12])
def test_la_firma_exige_el_token(token):
    with pytest.raises(ValueError):
        FirmaBotones(token)


def test_dato_boton_valida_sus_tipos():
    with pytest.raises(TypeError):
        DatoBoton("F", EVAL)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        DatoBoton(AccionBoton.FOUND, str(EVAL))  # type: ignore[arg-type]


# --- Teclados ----------------------------------------------------------------------------


def test_teclado_de_una_sucursal_lleva_los_dos_botones_de_la_guia():
    ((reconsultar, registrar),) = teclado_tienda([("tp-cv", EVAL)], FIRMA)
    assert reconsultar[0] == BOTON_RECONSULTAR == "Re-consultar tienda"
    assert registrar[0] == BOTON_REGISTRAR == "Registrar visita"
    assert FIRMA.leer(reconsultar[1]) == DatoBoton(AccionBoton.RECONSULTAR, EVAL)
    assert FIRMA.leer(registrar[1]) == DatoBoton(AccionBoton.REGISTRAR_VISITA, EVAL)
    # Los datos caben en un Boton de Telegram.
    Boton(*reconsultar)
    Boton(*registrar)


def test_teclado_de_varias_sucursales_nombra_cada_una_en_su_orden():
    otra = UUID(int=0x63_0002)
    filas = teclado_tienda([("tp-cv", EVAL), ("tp-ot", otra)], FIRMA)
    assert [[t for t, _ in fila] for fila in filas] == [
        ["Re-consultar tp-cv", "Registrar visita tp-cv"],
        ["Re-consultar tp-ot", "Registrar visita tp-ot"],
    ]
    assert FIRMA.leer(filas[1][1][1]) == DatoBoton(AccionBoton.REGISTRAR_VISITA, otra)


def test_teclado_sin_sucursales_es_vacio_y_exige_firma():
    assert teclado_tienda([], FIRMA) == ()
    with pytest.raises(TypeError):
        teclado_tienda([("tp-cv", EVAL)], TOKEN)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        teclado_tienda([(" ", EVAL)], FIRMA)


def test_teclado_de_visita_tiene_las_cuatro_respuestas():
    filas = teclado_visita(EVAL, FIRMA)
    assert [[t for t, _ in fila] for fila in filas] == [
        ["Encontrado", "No encontrado"],
        ["Precio distinto", "Confirmado por llamada"],
    ]
    acciones = [FIRMA.leer(d).accion for fila in filas for _, d in fila]
    assert acciones == [
        AccionBoton.FOUND,
        AccionBoton.NOT_FOUND,
        AccionBoton.DIFFERENT_PRICE,
        AccionBoton.CONFIRMED_BY_CALL,
    ]


def test_textos_cortos_del_bot_escapan_la_tienda():
    assert mensaje_pedir_visita("tp-<cv>").splitlines() == [
        "📝 <b>Registrar visita</b> · tp-&lt;cv&gt;",
        "¿Qué pasó en la tienda?",
    ]
    assert (
        mensaje_visita_registrada("tp-cv", AccionBoton.NOT_FOUND)
        == "✅ Visita registrada · tp-cv: No encontrado"
    )
    with pytest.raises(ValueError):
        mensaje_visita_registrada("tp-cv", AccionBoton.RECONSULTAR)
    assert mensaje_reconsulta("tp-cv", 0, 1).splitlines()[1] == NO_CONFIRMADO
    assert "Disponibilidad confirmada" in mensaje_reconsulta("tp-cv", 1, 0)
    assert "No hay publicaciones" in mensaje_reconsulta("tp-cv", 0, 0)
    assert mensaje_visita_registrada("tp-cv", AccionBoton.FOUND, desarrollo=True).startswith("🧪")


# --- El servicio adjunta el teclado ------------------------------------------------------


def _servicio(d, avisos, emisor, firma=FIRMA) -> Servicio:
    return Servicio(
        d.repo,
        avisos,
        t59.CONFIG,
        emisor,
        ReConsultaSinParteA(),
        "America/Tijuana",
        url_tablero=t59.URL,
        desde=t59.T - t59.HORA,
        nuevo_id=t59.Ids(),
        firma=firma,
    )


def test_el_aviso_de_tienda_fisica_lleva_el_teclado(par):
    d, avisos = par
    b1 = d.evaluar(t59.T - 5 * t59.MIN)
    emisor = EmisorFalso([True], reloj=t59.Reloj(t59.T))
    _servicio(d, avisos, emisor).tick(t59.T)
    ((_, botones),) = emisor.enviados
    assert botones == (
        (
            Boton("Re-consultar tienda", FIRMA.firmar(DatoBoton(AccionBoton.RECONSULTAR, b1))),
            Boton("Registrar visita", FIRMA.firmar(DatoBoton(AccionBoton.REGISTRAR_VISITA, b1))),
        ),
    )


def test_el_reintento_lleva_el_mismo_teclado(par):
    d, avisos = par
    d.evaluar(t59.T - 5 * t59.MIN)
    reloj = t59.Reloj(t59.T)
    emisor = EmisorFalso(["RED", True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor)
    t59._correr(servicio, reloj, t59.T, t59.T + 5 * t59.MIN)
    assert len(emisor.enviados) == 2
    assert emisor.enviados[0][1] == emisor.enviados[1][1] is not None


def test_sin_firma_el_aviso_va_sin_teclado():
    d = t59.Datos()
    d.evaluar(t59.T - 5 * t59.MIN)
    emisor = EmisorFalso([True], reloj=t59.Reloj(t59.T))
    _servicio(d, RepositorioAvisosMemoria(d.repo), emisor, firma=None).tick(t59.T)
    assert emisor.enviados[0][1] is None


def test_el_aviso_en_linea_no_lleva_teclado():
    d = t59.Datos()
    d.evaluar(
        t59.T - 5 * t59.MIN,
        purchaseMode="envio",
        storeCode=None,
        availability={"state": "in_stock_confirmed", "scope": "online"},
    )
    emisor = EmisorFalso([True] * 3, reloj=t59.Reloj(t59.T))
    avisos = RepositorioAvisosMemoria(d.repo)
    _servicio(d, avisos, emisor).tick(t59.T)
    assert len(emisor.enviados) == 1
    assert emisor.enviados[0][1] is None
    assert "en línea" in emisor.enviados[0][0]


def test_el_servicio_exige_un_firma_botones():
    d = t59.Datos()
    with pytest.raises(TypeError):
        _servicio(d, RepositorioAvisosMemoria(d.repo), EmisorFalso([]), firma=TOKEN)


def test_decisiones_del_aviso(par):
    d, avisos = par
    b1 = d.evaluar(t59.T - 5 * t59.MIN)
    _servicio(d, avisos, EmisorFalso([True], reloj=t59.Reloj(t59.T))).tick(t59.T)
    aviso = avisos.decision(b1).aviso
    assert [x.evaluacion for x in avisos.decisiones_del_aviso(aviso)] == [b1]
    assert avisos.decisiones_del_aviso(UUID(int=1)) == ()
    with pytest.raises(TypeError):
        avisos.decisiones_del_aviso(str(aviso))


par = t59.par
