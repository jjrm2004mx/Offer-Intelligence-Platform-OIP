"""T58: cliente de Telegram (CMP-52; design.md §9 y §16 "Token").

``urlopen`` se sustituye en todas las pruebas: ninguna abre la red. El token es sintético.
"""

import io
import json
import logging
import pickle
import ssl
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta

import pytest

from oip.avisos import telegram
from oip.avisos.telegram import (
    URL_BASE,
    Boton,
    CodigoFalla,
    EmisorFalso,
    EmisorTelegram,
    Envio,
    ErrorTelegram,
    leer_token,
)

TOKEN = "123456789:AAH-sintetico_de_prueba_0123456789abcdef"  # noqa: S105 - sintético
CHAT = 424242
T0 = datetime(2026, 12, 15, 18, 0, tzinfo=UTC)


class Reloj:
    def __init__(self):
        self.llamadas = 0

    def __call__(self):
        self.llamadas += 1
        return T0 + timedelta(seconds=self.llamadas)


class Respuesta:
    def __init__(self, cuerpo, status=200):
        self.status = status
        self._datos = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode()
        self.cerrada = False

    def read(self, n=-1):
        return self._datos if n < 0 else self._datos[:n]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cerrada = True


class Abrir:
    """Sustituto de ``urlopen``: guarda la solicitud y devuelve o lanza lo indicado."""

    def __init__(self, resultado):
        self.resultado = resultado
        self.solicitudes = []
        self.tiempos = []

    def __call__(self, solicitud, timeout=None):
        self.solicitudes.append(solicitud)
        self.tiempos.append(timeout)
        if isinstance(self.resultado, BaseException):
            raise self.resultado
        return self.resultado


def emisor(resultado, **kw):
    abrir = Abrir(resultado)
    return EmisorTelegram(TOKEN, CHAT, reloj=Reloj(), abrir=abrir, **kw), abrir


OK = {"ok": True, "result": {"message_id": 77}}


def http_error(codigo):
    return urllib.error.HTTPError(
        f"{URL_BASE}/bot{TOKEN}/sendMessage", codigo, f"error {TOKEN}", {}, io.BytesIO(b"{}")
    )


# --- La solicitud ---------------------------------------------------------------------


def test_arma_el_post_a_send_message_con_el_json_de_9():
    e, abrir = emisor(Respuesta(OK))
    e.enviar("<b>Comprar ya</b> ñ")
    (s,) = abrir.solicitudes
    assert s.full_url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert s.get_method() == "POST"
    assert s.get_header("Content-type") == "application/json"
    assert json.loads(s.data.decode("utf-8")) == {
        "chat_id": CHAT,
        "text": "<b>Comprar ya</b> ñ",
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    assert abrir.tiempos == [10]


def test_los_botones_van_como_inline_keyboard():
    e, abrir = emisor(Respuesta(OK))
    e.enviar("x", [[Boton("Fui", "v:1"), Boton("No fui", "n:1")], [Boton("Ver", "d:1")]])
    cuerpo = json.loads(abrir.solicitudes[0].data)
    assert cuerpo["reply_markup"] == {
        "inline_keyboard": [
            [{"text": "Fui", "callback_data": "v:1"}, {"text": "No fui", "callback_data": "n:1"}],
            [{"text": "Ver", "callback_data": "d:1"}],
        ]
    }


@pytest.mark.parametrize("botones", [[], [[]], ["Fui"], [["Fui"]], "Fui"])
def test_botones_mal_formados_se_rechazan_sin_enviar(botones):
    e, abrir = emisor(Respuesta(OK))
    with pytest.raises(ValueError):
        e.enviar("x", botones)
    assert abrir.solicitudes == []


def test_el_dato_de_un_boton_cabe_en_64_bytes():
    Boton("a", "x" * 64)
    with pytest.raises(ValueError):
        Boton("a", "x" * 65)


@pytest.mark.parametrize("html", ["", "   ", None, b"x"])
def test_sin_texto_no_se_envia(html):
    e, abrir = emisor(Respuesta(OK))
    with pytest.raises(ValueError):
        e.enviar(html)
    assert abrir.solicitudes == []


def test_el_tiempo_limite_es_configurable_y_acotado():
    e, abrir = emisor(Respuesta(OK), tiempo_limite=3)
    e.enviar("x")
    assert abrir.tiempos == [3]
    for malo in (0, -1, 61, True, "10"):
        with pytest.raises(ValueError):
            EmisorTelegram(TOKEN, CHAT, malo)


@pytest.mark.parametrize("chat", ["424242", True, 1.0, None])
def test_chat_id_entero(chat):
    with pytest.raises(ValueError):
        EmisorTelegram(TOKEN, chat)


# --- Entregado y fallas ---------------------------------------------------------------


def test_ok_true_es_entregado_con_el_instante_del_reloj_al_volver():
    e, _ = emisor(Respuesta(OK))
    envio = e.enviar("x")
    assert envio == Envio(entregado=True, instante=T0 + timedelta(seconds=1), id_mensaje=77)


def test_ok_true_sin_message_id_tambien_es_entregado():
    e, _ = emisor(Respuesta({"ok": True}))
    assert e.enviar("x").entregado


@pytest.mark.parametrize(
    ("resultado", "codigo"),
    [
        (TimeoutError("timed out"), CodigoFalla.TIEMPO),
        (urllib.error.URLError(TimeoutError()), CodigoFalla.TIEMPO),
        (urllib.error.URLError("timed out"), CodigoFalla.TIEMPO),
        (urllib.error.URLError("Name or service not known"), CodigoFalla.RED),
        (ConnectionResetError("reset"), CodigoFalla.RED),
        (ssl.SSLError("certificado"), CodigoFalla.RED),
        (OSError("sin red"), CodigoFalla.RED),
        (RuntimeError("cualquier otra"), CodigoFalla.RED),
        (Respuesta({"ok": False, "description": "Bad Request"}), CodigoFalla.RESPUESTA),
        (Respuesta({"ok": "true"}), CodigoFalla.RESPUESTA),
        (Respuesta([1, 2]), CodigoFalla.RESPUESTA),
        (Respuesta(b"<html>no es json</html>"), CodigoFalla.RESPUESTA),
        (Respuesta(b"\xff\xfe"), CodigoFalla.RESPUESTA),
        (Respuesta(b"[" * 100_000 + b"]" * 100_000), CodigoFalla.RESPUESTA),
        (Respuesta(OK, status=204), CodigoFalla.RESPUESTA),
        (Respuesta(OK, status=503), CodigoFalla.HTTP_5XX),
        (Respuesta(OK, status=429), CodigoFalla.HTTP_429),
    ],
)
def test_toda_falla_da_su_codigo_corto(resultado, codigo):
    e, _ = emisor(resultado)
    envio = e.enviar("x")
    assert envio.entregado is False
    assert envio.codigo_error is codigo
    assert envio.instante == T0 + timedelta(seconds=1)


@pytest.mark.parametrize(
    ("estado", "codigo"),
    [
        (429, CodigoFalla.HTTP_429),
        (500, CodigoFalla.HTTP_5XX),
        (502, CodigoFalla.HTTP_5XX),
        (599, CodigoFalla.HTTP_5XX),
        (400, CodigoFalla.RESPUESTA),
        (401, CodigoFalla.RESPUESTA),
        (302, CodigoFalla.RESPUESTA),
    ],
)
def test_estado_http_distinto_de_200(estado, codigo):
    error = http_error(estado)
    e, _ = emisor(error)
    assert e.enviar("x").codigo_error is codigo
    assert error.fp is None or error.fp.closed


def test_respuesta_demasiado_grande_es_respuesta():
    e, _ = emisor(Respuesta(b" " * (telegram._LIMITE_RESPUESTA + 1)))
    assert e.enviar("x").codigo_error is CodigoFalla.RESPUESTA


def test_la_respuesta_se_cierra():
    r = Respuesta(OK)
    e, _ = emisor(r)
    e.enviar("x")
    assert r.cerrada


# --- El token no se filtra ------------------------------------------------------------


def test_el_token_no_aparece_en_repr_ni_str():
    e, _ = emisor(Respuesta(OK))
    assert TOKEN not in repr(e) and TOKEN not in str(e)
    assert TOKEN.split(":")[1] not in repr(e)
    assert "oculto" in repr(e)


def test_el_emisor_no_se_serializa():
    e, _ = emisor(Respuesta(OK))
    with pytest.raises(TypeError) as info:
        pickle.dumps(e)
    assert TOKEN not in str(info.value)


RESULTADOS = [
    Respuesta(OK),
    Respuesta({"ok": False, "description": f"token {TOKEN}"}),
    Respuesta(f"no json {TOKEN}".encode()),
    http_error(429),
    http_error(500),
    http_error(401),
    urllib.error.URLError(f"falla en {URL_BASE}/bot{TOKEN}"),
    TimeoutError(f"{TOKEN}"),
    RuntimeError(f"{TOKEN}"),
]


@pytest.mark.parametrize("resultado", RESULTADOS)
def test_el_token_y_el_texto_no_aparecen_en_los_logs_ni_en_el_envio(resultado, caplog):
    caplog.set_level(logging.DEBUG)
    e, _ = emisor(resultado)
    envio = e.enviar("texto secreto del aviso")
    assert caplog.records, "el envío deja una línea de log"
    for registro in caplog.records:
        texto = registro.getMessage() + repr(registro.args) + str(registro.exc_info)
        assert TOKEN not in texto
        assert "texto secreto" not in texto
    assert TOKEN not in repr(envio)


@pytest.mark.parametrize(
    "malo",
    [
        "",
        "sin-dos-puntos",
        "123:corto",
        f"{TOKEN}/../x",
        "\u0661\u0662\u0663:" + "A" * 35,
        "123:" + "\u00e1" * 35,
        123,
        None,
    ],
)
def test_un_token_mal_formado_falla_sin_mostrarlo(malo):
    with pytest.raises(ErrorTelegram) as info:
        EmisorTelegram(malo, CHAT)
    assert str(malo) not in str(info.value) or malo == ""


# --- Leer el token del secreto --------------------------------------------------------


def test_lee_el_token_del_secreto(tmp_path):
    ruta = tmp_path / "oip_telegram_token"
    ruta.write_text(f"{TOKEN}\n", "utf-8")
    assert leer_token(ruta) == TOKEN


def test_la_ruta_por_omision_es_el_podman_secret():
    assert str(telegram.RUTA_TOKEN) == "/run/secrets/oip_telegram_token"


@pytest.mark.parametrize(
    ("contenido", "frase"),
    [(None, "no se pudo leer"), ("", "vacío"), (" \n", "vacío"), ("hola", "formato")],
)
def test_secreto_inexistente_vacio_o_mal_formado(tmp_path, contenido, frase):
    carpeta = tmp_path / "secretos-privados"
    carpeta.mkdir()
    ruta = carpeta / "oip_telegram_token"
    if contenido is not None:
        ruta.write_text(contenido, "utf-8")
    with pytest.raises(ErrorTelegram) as info:
        leer_token(ruta)
    mensaje = str(info.value)
    assert frase in mensaje
    assert "oip_telegram_token" in mensaje
    assert str(carpeta) not in mensaje and "secretos-privados" not in mensaje
    assert "hola" not in mensaje
    assert info.value.__cause__ is None and info.value.__context__ is None


def test_secreto_que_no_es_utf8(tmp_path):
    ruta = tmp_path / "oip_telegram_token"
    ruta.write_bytes(b"\xff\xfe")
    with pytest.raises(ErrorTelegram, match="no se pudo leer"):
        leer_token(ruta)


# --- Apertura por omisión: TLS del sistema y sin redirecciones ------------------------


def test_la_apertura_por_omision_usa_tls_del_sistema_y_no_sigue_redirecciones(monkeypatch):
    contexto = ssl.create_default_context()
    monkeypatch.setattr(telegram.ssl, "create_default_context", lambda: contexto)
    vistos = {}

    class Abridor:
        def open(self, solicitud, timeout):
            vistos["solicitud"], vistos["timeout"] = solicitud, timeout
            return Respuesta(OK)

    def build_opener(*manejadores):
        vistos["manejadores"] = manejadores
        return Abridor()

    monkeypatch.setattr(telegram.urllib.request, "build_opener", build_opener)
    e = EmisorTelegram(TOKEN, CHAT, reloj=Reloj())
    assert e.enviar("x").entregado
    https = [m for m in vistos["manejadores"] if isinstance(m, urllib.request.HTTPSHandler)]
    assert len(https) == 1 and https[0]._context is contexto
    redir = [m for m in vistos["manejadores"] if isinstance(m, urllib.request.HTTPRedirectHandler)]
    assert len(redir) == 1
    assert redir[0].redirect_request(None, None, 302, "", {}, "https://otro.example/") is None
    assert vistos["timeout"] == 10


# --- EmisorFalso ----------------------------------------------------------------------


def test_emisor_falso_sigue_el_guion():
    falso = EmisorFalso(["HTTP_5XX", CodigoFalla.TIEMPO, True], reloj=Reloj())
    a, b, c = falso.enviar("uno"), falso.enviar("dos"), falso.enviar("tres", [[Boton("a", "b")]])
    assert (a.entregado, a.codigo_error) == (False, CodigoFalla.HTTP_5XX)
    assert (b.entregado, b.codigo_error) == (False, CodigoFalla.TIEMPO)
    assert c.entregado and c.instante == T0 + timedelta(seconds=3)
    assert [h for h, _ in falso.enviados] == ["uno", "dos", "tres"]
    assert falso.pendientes == 0
    with pytest.raises(AssertionError):
        falso.enviar("cuatro")


@pytest.mark.parametrize("paso", [False, "OTRO", 1, None])
def test_emisor_falso_rechaza_pasos_desconocidos(paso):
    with pytest.raises(ValueError):
        EmisorFalso([paso])


def test_emisor_falso_valida_como_el_real():
    falso = EmisorFalso([True])
    with pytest.raises(ValueError):
        falso.enviar("")
    with pytest.raises(ValueError):
        falso.enviar("x", [[]])
    assert falso.pendientes == 1


# --- Envio ----------------------------------------------------------------------------


def test_envio_es_coherente():
    with pytest.raises(ValueError):
        Envio(entregado=True, instante=T0, codigo_error=CodigoFalla.RED)
    with pytest.raises(ValueError):
        Envio(entregado=False, instante=T0)
    with pytest.raises(ValueError):
        Envio(entregado=True, instante=datetime(2026, 12, 15))  # noqa: DTZ001
    with pytest.raises(ValueError):
        Envio(entregado=False, instante=T0, codigo_error="RED")


def test_un_reloj_sin_zona_se_rechaza():
    sin_zona = datetime(2026, 12, 15)  # noqa: DTZ001
    e = EmisorTelegram(TOKEN, CHAT, reloj=lambda: sin_zona, abrir=Abrir(Respuesta(OK)))
    with pytest.raises(ValueError):
        e.enviar("x")


def test_los_codigos_son_los_de_9():
    assert {c.value for c in CodigoFalla} == {"TIEMPO", "HTTP_429", "HTTP_5XX", "RED", "RESPUESTA"}
