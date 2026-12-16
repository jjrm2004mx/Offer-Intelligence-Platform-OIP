"""T63: botones del bot (CMP-57; DEC-343; guía de estilo §10.2).

Firma HMAC-SHA256 del ``callback_data``, teclado en línea de los avisos de tienda física y
recoger en tienda, y cada botón procesado como captura ``store_visit`` (C9) o re-consulta
(C8). Reutiliza los datos de T59 (B1 en la sucursal ``tp-cv``). Datos sintéticos: ninguna
prueba abre la red, tampoco hacia Telegram.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import json
import pickle
from uuid import UUID

import pytest

import test_t59_servicio as t59
from config_tienda_prueba import SUCURSAL_PRUEBA
from oip.avisos.bot import (
    ORIGEN_TELEGRAM,
    AccionBot,
    Actualizacion,
    AtencionBotones,
    Bot,
    EventoBot,
    TipoActualizacion,
)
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
from oip.avisos.telegram import Boton, EmisorFalso, EmisorTelegram
from oip.catalogos import Confianza, EstadoDisponibilidad, TipoRegistro
from oip.entradas.capturas import leer_captura
from oip.entradas.cargador import huella_captura
from oip.persistencia.avisos import RepositorioAvisosMemoria
from oip.viajes.reconsulta import ReConsultaSinParteA, ResultadoReConsulta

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


# --- El bot procesa cada botón -----------------------------------------------------------

CHAT = 123456789  # alerts.telegram.chat_id de la configuración de T59


class _ReConsultaFija:
    """Re-consulta de prueba: siempre da el mismo dato de disponibilidad, sin red."""

    def __init__(self, estado: EstadoDisponibilidad, reloj) -> None:
        self.estado = estado
        self.reloj = reloj
        self.pedidas: list[str] = []

    def consultar(self, tienda, publicacion) -> ResultadoReConsulta:
        self.pedidas.append(tienda)
        return ResultadoReConsulta(ok=True, estado=self.estado, extraida_en=self.reloj())


class Escena:
    """B1 avisada a las 10:00 con su teclado; el bot con la misma firma y el mismo repositorio."""

    def __init__(self, d, avisos, *, reconsulta=None, aviso=True) -> None:
        self.d, self.avisos = d, avisos
        self.reloj = t59.Reloj(t59.T)
        self.b1 = d.evaluar(t59.T - 5 * t59.MIN)
        self.emisor = EmisorFalso([True] * 40, reloj=self.reloj)
        self.servicio = Servicio(
            d.repo,
            avisos,
            t59.CONFIG,
            self.emisor,
            ReConsultaSinParteA() if reconsulta is None else reconsulta,
            "America/Tijuana",
            url_tablero=t59.URL,
            desde=t59.T - t59.HORA if aviso else t59.T + t59.HORA,
            nuevo_id=t59.Ids(),
            firma=FIRMA,
        )
        self.servicio.tick(t59.T)
        self.bot = Bot(
            self.emisor,
            avisos,
            t59.CONFIG.contenido,
            botones=AtencionBotones(
                FIRMA, self.emisor, avisos, self.servicio.reconsultar, nuevo_id=_ids_bot()
            ),
        )
        self.n = 0

    def dato(self, accion: AccionBoton, evaluacion: UUID | None = None) -> str:
        return FIRMA.firmar(DatoBoton(accion, self.b1 if evaluacion is None else evaluacion))

    def tocar(self, dato: str, instante, *, chat=CHAT, update_id=None) -> Actualizacion:
        self.n += 1
        actualizacion = Actualizacion(
            id=self.n if update_id is None else update_id,
            tipo=TipoActualizacion.BOTON,
            chat_id=chat,
            desde=chat,
            id_callback=f"cb-{self.n}",
            dato=dato,
            id_mensaje=7,
        )
        self.reloj.ahora = instante
        self.bot.procesar([actualizacion], instante)
        return actualizacion

    def visitar(self, accion: AccionBoton, instante) -> None:
        """ "Registrar visita" y luego la respuesta, con el dato que mandó el bot."""
        self.tocar(self.dato(AccionBoton.REGISTRAR_VISITA), instante)
        html, botones = self.emisor.enviados[-1]
        assert html == mensaje_pedir_visita(SUCURSAL_PRUEBA)
        (dato,) = [
            b.dato for fila in botones if fila for b in fila if FIRMA.leer(b.dato).accion is accion
        ]
        self.tocar(dato, instante)

    def tick(self, instante) -> None:
        self.reloj.ahora = instante
        self.servicio.tick(instante)


def _ids_bot():
    n = iter(range(1, 10_000))
    return lambda: UUID(int=0x63_B000_0000 + next(n))


def _visitas(avisos, instante=None):
    instante = t59.T + 10 * t59.HORA if instante is None else instante
    return [
        (v.resultado.value, v.visitada_en)
        for v in avisos.visitas(SUCURSAL_PRUEBA, instante=instante)
    ]


def _cargas(d) -> list[dict]:
    from sqlalchemy import select

    from oip.persistencia import tablas as tablas_b

    if isinstance(d.repo, t59.RepositorioMemoria):
        return [dict(f) for f in d.repo.filas(tablas_b.load_run)]
    with d.repo._motor.connect() as c:  # noqa: SLF001 - lectura de prueba
        return [dict(f._mapping) for f in c.execute(select(tablas_b.load_run))]


def _filas_visita(d) -> list[dict]:
    from sqlalchemy import select

    from oip.persistencia import tablas as tablas_b

    if isinstance(d.repo, t59.RepositorioMemoria):
        return [dict(f) for f in d.repo.filas(tablas_b.store_visit)]
    with d.repo._motor.connect() as c:  # noqa: SLF001 - lectura de prueba
        return [dict(f._mapping) for f in c.execute(select(tablas_b.store_visit))]


@pytest.mark.scenario("C9")
def test_c9_visitas_por_botones_bajan_y_recuperan_la_confianza_como_por_archivo(par):
    d, avisos = par
    e = Escena(d, avisos)
    (estado,) = avisos.estados_de_viaje()
    assert estado.confianza is Confianza.ALTA
    m = t59.MIN
    for i, accion in enumerate(
        (AccionBoton.NOT_FOUND, AccionBoton.NOT_FOUND, AccionBoton.FOUND, AccionBoton.FOUND)
    ):
        e.visitar(accion, t59.T + (i + 1) * m)
    e.tick(t59.T + 10 * m)
    (estado,) = avisos.estados_de_viaje()
    # 4 visitas y 2 fallas entre las últimas 5 → baja de Alta a Media (S-15).
    assert estado.confianza is Confianza.MEDIA
    # Lo mismo por archivo, en otra base con los mismos datos: la misma confianza.
    f = t59.Datos()
    f_avisos = RepositorioAvisosMemoria(f.repo)
    fe = Escena(f, f_avisos)
    for i, resultado in enumerate(("not_found", "not_found", "found", "found")):
        instante = t59.T + (i + 1) * m
        f.visitar(fe.b1, resultado, instante, instante)
    fe.tick(t59.T + 10 * m)
    assert f_avisos.estados_de_viaje()[0].confianza is estado.confianza
    assert _visitas(f_avisos) == _visitas(avisos)
    # Tres "encontrado" seguidos: recupera Alta y las fallas anteriores dejan de contar.
    for i in range(3):
        e.visitar(AccionBoton.FOUND, t59.T + (11 + i) * m)
    e.tick(t59.T + 20 * m)
    assert avisos.estados_de_viaje()[0].confianza is Confianza.ALTA


@pytest.mark.scenario("C9")
def test_c9_la_visita_por_boton_es_un_store_visit_de_origen_telegram(par):
    d, avisos = par
    e = Escena(d, avisos)
    instante = t59.T + 3 * t59.MIN + dt.timedelta(seconds=41)
    e.visitar(AccionBoton.DIFFERENT_PRICE, instante)
    (fila,) = _filas_visita(d)
    assert (fila["store_code"], fila["evaluation_id"], fila["result"]) == (
        SUCURSAL_PRUEBA,
        e.b1,
        "different_price",
    )
    # visitedAt = la hora del reloj, al minuto; captured_at = el instante exacto.
    assert fila["visited_at"] == (t59.T + 3 * t59.MIN).astimezone(dt.UTC)
    assert fila["captured_at"] == instante.astimezone(dt.UTC)
    assert fila["product_id"] is None
    (carga,) = [c for c in _cargas(d) if c["id"] == fila["load_run_id"]]
    assert (carga["file_name"], carga["format"], carga["loaded"], carga["duplicates"]) == (
        ORIGEN_TELEGRAM,
        "jsonl",
        1,
        0,
    )
    assert carga["finished_at"] == carga["started_at"]
    assert carga["config_version_id"] == d.id_config
    # Misma huella que la misma captura por archivo (mismo validador, CMP-06).
    captura = leer_captura(
        TipoRegistro.STORE_VISIT,
        {
            "storeCode": SUCURSAL_PRUEBA,
            "evaluationId": str(e.b1),
            "result": "different_price",
            "visitedAt": (t59.T + 3 * t59.MIN).isoformat(),
        },
        zona="America/Tijuana",
    )
    assert fila["idempotency_key"] == huella_captura(TipoRegistro.STORE_VISIT, captura)
    # TAB-20: "Registrar visita" y la respuesta, con la tienda y la evaluación; sin el dato.
    eventos = avisos.eventos_bot()
    assert [(x.accion, x.tienda, x.evaluacion, x.permitido) for x in eventos] == [
        (AccionBot.REGISTRAR_VISITA, SUCURSAL_PRUEBA, e.b1, True),
        (AccionBot.VISITA_DIFFERENT_PRICE, SUCURSAL_PRUEBA, e.b1, True),
    ]
    # Contestó los dos botones y confirmó en el chat.
    assert [t for _, t in e.emisor.respuestas] == [None, "Visita registrada"]
    assert e.emisor.enviados[-1] == (
        "✅ Visita registrada · tp-cv: Precio distinto",
        None,
    )


def test_dos_toques_en_el_mismo_minuto_son_una_visita_y_un_duplicado(par):
    d, avisos = par
    e = Escena(d, avisos)
    dato = e.dato(AccionBoton.FOUND)
    e.tocar(dato, t59.T + 2 * t59.MIN)
    e.tocar(dato, t59.T + 2 * t59.MIN + dt.timedelta(seconds=20))
    assert len(_filas_visita(d)) == 1
    telegram = sorted(
        (c["loaded"], c["duplicates"]) for c in _cargas(d) if c["file_name"] == ORIGEN_TELEGRAM
    )
    assert telegram == [(0, 1), (1, 0)]
    assert len(avisos.eventos_bot()) == 2


def test_la_misma_actualizacion_dos_veces_se_atiende_una_vez(par):
    d, avisos = par
    e = Escena(d, avisos)
    dato = e.dato(AccionBoton.NOT_FOUND)
    e.tocar(dato, t59.T + 2 * t59.MIN, update_id=50)
    enviados = len(e.emisor.enviados)
    e.tocar(dato, t59.T + 3 * t59.MIN, update_id=50)  # Telegram la entrega otra vez
    assert len(_filas_visita(d)) == 1
    assert len([c for c in _cargas(d) if c["file_name"] == ORIGEN_TELEGRAM]) == 1
    assert len(e.emisor.enviados) == enviados
    assert len(e.emisor.respuestas) == 1


@pytest.mark.scenario("C8")
def test_c8_reconsultar_por_boton_sin_parte_a_no_se_pudo_confirmar(par):
    d, avisos = par
    e = Escena(d, avisos)
    e.tocar(e.dato(AccionBoton.RECONSULTAR), t59.T + t59.MIN)
    (evento,) = avisos.eventos_bot()
    assert (evento.accion, evento.tienda, evento.evaluacion) == (
        AccionBot.RECONSULTAR,
        SUCURSAL_PRUEBA,
        e.b1,
    )
    ultima = avisos.ultima_reconsulta(t59.PUB_SIERRA)
    assert (ultima.ok, ultima.codigo_error, ultima.consultada_en) == (
        False,
        "SIN_PARTE_A",
        t59.T + t59.MIN,
    )
    html, botones = e.emisor.enviados[-1]
    assert html.splitlines() == ["🔄 <b>Re-consulta</b> · tp-cv", NO_CONFIRMADO]
    assert botones is None
    assert e.emisor.respuestas == [("cb-1", "Re-consultando…")]
    e.tick(t59.T + 2 * t59.MIN)
    (estado,) = avisos.estados_de_viaje()
    # La confianza no cambia y el viaje lleva "no se pudo confirmar" (RN-007 §11).
    assert (estado.sin_confirmar, estado.confianza) == (True, Confianza.ALTA)


@pytest.mark.scenario("C8")
def test_c8_reconsultar_por_boton_con_existencia_limitada_recomienda_llamar(par):
    d, avisos = par
    reloj = t59.Reloj(t59.T)
    reconsulta = _ReConsultaFija(EstadoDisponibilidad.LIMITED_STOCK, reloj)
    e = Escena(d, avisos, reconsulta=reconsulta)
    reconsulta.reloj = e.reloj
    e.tocar(e.dato(AccionBoton.RECONSULTAR), t59.T + t59.MIN)
    assert reconsulta.pedidas == [SUCURSAL_PRUEBA]
    assert "Disponibilidad confirmada" in e.emisor.enviados[-1][0]
    e.tick(t59.T + 2 * t59.MIN)
    (estado,) = avisos.estados_de_viaje()
    assert (estado.confianza, estado.recomendacion) == (Confianza.MEDIA, t59.Recomendacion.IR)
    assert avisos.leer_viaje(estado.viaje).llamar is True


@pytest.mark.parametrize(
    "alterar",
    [
        lambda dato: "F" + dato[1:],  # otra acción con la firma de "no encontrado"
        lambda dato: dato[:-1] + ("A" if dato[-1] != "A" else "B"),
        lambda dato: FirmaBotones(OTRO_TOKEN).firmar(FIRMA.leer(dato)),
        lambda dato: "basura",
        lambda dato: None,
    ],
)
def test_un_dato_alterado_se_ignora_y_se_registra(par, alterar):
    d, avisos = par
    e = Escena(d, avisos)
    enviados = len(e.emisor.enviados)
    e.tocar(alterar(e.dato(AccionBoton.NOT_FOUND)), t59.T + t59.MIN)
    assert _filas_visita(d) == []
    assert [c for c in _cargas(d) if c["file_name"] == ORIGEN_TELEGRAM] == []
    (evento,) = avisos.eventos_bot()
    assert (evento.permitido, evento.accion, evento.tienda, evento.evaluacion) == (
        True,
        AccionBot.DATO_INVALIDO,
        None,
        None,
    )
    assert e.emisor.respuestas == [("cb-1", "No se reconoce este botón")]
    assert len(e.emisor.enviados) == enviados  # nada en el chat


def test_un_boton_firmado_de_una_evaluacion_desconocida_o_en_linea_se_ignora(par):
    d, avisos = par
    e = Escena(d, avisos)
    en_linea = d.evaluar(
        t59.T - 5 * t59.MIN,
        producto=t59.TALADRO,
        publicacion=t59.PUB_TALADRO,
        modelo="T-63B",
        purchaseMode="envio",
        storeCode=None,
        availability={"state": "in_stock_confirmed", "scope": "online"},
    )
    e.tocar(e.dato(AccionBoton.FOUND, UUID(int=0xDEAD)), t59.T + t59.MIN)
    e.tocar(e.dato(AccionBoton.RECONSULTAR, en_linea), t59.T + 2 * t59.MIN)
    assert _filas_visita(d) == []
    assert [x.accion for x in avisos.eventos_bot()] == [AccionBot.DATO_INVALIDO] * 2
    assert avisos.ultima_reconsulta(t59.PUB_TALADRO) is None


def test_un_boton_de_otro_chat_se_ignora_sin_datos_aunque_este_bien_firmado(par):
    d, avisos = par
    e = Escena(d, avisos)
    enviados = len(e.emisor.enviados)
    e.tocar(e.dato(AccionBoton.FOUND), t59.T + t59.MIN, chat=987654321)
    assert _filas_visita(d) == []
    (evento,) = avisos.eventos_bot()
    assert (evento.permitido, evento.accion, evento.tienda, evento.evaluacion) == (
        False,
        None,
        None,
        None,
    )
    assert e.emisor.respuestas == []
    assert len(e.emisor.enviados) == enviados


def test_el_teclado_del_aviso_funciona_en_el_bot_de_punta_a_punta():
    """Del aviso enviado al botón: el dato del teclado del aviso lo acepta el bot."""
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    e = Escena(d, avisos)
    (_, botones) = e.emisor.enviados[0]
    ((reconsultar, registrar),) = botones
    e.tocar(registrar.dato, t59.T + t59.MIN)
    assert e.emisor.enviados[-1][0] == mensaje_pedir_visita(SUCURSAL_PRUEBA)
    e.tocar(reconsultar.dato, t59.T + 2 * t59.MIN)
    assert [x.accion for x in avisos.eventos_bot()] == [
        AccionBot.REGISTRAR_VISITA,
        AccionBot.RECONSULTAR,
    ]


def test_atencion_botones_valida_lo_que_recibe():
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    emisor = EmisorFalso([])
    with pytest.raises(TypeError):
        AtencionBotones(TOKEN, emisor, avisos, lambda t, i: ())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        AtencionBotones(FIRMA, object(), avisos, lambda t, i: ())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        AtencionBotones(FIRMA, emisor, object(), lambda t, i: ())
    with pytest.raises(TypeError):
        AtencionBotones(FIRMA, emisor, avisos, None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Bot(emisor, avisos, t59.CONFIG.contenido, botones=object())  # type: ignore[arg-type]
    assert repr(AtencionBotones(FIRMA, emisor, avisos, lambda t, i: ())) == "AtencionBotones()"


def test_guardar_visita_del_bot_exige_la_carga_de_la_visita(par):
    d, avisos = par
    e = Escena(d, avisos, aviso=False)
    carga, visita = e.bot._botones._captura(  # noqa: SLF001
        DatoBoton(AccionBoton.FOUND, e.b1), SUCURSAL_PRUEBA, t59.T + t59.MIN
    )
    evento = EventoBot(1, t59.T + t59.MIN, True, TipoActualizacion.BOTON)
    otra = dataclasses.replace(carga, id=UUID(int=0x63_FFFF))
    with pytest.raises(ValueError):
        avisos.guardar_visita_del_bot(evento, otra, visita)
    assert avisos.guardar_visita_del_bot(evento, carga, visita) is True
    assert avisos.guardar_visita_del_bot(evento, carga, visita) is False  # mismo update_id


# --- answerCallbackQuery -----------------------------------------------------------------


class _Respuesta:
    def __init__(self, cuerpo: bytes, status: int = 200) -> None:
        self.cuerpo, self.status = cuerpo, status

    def read(self, n: int = -1) -> bytes:
        return self.cuerpo

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_responder_boton_llama_a_answer_callback_query_sin_red():
    pedidos = []

    def abrir(solicitud, timeout):
        pedidos.append((solicitud.full_url, json.loads(solicitud.data), timeout))
        return _Respuesta(b'{"ok": true, "result": true}')

    emisor = EmisorTelegram(TOKEN, CHAT, abrir=abrir)
    assert emisor.responder_boton("cb-9", "Visita registrada") is True
    ((url, cuerpo, timeout),) = pedidos
    assert url == f"https://api.telegram.org/bot{TOKEN}/answerCallbackQuery"
    assert cuerpo == {"callback_query_id": "cb-9", "text": "Visita registrada"}
    assert timeout == 10
    assert emisor.responder_boton("cb-9") is True
    assert pedidos[-1][1] == {"callback_query_id": "cb-9"}


@pytest.mark.parametrize(
    "abrir",
    [
        lambda s, timeout: _Respuesta(b'{"ok": false}'),
        lambda s, timeout: _Respuesta(b"no es json"),
        lambda s, timeout: _Respuesta(b"{}", status=500),
        lambda s, timeout: (_ for _ in ()).throw(TimeoutError()),
        lambda s, timeout: (_ for _ in ()).throw(OSError("red")),
    ],
)
def test_responder_boton_nunca_lanza_por_la_red(abrir, caplog):
    emisor = EmisorTelegram(TOKEN, CHAT, abrir=abrir)
    assert emisor.responder_boton("cb-9", "x") is False
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("ident", ["", None, 3, "x" * 65])
def test_responder_boton_exige_el_id_del_boton(ident):
    with pytest.raises(ValueError):
        EmisorTelegram(TOKEN, CHAT, abrir=lambda s, timeout: None).responder_boton(ident)
    with pytest.raises(ValueError):
        EmisorFalso([]).responder_boton(ident)


def test_responder_boton_recorta_el_texto_a_200():
    emisor = EmisorFalso([])
    emisor.responder_boton("cb", "x" * 300)
    assert emisor.respuestas == [("cb", "x" * 200)]


# --- CLI: oip avisos tick y oip bot correr con el mismo token ------------------------------


def test_cli_el_aviso_lleva_el_teclado_y_el_bot_registra_la_visita(tmp_path):
    from oip import cli

    ruta = tmp_path / "oip-config.yaml"
    ruta.write_text(t59._texto_config(), encoding="utf-8")
    entorno = {
        "OIP_CONFIG": str(ruta),
        "OIP_AVISOS_URL_TABLERO": t59.URL,
        "OIP_AVISOS_DESDE": (t59.T - t59.HORA).isoformat(),
    }
    secretos = tmp_path / "secretos"
    secretos.mkdir()
    (secretos / "oip_telegram_token").write_text(TOKEN + "\n", encoding="utf-8")
    d = t59.Datos()
    b1 = d.evaluar(t59.T - 5 * t59.MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = t59.Reloj(t59.T)
    emisor = EmisorFalso([True] * 5, reloj=reloj)

    def oip(argv, **extra):
        return cli.main(
            argv,
            entorno=entorno,
            reloj=reloj,
            repositorio_avisos=lambda _e, _s: avisos,
            emisor=lambda _c, _s: emisor,
            secretos=secretos,
            salida=io.StringIO(),
            **extra,
        )

    assert oip(["avisos", "tick"]) == 0
    ((_, botones),) = emisor.enviados
    ((_, registrar),) = botones
    assert FIRMA.leer(registrar.dato) == DatoBoton(AccionBoton.REGISTRAR_VISITA, b1)
    encontrado = FIRMA.firmar(DatoBoton(AccionBoton.FOUND, b1))
    emisor_bot = EmisorFalso(
        [True] * 5,
        reloj=reloj,
        recepciones=[
            [
                Actualizacion(
                    id=1,
                    tipo=TipoActualizacion.BOTON,
                    chat_id=CHAT,
                    desde=CHAT,
                    id_callback="cb-1",
                    dato=encontrado,
                    id_mensaje=1,
                )
            ]
        ],
    )
    emisor = emisor_bot
    reloj.ahora = t59.T + 2 * t59.MIN
    assert oip(["bot", "correr"], vueltas=1) == 0
    assert _visitas(avisos) == [("found", t59.T + 2 * t59.MIN)]
    assert emisor_bot.enviados == [("✅ Visita registrada · tp-cv: Encontrado", None)]


def test_cli_la_firma_sale_del_secreto_del_token(tmp_path):
    from oip import cli

    assert cli._firma_de_botones(tmp_path) is None  # noqa: SLF001 - sin el secreto, sin teclado
    (tmp_path / "oip_telegram_token").write_text(TOKEN, encoding="utf-8")
    firma = cli._firma_de_botones(tmp_path)  # noqa: SLF001
    dato = FIRMA.firmar(DatoBoton(AccionBoton.FOUND, EVAL))
    assert firma.leer(dato) == DatoBoton(AccionBoton.FOUND, EVAL)


# --- Fallas que no detienen al bot (revisión de seguridad) --------------------------------


class _SinVersion:
    """La base de la parte B sin versión de configuración activa."""

    def __init__(self, base) -> None:
        self._base = base

    def version_configuracion_activa(self, instante):
        return None

    def __getattr__(self, nombre):
        return getattr(self._base, nombre)


def test_sin_configuracion_activa_el_boton_se_consume_como_dato_invalido():
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    e = Escena(d, avisos)
    e.bot._botones._repo = type(  # noqa: SLF001 - el repositorio con la base sin versión
        "R", (), {"__getattr__": lambda _s, n: getattr(avisos, n), "base": _SinVersion(d.repo)}
    )()
    e.tocar(e.dato(AccionBoton.FOUND), t59.T + t59.MIN)
    assert _filas_visita(d) == []
    assert [x.accion for x in avisos.eventos_bot()] == [AccionBot.DATO_INVALIDO]


def test_una_reconsulta_que_falla_responde_no_se_pudo_confirmar():
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    e = Escena(d, avisos)

    def falla(tienda, instante):
        raise RuntimeError("sin red")

    e.bot._botones._reconsultar = falla  # noqa: SLF001
    e.tocar(e.dato(AccionBoton.RECONSULTAR), t59.T + t59.MIN)
    assert NO_CONFIRMADO in e.emisor.enviados[-1][0]
    assert [x.accion for x in avisos.eventos_bot()] == [AccionBot.RECONSULTAR]


def test_un_id_de_boton_fuera_de_formato_no_detiene_la_visita():
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    e = Escena(d, avisos)
    actualizacion = Actualizacion(
        id=9,
        tipo=TipoActualizacion.BOTON,
        chat_id=CHAT,
        desde=CHAT,
        id_callback="x" * 80,  # responder_boton lo rechaza
        dato=e.dato(AccionBoton.FOUND),
    )
    e.bot.procesar([actualizacion], t59.T + t59.MIN)
    assert len(_filas_visita(d)) == 1
    assert e.emisor.respuestas == []


def test_guardar_visita_del_bot_en_memoria_rechaza_un_producto_nuevo():
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    e = Escena(d, avisos, aviso=False)
    carga, visita = e.bot._botones._captura(  # noqa: SLF001
        DatoBoton(AccionBoton.FOUND, e.b1), SUCURSAL_PRUEBA, t59.T + t59.MIN
    )
    evento = EventoBot(1, t59.T + t59.MIN, True, TipoActualizacion.BOTON)
    con_producto = dataclasses.replace(
        visita, producto=t59.Producto(UUID(int=5), t59.T, "M", "X"), id_producto=UUID(int=5)
    )
    with pytest.raises(ValueError):
        avisos.guardar_visita_del_bot(evento, carga, con_producto)
