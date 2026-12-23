"""T62: bot de Telegram, sondeo largo y filtro de chat (CMP-57; DEC-343; design.md §9, §10 y §16
"Bot"; RNF-6).

Sin escenarios propios (tasks.md T62). Ninguna prueba abre la red: ``urlopen`` se sustituye
(``Abrir`` de T58) o se usa ``EmisorFalso``. El token y los ``chat_id`` son sintéticos. La batería
de la bitácora (TAB-20) corre sobre memoria y PostgreSQL (``integracion``, se salta sin
``OIP_TEST_DATABASE_URL``; en Rocky la corre el runbook §1.8).
"""

from __future__ import annotations

import configparser
import datetime as dt
import io
import json
import logging
import re
import urllib.error
from pathlib import Path
from uuid import UUID

import pytest

import test_t06_tester as t06
import test_t23_despliegue as t23
import test_t49_configuracion_v2 as t49
import test_t58_telegram as t58
from oip import cli
from oip.avisos.bot import (
    AccionBot,
    Actualizacion,
    BitacoraBot,
    Bot,
    EventoBot,
    Recepcion,
    Receptor,
    TipoActualizacion,
)
from oip.avisos.telegram import URL_BASE, EmisorFalso, EmisorTelegram
from oip.configuracion import cargar_configuracion_texto
from oip.persistencia.avisos import (
    RepositorioAvisos,
    RepositorioAvisosMemoria,
    RepositorioAvisosPostgres,
)
from oip.persistencia.avisos import tablas as tablas_avisos
from oip.persistencia.repositorios import ErrorDeConexion, ErrorDeIntegridad, crear_motor

RAIZ = Path(__file__).resolve().parent.parent
TOKEN = t58.TOKEN
PERMITIDO = 123456789  # el chat_id de la configuración "2" de las pruebas (t49)
AJENO = 987654321
T0 = dt.datetime(2026, 12, 15, 18, 0, tzinfo=dt.UTC)
CONFIG = cargar_configuracion_texto(t49._texto_v2(), origen="T62").contenido
TEXTO_AJENO = "hola, soy alguien más"
DATO_AJENO = "dato-fabricado"


def _texto_config(chat_id: int) -> str:
    return t49._texto_v2().replace(f"chat_id: {PERMITIDO}", f"chat_id: {chat_id}", 1)


class Reloj:
    def __init__(self, ahora: dt.datetime = T0) -> None:
        self.ahora = ahora

    def __call__(self) -> dt.datetime:
        return self.ahora


def mensaje(ident: int, chat: int | None = PERMITIDO, texto: str = "hola", desde=None):
    desde = chat if desde is None else desde
    return Actualizacion(
        id=ident, tipo=TipoActualizacion.MENSAJE, chat_id=chat, desde=desde, texto=texto
    )


def boton(ident: int, chat: int | None = PERMITIDO, dato: str = "v:1", desde=None):
    return Actualizacion(
        id=ident,
        tipo=TipoActualizacion.BOTON,
        chat_id=chat,
        desde=chat if desde is None else desde,
        id_callback=f"cb{ident}",
        dato=dato,
        id_mensaje=7,
    )


def bot_de(recepciones=(), repo=None):
    repo = RepositorioAvisosMemoria() if repo is None else repo
    emisor = EmisorFalso(recepciones=recepciones)
    return Bot(emisor, repo, CONFIG), emisor, repo


def _filas(repo: RepositorioAvisosMemoria) -> list[dict]:
    return sorted(
        (dict(f) for f in repo.filas(tablas_avisos.bot_event)), key=lambda f: f["update_id"]
    )


# --- recibir (CMP-52: getUpdates con sondeo largo) --------------------------------------------


def _ok(resultado):
    return t58.Respuesta({"ok": True, "result": resultado})


def test_recibir_arma_get_updates_con_offset_timeout_50_y_solo_mensajes_y_botones():
    e, abrir = t58.emisor(_ok([]))
    recepcion = e.recibir(41)
    (s,) = abrir.solicitudes
    assert s.full_url == f"https://api.telegram.org/bot{TOKEN}/getUpdates"
    assert s.get_method() == "POST"
    assert s.get_header("Content-type") == "application/json"
    assert json.loads(s.data) == {
        "offset": 41,
        "timeout": 50,
        "limit": 10,
        "allowed_updates": ["message", "callback_query"],
    }
    # El tiempo límite de la conexión cubre el sondeo: 50 s + los 10 de siempre.
    assert abrir.tiempos == [60]
    assert recepcion == Recepcion(ok=True)


def test_recibir_sin_offset_no_lo_manda():
    e, abrir = t58.emisor(_ok([]))
    e.recibir(None, 0, 1)
    assert json.loads(abrir.solicitudes[0].data) == {
        "timeout": 0,
        "limit": 1,
        "allowed_updates": ["message", "callback_query"],
    }
    assert abrir.tiempos == [10]


@pytest.mark.parametrize("malo", [True, 1.5, "3", -1, 51])
def test_recibir_rechaza_una_espera_fuera_de_0_a_50(malo):
    e, _ = t58.emisor(_ok([]))
    with pytest.raises(ValueError, match="espera_s"):
        e.recibir(1, malo)


@pytest.mark.parametrize("malo", [True, 1.5, "3"])
def test_recibir_rechaza_un_offset_que_no_es_entero(malo):
    e, _ = t58.emisor(_ok([]))
    with pytest.raises(ValueError, match="desplazamiento"):
        e.recibir(malo)


def test_recibir_lee_mensajes_botones_y_lo_demas():
    crudo = [
        {
            "update_id": 10,
            "message": {
                "message_id": 1,
                "chat": {"id": PERMITIDO},
                "from": {"id": PERMITIDO},
                "text": "hola",
            },
        },
        {
            "update_id": 11,
            "callback_query": {
                "id": "abc",
                "data": "v:1",
                "from": {"id": PERMITIDO},
                "message": {"message_id": 5, "chat": {"id": PERMITIDO}},
            },
        },
        {"update_id": 12, "edited_message": {"chat": {"id": PERMITIDO}, "text": "x"}},
        {"update_id": 13, "message": {"chat": {"id": AJENO}, "sticker": {}}},
        {"update_id": 14, "callback_query": {"id": "sin-mensaje", "data": "v:2"}},
    ]
    e, _ = t58.emisor(_ok(crudo))
    assert e.recibir(10).actualizaciones == (
        mensaje(10),
        Actualizacion(
            id=11,
            tipo=TipoActualizacion.BOTON,
            chat_id=PERMITIDO,
            desde=PERMITIDO,
            id_callback="abc",
            dato="v:1",
            id_mensaje=5,
        ),
        Actualizacion(id=12, tipo=TipoActualizacion.OTRO),
        Actualizacion(id=13, tipo=TipoActualizacion.MENSAJE, chat_id=AJENO),
        Actualizacion(id=14, tipo=TipoActualizacion.BOTON, id_callback="sin-mensaje", dato="v:2"),
    )


def test_recibir_descarta_lo_que_no_trae_update_id_y_no_muestra_textos(caplog):
    crudo = [
        {"message": {"chat": {"id": AJENO}, "text": TEXTO_AJENO}},
        {"update_id": "20", "message": {"chat": {"id": AJENO}, "text": TEXTO_AJENO}},
        {"update_id": True},
        {"update_id": -3},
        {"update_id": 2**63, "message": {"chat": {"id": AJENO}}},
        "basura",
        {"update_id": 21, "message": {"chat": {"id": "123"}, "text": 5}},
    ]
    e, _ = t58.emisor(_ok(crudo))
    with caplog.at_level(logging.DEBUG):
        recepcion = e.recibir(None)
    # chat_id que no es entero = sin chat (no es el permitido); texto que no es texto = sin texto.
    assert recepcion.actualizaciones == (Actualizacion(id=21, tipo=TipoActualizacion.MENSAJE),)
    assert "6 actualizaciones sin update_id" in caplog.text
    assert TEXTO_AJENO not in caplog.text and str(AJENO) not in caplog.text


@pytest.mark.parametrize(
    ("resultado", "codigo"),
    [
        (TimeoutError("timed out"), "TIEMPO"),
        (urllib.error.URLError(TimeoutError()), "TIEMPO"),
        (urllib.error.URLError("sin ruta"), "RED"),
        (ConnectionResetError(), "RED"),
        (t58.Respuesta(b"no es json"), "RESPUESTA"),
        (t58.Respuesta({"ok": False, "description": TOKEN}), "RESPUESTA"),
        (t58.Respuesta({"ok": True, "result": {"no": "lista"}}), "RESPUESTA"),
        (t58.Respuesta({"ok": True}), "RESPUESTA"),
        (t58.Respuesta(b"[" * 100_000), "RESPUESTA"),
        (t58.Respuesta({"ok": True, "result": []}, status=204), "RESPUESTA"),
        (t58.Respuesta(b"x" * 4_000_001), "RESPUESTA"),
    ],
)
def test_recibir_convierte_toda_falla_en_un_codigo_corto(resultado, codigo, caplog):
    e, _ = t58.emisor(resultado)
    with caplog.at_level(logging.DEBUG):
        recepcion = e.recibir(5)
    assert recepcion == Recepcion(ok=False, codigo_error=codigo)
    assert TOKEN not in caplog.text


@pytest.mark.parametrize(
    ("estado", "codigo"),
    [(409, "RESPUESTA"), (401, "RESPUESTA"), (429, "HTTP_429"), (502, "HTTP_5XX")],
)
def test_recibir_http_error_da_su_codigo_sin_la_url_del_token(estado, codigo, caplog):
    error = urllib.error.HTTPError(
        f"{URL_BASE}/bot{TOKEN}/getUpdates", estado, f"error {TOKEN}", {}, io.BytesIO(b"{}")
    )
    e, _ = t58.emisor(error)
    with caplog.at_level(logging.DEBUG):
        assert e.recibir(5) == Recepcion(ok=False, codigo_error=codigo)
    assert TOKEN not in caplog.text


def test_el_emisor_cumple_el_receptor_del_bot():
    e, _ = t58.emisor(_ok([]))
    assert isinstance(e, Receptor)
    assert isinstance(EmisorFalso(), Receptor)
    assert "token=<oculto>" in repr(e) and TOKEN not in repr(e)


def test_actualizacion_no_muestra_texto_ni_dato_en_su_repr():
    a = mensaje(3, chat=AJENO, texto=TEXTO_AJENO)
    assert TEXTO_AJENO not in repr(a) and str(AJENO) not in repr(a)
    assert DATO_AJENO not in repr(boton(4, dato=DATO_AJENO))


@pytest.mark.parametrize(
    "campos",
    [
        {"id": -1, "tipo": TipoActualizacion.OTRO},
        {"id": True, "tipo": TipoActualizacion.OTRO},
        {"id": 1, "tipo": "MENSAJE"},
        {"id": 1, "tipo": TipoActualizacion.MENSAJE, "chat_id": "1"},
        {"id": 1, "tipo": TipoActualizacion.MENSAJE, "dato": "x"},
        {"id": 1, "tipo": TipoActualizacion.BOTON, "texto": "x"},
        {"id": 1, "tipo": TipoActualizacion.OTRO, "id_callback": "x"},
    ],
)
def test_actualizacion_valida_sus_campos(campos):
    with pytest.raises(ValueError):
        Actualizacion(**campos)


# --- EmisorFalso.recibir: como Telegram ------------------------------------------------------


def test_el_falso_guarda_lo_no_confirmado_y_olvida_lo_menor_al_offset():
    falso = EmisorFalso(recepciones=[[mensaje(1), mensaje(2)], "RED", [mensaje(3)], []])
    assert falso.recibir(None).actualizaciones == (mensaje(1), mensaje(2))
    assert falso.recibir(3) == Recepcion(ok=False, codigo_error="RED")
    # El 1 y el 2 quedaron confirmados con offset 3: no vuelven aunque se pida desde el 2.
    assert falso.recibir(2).actualizaciones == (mensaje(3),)
    # Sin offset no se confirma nada: el 3 sigue pendiente.
    assert falso.recibir(None).actualizaciones == (mensaje(3),)
    assert falso.pedidos == [(None, 50), (3, 50), (2, 50), (None, 50)]
    with pytest.raises(AssertionError):
        falso.recibir(4)


def test_el_falso_rechaza_un_paso_desconocido():
    with pytest.raises(ValueError, match="recepciones"):
        EmisorFalso(recepciones=["NO_EXISTE"])
    with pytest.raises(ValueError, match="recepciones"):
        EmisorFalso(recepciones=[[1, 2]])


# --- Bot.procesar: filtro de chat y bitácora ---------------------------------------------------


def test_un_mensaje_del_chat_permitido_se_registra_permitido():
    bot, _, repo = bot_de()
    assert bot.procesar([mensaje(100)], T0) == 101
    assert repo.eventos_bot() == (
        EventoBot(
            id_actualizacion=100, recibido_en=T0, permitido=True, tipo=TipoActualizacion.MENSAJE
        ),
    )


def test_otro_chat_se_ignora_y_queda_sin_texto_ni_chat_id(caplog):
    bot, _, repo = bot_de()
    with caplog.at_level(logging.DEBUG):
        siguiente = bot.procesar(
            [mensaje(200, chat=AJENO, texto=TEXTO_AJENO), boton(201, chat=AJENO, dato=DATO_AJENO)],
            T0,
        )
    assert siguiente == 202  # el offset avanza aunque se ignore
    filas = _filas(repo)
    assert filas == [
        {
            "update_id": 200,
            "received_at": T0,
            "allowed": False,
            "kind": "MENSAJE",
            "action": None,
            "store_code": None,
            "evaluation_id": None,
        },
        {
            "update_id": 201,
            "received_at": T0,
            "allowed": False,
            "kind": "BOTON",
            "action": None,
            "store_code": None,
            "evaluation_id": None,
        },
    ]
    todo = json.dumps(filas, default=str) + caplog.text
    for prohibido in (TEXTO_AJENO, DATO_AJENO, str(AJENO), str(PERMITIDO)):
        assert prohibido not in todo
    # Un solo resumen por vuelta, aunque lleguen muchas.
    assert caplog.text.count("2 actualizaciones de otro chat ignoradas") == 1


def test_sin_chat_no_es_el_permitido():
    bot, _, repo = bot_de()
    bot.procesar([Actualizacion(id=5, tipo=TipoActualizacion.OTRO), boton(6, chat=None)], T0)
    assert [e.permitido for e in repo.eventos_bot()] == [False, False]


def test_un_boton_del_chat_permitido_se_registra_sin_accion_y_pasa_por_su_extension():
    vistos = []

    class BotT63(Bot):
        def _atender_boton(self, actualizacion, evento, instante):
            vistos.append((actualizacion.dato, evento, instante))
            return super()._atender_boton(actualizacion, evento, instante)

    repo = RepositorioAvisosMemoria()
    bot = BotT63(EmisorFalso(), repo, CONFIG)
    assert bot.procesar([boton(7, dato="v:9"), mensaje(8)], T0) == 9
    (evento,) = [e for e in repo.eventos_bot() if e.tipo is TipoActualizacion.BOTON]
    assert evento == EventoBot(
        id_actualizacion=7, recibido_en=T0, permitido=True, tipo=TipoActualizacion.BOTON
    )
    assert vistos == [("v:9", evento, T0)]


def test_ordena_por_update_id_y_sin_nada_deja_el_offset_como_estaba():
    bot, _, repo = bot_de()
    assert bot.procesar([mensaje(12), mensaje(10, chat=AJENO), mensaje(11)], T0) == 13
    assert [e.id_actualizacion for e in repo.eventos_bot()] == [10, 11, 12]
    assert bot.procesar([], T0, 13) == 13
    assert bot.procesar([], T0) is None


def test_lo_ya_registrado_no_se_registra_ni_se_atiende_dos_veces():
    vistos = []

    class BotT63(Bot):
        def _atender_boton(self, actualizacion, evento, instante):
            nuevo = super()._atender_boton(actualizacion, evento, instante)
            vistos.append(nuevo)
            return nuevo

    repo = RepositorioAvisosMemoria()
    bot = BotT63(EmisorFalso(), repo, CONFIG)
    bot.procesar([boton(30), mensaje(31)], T0)
    # Un reinicio a media vuelta: Telegram vuelve a dar lo mismo, una hora después.
    bot.procesar([boton(30), mensaje(31)], T0 + dt.timedelta(hours=1))
    assert [e.recibido_en for e in repo.eventos_bot()] == [T0, T0]
    assert vistos == [True, False]


def test_lo_menor_al_offset_ya_esta_confirmado_y_no_se_atiende():
    bot, _, repo = bot_de()
    assert bot.procesar([mensaje(4), mensaje(5)], T0, 5) == 6
    assert [e.id_actualizacion for e in repo.eventos_bot()] == [5]


def test_procesar_exige_instante_con_zona_y_actualizaciones():
    bot, _, _ = bot_de()
    with pytest.raises(TypeError, match="instante"):
        bot.procesar([], dt.datetime(2026, 12, 15, 18, 0))  # noqa: DTZ001 - a propósito
    with pytest.raises(TypeError, match="actualizaciones"):
        bot.procesar([{"update_id": 1}], T0)


def test_el_bot_necesita_chat_id_receptor_y_bitacora():
    cero = cargar_configuracion_texto(_texto_config(0), origen="T62 chat 0").contenido
    with pytest.raises(ValueError, match="chat_id"):
        Bot(EmisorFalso(), RepositorioAvisosMemoria(), cero)
    with pytest.raises(TypeError, match="emisor"):
        Bot(object(), RepositorioAvisosMemoria(), CONFIG)
    with pytest.raises(TypeError, match="repositorio"):
        Bot(EmisorFalso(), object(), CONFIG)
    with pytest.raises(TypeError, match="configuracion"):
        Bot(EmisorFalso(), RepositorioAvisosMemoria(), {})
    with pytest.raises(ValueError, match="espera_s"):
        Bot(EmisorFalso(), RepositorioAvisosMemoria(), CONFIG, espera_s=60)
    assert str(PERMITIDO) not in repr(Bot(EmisorFalso(), RepositorioAvisosMemoria(), CONFIG))


@pytest.mark.parametrize(
    "campos",
    [
        {"permitido": False, "accion": AccionBot.RECONSULTAR},
        {"permitido": False, "tienda": "tp-cv"},
        {"permitido": False, "evaluacion": UUID(int=1)},
        {"permitido": True, "accion": "RECONSULTAR"},
        {"permitido": 1},
        {"tipo": "MENSAJE"},
        {"id_actualizacion": -1},
        {"recibido_en": dt.datetime(2026, 12, 15)},  # noqa: DTZ001 - a propósito
    ],
)
def test_evento_bot_valida_que_lo_ajeno_no_lleve_datos(campos):
    base = {
        "id_actualizacion": 1,
        "recibido_en": T0,
        "permitido": True,
        "tipo": TipoActualizacion.BOTON,
    }
    with pytest.raises(ValueError):
        EventoBot(**{**base, **campos})


# --- Bot.correr: sondeo largo, fallas y reinicios ---------------------------------------------


def test_correr_avanza_el_offset_aunque_se_ignore():
    bot, emisor, repo = bot_de([[mensaje(1, chat=AJENO)], [mensaje(2)], []])
    bot.correr(Reloj(), dormir=lambda _s: pytest.fail("no debe esperar"), vueltas=3)
    assert emisor.pedidos == [(None, 50), (2, 50), (3, 50)]
    assert [(e.id_actualizacion, e.permitido) for e in repo.eventos_bot()] == [
        (1, False),
        (2, True),
    ]


def test_una_falla_de_red_espera_y_reintenta_sin_perder_actualizaciones():
    # Llega el 5; falla la red tres veces (mientras llegan el 6 y el 7); al volver, están todos.
    pasos = [[mensaje(5)], "RED", "TIEMPO", "HTTP_5XX", [mensaje(6), mensaje(7)], []]
    bot, emisor, repo = bot_de(pasos)
    reloj = Reloj()
    esperas = []

    def dormir(segundos):
        esperas.append(segundos)
        reloj.ahora += dt.timedelta(seconds=segundos)

    bot.correr(reloj, dormir=dormir, vueltas=6)
    assert esperas == [5.0, 10.0, 20.0]
    assert [p for p, _ in emisor.pedidos] == [None, 6, 6, 6, 6, 8]
    assert [e.id_actualizacion for e in repo.eventos_bot()] == [5, 6, 7]
    assert repo.eventos_bot()[1].recibido_en == T0 + dt.timedelta(seconds=35)


def test_las_esperas_tras_fallas_llegan_a_60_s_y_se_reinician_al_recibir():
    bot, _, _ = bot_de(["RED"] * 6 + [[], "HTTP_429"])
    esperas = []
    bot.correr(Reloj(), dormir=esperas.append, vueltas=8)
    assert esperas == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 5.0]


def test_al_reiniciar_lo_ya_registrado_no_se_registra_otra_vez():
    """Arranca sin offset (Telegram puede reiniciar la numeración): lo que Telegram vuelve a
    entregar y ya está en la bitácora no se duplica."""
    repo = RepositorioAvisosMemoria()
    bot, _, _ = bot_de([[mensaje(40), mensaje(41, chat=AJENO)]], repo=repo)
    bot.correr(Reloj(), vueltas=1)
    otro, emisor, _ = bot_de([[mensaje(40), mensaje(41, chat=AJENO), mensaje(42)], []], repo=repo)
    otro.correr(Reloj(T0 + dt.timedelta(hours=1)), vueltas=2)
    assert emisor.pedidos == [(None, 50), (43, 50)]
    assert [(e.id_actualizacion, e.recibido_en) for e in repo.eventos_bot()] == [
        (40, T0),
        (41, T0),
        (42, T0 + dt.timedelta(hours=1)),
    ]


def test_en_un_chat_privado_cuenta_tambien_quien_escribe():
    bot, _, repo = bot_de()
    bot.procesar([mensaje(1, desde=AJENO), boton(2, desde=AJENO), mensaje(3, desde=None)], T0)
    sin_remitente = Actualizacion(id=4, tipo=TipoActualizacion.MENSAJE, chat_id=PERMITIDO)
    bot.procesar([sin_remitente], T0)
    assert [e.permitido for e in repo.eventos_bot()] == [False, False, True, False]


def test_con_un_grupo_basta_el_chat():
    grupo = -100123
    config = cargar_configuracion_texto(_texto_config(grupo), origen="T62 grupo").contenido
    repo = RepositorioAvisosMemoria()
    bot = Bot(EmisorFalso(), repo, config)
    bot.procesar([mensaje(1, chat=grupo, desde=AJENO), mensaje(2, chat=AJENO)], T0)
    assert [e.permitido for e in repo.eventos_bot()] == [True, False]


def test_el_falso_respeta_el_limite():
    falso = EmisorFalso(recepciones=[[mensaje(i) for i in range(1, 16)], []])
    assert [a.id for a in falso.recibir(None).actualizaciones] == list(range(1, 11))
    assert [a.id for a in falso.recibir(11, 50, 2).actualizaciones] == [11, 12]


@pytest.mark.parametrize("malo", [0, 101, True])
def test_recibir_rechaza_un_limite_fuera_de_1_a_100(malo):
    e, _ = t58.emisor(_ok([]))
    with pytest.raises(ValueError, match="limite"):
        e.recibir(1, 50, malo)


def test_una_respuesta_de_hasta_4_mb_se_lee():
    """Diez mensajes muy largos (de otro chat) caben: no dejan al bot sin avanzar."""
    largo = "\U0001f600" * 2048  # 4096 unidades UTF-16, el máximo de Telegram
    crudo = [
        {
            "update_id": i,
            "message": {"chat": {"id": AJENO}, "text": largo, "reply_to_message": {"text": largo}},
        }
        for i in range(10)
    ]
    cuerpo = json.dumps({"ok": True, "result": crudo}, ensure_ascii=True).encode()
    # Con 100 por llamada (lo de Telegram sin limit) pasaría de 1 MB; con 10, cabe de sobra.
    assert len(cuerpo) * 10 > 4_000_000 > len(cuerpo)
    e, _ = t58.emisor(t58.Respuesta(cuerpo))
    assert len(e.recibir(0).actualizaciones) == 10


class _BitacoraQueFalla(RepositorioAvisosMemoria):
    def registrar_evento_bot(self, evento):
        raise ErrorDeConexion("la base no responde")


def test_si_la_base_falla_el_error_sube_sin_avanzar():
    repo = _BitacoraQueFalla()
    bot, emisor, _ = bot_de([[mensaje(1)], []], repo=repo)
    with pytest.raises(ErrorDeConexion):
        bot.correr(Reloj(), vueltas=2)
    assert emisor.pedidos == [(None, 50)]


def test_correr_valida_sus_argumentos_y_la_recepcion():
    bot, _, _ = bot_de()
    with pytest.raises(TypeError, match="reloj"):
        bot.correr(T0)
    with pytest.raises(ValueError, match="vueltas"):
        bot.correr(Reloj(), vueltas=-1)

    class Raro:
        def recibir(self, desplazamiento, espera_s=50):
            return [mensaje(1)]

    with pytest.raises(TypeError, match="Recepcion"):
        Bot(Raro(), RepositorioAvisosMemoria(), CONFIG).correr(Reloj(), vueltas=1)


def test_el_modulo_del_bot_es_puro():
    """Sin red, sin reloj propio y sin importar el cliente de Telegram (design.md §16)."""
    texto = (RAIZ / "src" / "oip" / "avisos" / "bot.py").read_text(encoding="utf-8")
    for prohibido in (
        "import urllib",
        "import socket",
        "import ssl",
        "http.client",
        "oip.avisos.telegram",
        "datetime.now",
        "dt.datetime.now",
        "webhook(",
        "setWebhook",
    ):
        assert prohibido not in texto, prohibido


# --- Bitácora TAB-20 (memoria y PostgreSQL) ----------------------------------------------------

_PARAMS = ["memoria", pytest.param("postgres", marks=pytest.mark.integracion)]


@pytest.fixture(params=_PARAMS)
def repo(request):
    if request.param == "memoria":
        yield RepositorioAvisosMemoria()
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        yield RepositorioAvisosPostgres(motor)
    finally:
        t06._limpiar(motor)
        motor.dispose()


def _evento(ident: int, **campos) -> EventoBot:
    base = {
        "id_actualizacion": ident,
        "recibido_en": T0,
        "permitido": True,
        "tipo": TipoActualizacion.MENSAJE,
    }
    return EventoBot(**{**base, **campos})


def test_la_bitacora_es_parte_del_repositorio(repo):
    assert isinstance(repo, RepositorioAvisos)
    assert isinstance(repo, BitacoraBot)


def test_la_bitacora_registra_una_vez_por_update_id(repo):
    assert repo.ultima_actualizacion_bot() is None
    assert repo.eventos_bot() == ()
    assert repo.registrar_evento_bot(_evento(9))
    assert not repo.registrar_evento_bot(_evento(9, recibido_en=T0 + dt.timedelta(hours=1)))
    assert repo.registrar_evento_bot(_evento(3, permitido=False, tipo=TipoActualizacion.OTRO))
    accion = _evento(
        2**40,
        tipo=TipoActualizacion.BOTON,
        accion=AccionBot.VISITA_FOUND,
        tienda="tp-cv",
        evaluacion=UUID(int=0x62),
    )
    assert repo.registrar_evento_bot(accion)
    assert repo.ultima_actualizacion_bot() == 2**40
    assert repo.eventos_bot() == (
        _evento(3, permitido=False, tipo=TipoActualizacion.OTRO),
        _evento(9),
        accion,
    )


def test_la_bitacora_rechaza_una_accion_fuera_de_un_boton(repo):
    with pytest.raises(ErrorDeIntegridad, match="ck_bot_event_accion_solo_boton"):
        repo.registrar_evento_bot(_evento(1, accion=AccionBot.RECONSULTAR))
    assert repo.eventos_bot() == ()


def test_la_bitacora_rechaza_una_tienda_vacia(repo):
    with pytest.raises((ValueError, ErrorDeIntegridad)):
        repo.registrar_evento_bot(_evento(1, tipo=TipoActualizacion.BOTON, tienda="  "))


def test_bot_de_punta_a_punta_sobre_el_repositorio(repo):
    bot = Bot(
        EmisorFalso(recepciones=[[mensaje(1), mensaje(2, chat=AJENO), boton(3)], []]), repo, CONFIG
    )
    bot.correr(Reloj(), vueltas=2)
    assert [(e.id_actualizacion, e.permitido, e.tipo) for e in repo.eventos_bot()] == [
        (1, True, TipoActualizacion.MENSAJE),
        (2, False, TipoActualizacion.MENSAJE),
        (3, True, TipoActualizacion.BOTON),
    ]


# --- oip bot correr (CLI) ---------------------------------------------------------------------


@pytest.fixture
def entorno(tmp_path):
    ruta = tmp_path / "oip-config.yaml"
    ruta.write_text(t49._texto_v2(), encoding="utf-8")
    return {"OIP_CONFIG": str(ruta)}


def _oip(entorno, repo, emisor, **extra):
    return cli.main(
        ["bot", "correr"],
        entorno=entorno,
        reloj=Reloj(),
        repositorio_avisos=lambda _e, _s: repo,
        emisor=lambda _c, _s: emisor,
        **extra,
    )


def test_cli_bot_correr_recibe_y_registra(entorno):
    repo = RepositorioAvisosMemoria()
    emisor = EmisorFalso(recepciones=[[mensaje(1), mensaje(2, chat=AJENO)], "RED", []])
    esperas = []
    assert _oip(entorno, repo, emisor, dormir=esperas.append, vueltas=3) == 0
    assert [e.permitido for e in repo.eventos_bot()] == [True, False]
    assert esperas == [5.0]
    assert emisor.pedidos == [(None, 50), (3, 50), (3, 50)]


def test_cli_bot_sin_chat_id_o_sin_configuracion_sale_con_2(entorno, tmp_path, capsys):
    ruta = tmp_path / "cero.yaml"
    ruta.write_text(_texto_config(0), encoding="utf-8")
    no_usar = EmisorFalso()
    assert _oip({"OIP_CONFIG": str(ruta)}, RepositorioAvisosMemoria(), no_usar) == 2
    assert "chat_id es 0" in capsys.readouterr().err
    assert _oip({}, RepositorioAvisosMemoria(), no_usar) == 2
    assert "OIP_CONFIG" in capsys.readouterr().err


def test_cli_bot_si_la_base_falla_sale_con_1_para_que_systemd_lo_reinicie(entorno, capsys):
    emisor = EmisorFalso(recepciones=[[mensaje(1)]])
    assert _oip(entorno, _BitacoraQueFalla(), emisor, vueltas=1) == 1
    assert "systemd lo reinicie" in capsys.readouterr().err


def test_cli_bot_sin_token_sale_con_1_sin_la_ruta(entorno, capsys, tmp_path):
    codigo = cli.main(
        ["bot", "correr"],
        entorno=entorno,
        reloj=Reloj(),
        secretos=tmp_path,
        repositorio_avisos=lambda _e, _s: RepositorioAvisosMemoria(),
    )
    assert codigo == 1
    err = capsys.readouterr().err
    assert "oip_telegram_token" in err and str(tmp_path) not in err


def test_cli_bot_usa_el_emisor_de_telegram_con_su_chat_id(entorno, tmp_path):
    (tmp_path / "oip_telegram_token").write_text(TOKEN + "\n", encoding="utf-8")
    vistos = []

    def fabrica(configuracion, secretos):
        emisor = cli._emisor_telegram(configuracion, secretos)
        vistos.append(emisor)
        return EmisorFalso(recepciones=[[]])

    codigo = cli.main(
        ["bot", "correr"],
        entorno=entorno,
        reloj=Reloj(),
        secretos=tmp_path,
        repositorio_avisos=lambda _e, _s: RepositorioAvisosMemoria(),
        emisor=fabrica,
        vueltas=1,
    )
    assert codigo == 0
    (emisor,) = vistos
    assert isinstance(emisor, EmisorTelegram) and isinstance(emisor, Receptor)
    assert f"chat_id={PERMITIDO}" in repr(emisor)


# --- Quadlet oip-bot.container (62.2) ---------------------------------------------------------

QUADLET = "oip-bot.container"


def _valores(seccion: str, clave: str) -> list[str]:
    return t23._valores(QUADLET, seccion, clave)


def test_el_quadlet_del_bot_no_publica_puertos_ni_usa_webhook():
    secciones = {s for s, _, _ in t23._unidad(QUADLET)}
    assert secciones == {"Unit", "Container", "Service", "Install"}
    texto = (t23.QUADLET / QUADLET).read_text(encoding="utf-8")
    assert _valores("Container", "PublishPort") == []
    assert "PublishPort" not in texto
    assert "HostIp" not in texto and t23._TODAS not in texto
    assert "setWebhook" not in texto


def test_el_quadlet_del_bot_arranca_como_oip_avisos():
    assert _valores("Container", "ContainerName") == ["oip-bot"]
    assert _valores("Container", "Exec") == ["oip bot correr"]
    assert _valores("Container", "Image") == ["localhost/oip-core:latest"]
    assert _valores("Container", "Pull") == ["never"]
    assert _valores("Container", "Network") == ["oip-core.network"]
    for clave, valor in (
        ("ReadOnly", "true"),
        ("NoNewPrivileges", "true"),
        ("DropCapability", "all"),
        ("RunInit", "true"),
    ):
        assert _valores("Container", clave) == [valor]
    assert _valores("Container", "Volume") == ["%h/oip/config:/app/config:ro,z"]
    assert sorted(_valores("Container", "Secret")) == sorted(
        f"{n},type=mount,target=/run/secrets/{n}"
        for n in ("oip_avisos_password", "oip_telegram_token")
    )
    assert t23._entorno(QUADLET) == {
        "OIP_DATABASE_URL": "postgresql://oip_avisos@oip-db:5432/oip",
        "OIP_CONFIG": "/app/config/oip-config.yaml",
    }
    assert _valores("Unit", "Wants") == ["oip-db.service"]
    assert _valores("Unit", "After") == ["oip-db.service"]
    assert _valores("Service", "ExecStartPost") == ["%h/oip/bin/oip-salida.sh aplicar oip-bot"]
    assert _valores("Service", "Restart") == ["on-failure"]
    assert _valores("Service", "RestartPreventExitStatus") == ["2"]
    assert _valores("Install", "WantedBy") == ["default.target"]


def test_el_quadlet_del_bot_no_trae_secretos_y_va_con_lf():
    for _, clave, valor in t23._unidad(QUADLET):
        linea = f"{clave}={valor}"
        assert not re.search(r"(?i)(password|token)\w*\s*=", linea), linea
        assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", linea), linea
    assert b"\r\n" not in (t23.QUADLET / QUADLET).read_bytes()
    configparser.ConfigParser(strict=False, interpolation=None).read_string(
        (t23.QUADLET / QUADLET).read_text(encoding="utf-8")
    )


def test_la_regla_de_salida_sirve_para_el_bot():
    texto = (RAIZ / "deploy" / "oip-salida.sh").read_text(encoding="utf-8")
    assert "aplicar oip-bot" in texto
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", "oip-bot")


# --- Runbook §1.14 (62.2) ---------------------------------------------------------------------


def _seccion_1_14() -> str:
    return t23._seccion("### 1.14 Bot de Telegram (parte C; T62)")


def test_cada_bloque_de_1_14_empieza_en_el_clon_y_sin_la_plantilla_hostip():
    seccion = _seccion_1_14()
    bloques = t23._bloques(seccion)
    assert len(bloques) >= 6
    for bloque in bloques:
        assert bloque.splitlines()[0] == t23.DESDE_EL_CLON, bloque
    assert "HostIp" not in seccion


def test_1_14_cubre_el_despliegue_del_bot():
    seccion = _seccion_1_14()
    for frase in (
        "0015_descubiertos_comercios (head)",
        "cp deploy/quadlet/oip-bot.container ~/.config/containers/systemd/",
        "systemctl --user start oip-bot",
        "systemctl --user stop oip-bot",
        "podman port oip-bot",
        "~/oip/bin/oip-salida.sh mostrar oip-bot",
        "FROM bot_event",
        "downgrade 0007_avisos_y_viajes",
        "409",
        "CONNECTION",
    ):
        assert frase in seccion, frase
    assert seccion.index("systemctl --user start oip-bot") < seccion.index("FROM bot_event")
    texto = t23._texto_runbook()
    assert "| `oip-bot` |" in texto.split("### 1.2 ")[0]
    # §1.13 paso 5 (leer el chat_id con getUpdates) avisa que choca con el bot.
    assert "systemctl --user stop\noip-bot" in t23._seccion("### 1.13 Avisos por Telegram")


def test_1_14_solo_habla_con_telegram_y_no_trae_secretos():
    seccion = _seccion_1_14()
    for comercio in ("homedepot", "walmart", "target.com", "bestbuy", "gamestop", "amazon"):
        assert comercio not in seccion.lower()
    assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", seccion)
    assert "--showsecret" in seccion  # solo como patrón de grep, nunca impreso
    hosts = set(re.findall(r"https?://([^/\s`'\"]+)", seccion))
    assert hosts <= {"api.telegram.org"}
