"""Mensajes de Telegram (CMP-51; guía de estilo §10; design.md §8; DEC-345 20).

Cada función recibe un modelo ya armado y devuelve el HTML de Telegram (``parse_mode=HTML``)
del mensaje: aviso inmediato, agrupado, resumen y aviso de tienda. Todo texto variable pasa
por ``html.escape``; los montos, por ``formatear_monto`` y los porcentajes, por
``formatear_porcentaje`` (DEC-060). Las etiquetas salen de ``oip.lectura.textos`` y las
antigüedades de ``oip.lectura.formato.Momento``.

Ningún mensaje lleva ``chat_id``, token, IP, datos de clientes ni URL de comercios: el único
enlace es "Abrir en OIP" (o "Ver todas en OIP"), hacia el tablero (CTR-20), dentro de un
``href``. Los teclados en línea de los avisos de tienda física y recoger en tienda (T63) salen
de ``teclado_tienda`` y ``teclado_visita`` como filas de ``(texto, callback_data)`` firmadas con
``oip.avisos.botones``; el servicio y el bot las pasan a ``telegram.Boton``.

Puro: sin reloj, sin I/O y sin red. ``desarrollo=True`` antepone la línea de modo desarrollo
(``OIP_AVISOS_MODO=desarrollo``; la lectura de la variable es del servicio, T59).
"""

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import time
from decimal import Decimal
from enum import StrEnum
from html import escape
from urllib.parse import quote, urlsplit
from uuid import UUID

from oip.avisos.botones import AccionBoton, DatoBoton, FirmaBotones
from oip.catalogos import Canal, Confianza, Nivel, Zona
from oip.dinero import formatear_monto, formatear_porcentaje
from oip.lectura import textos
from oip.lectura.formato import Momento
from oip.viajes.rutas import Recomendacion

__all__ = [
    "BOTONES_VISITA",
    "BOTON_RECONSULTAR",
    "BOTON_REGISTRAR",
    "AvisoBusquedaLista",
    "AvisoOperativo",
    "AvisoTienda",
    "FilaTeclado",
    "LineaAgrupado",
    "LineaResumen",
    "MensajeInmediato",
    "PREFIJO_DESARROLLO",
    "Resumen",
    "SucursalMensaje",
    "ViajeMensaje",
    "RecomendadaBusqueda",
    "mensaje_agrupado",
    "mensaje_busqueda_lista",
    "mensaje_busqueda_tarde",
    "mensaje_inmediato",
    "mensaje_operativo",
    "mensaje_resumen",
    "mensaje_boton_invalido",
    "mensaje_pedir_visita",
    "mensaje_reconsulta",
    "mensaje_tienda",
    "mensaje_visita_registrada",
    "teclado_tienda",
    "teclado_visita",
]

#: Primera línea de todo mensaje en modo desarrollo (guía §10.3; DEC-121).
PREFIJO_DESARROLLO = "🧪 <b>MODO DESARROLLO</b> — datos de prueba"
RETIROS = "⚠️ Revisar retiros antes de comprar"  # S-16: el Inc. 1 no tiene dato de retiros
NO_CONFIRMADO = "⚠️ No se pudo confirmar la disponibilidad"  # RN-007 §11 (re-consulta fallida)
_SEP = " · "

#: Emoji por nivel (guía §10.1). Vigilar no se avisa.
_EMOJI = {Nivel.COMPRAR_YA: "⚡", Nivel.MUY_RECOMENDABLE: "✅", Nivel.RECOMENDABLE: "👍"}
_VIAJE = {
    Recomendacion.IR: "ir",
    Recomendacion.EN_ESPERA: "en espera",
    Recomendacion.NO_IR: "no ir",
}


def _exigir_monto(valor: object, nombre: str) -> None:
    if isinstance(valor, float) or not isinstance(valor, Decimal):
        raise TypeError(f"{nombre} debe ser Decimal")


def _monto(valor: Decimal) -> str:
    return f"<code>{escape(formatear_monto(valor))}</code>"


def _producto(marca: str | None, modelo: str | None) -> str:
    texto = " ".join(p.strip() for p in (marca, modelo) if p and p.strip())
    return escape(texto or textos.AUSENTE)


def _url_base(url_tablero: str) -> str:
    partes = urlsplit(url_tablero)
    if partes.scheme not in ("http", "https") or not partes.netloc:
        raise ValueError("url_tablero debe ser una URL http o https del tablero (CTR-20)")
    return url_tablero.rstrip("/")


def _enlace(url: str, texto: str) -> str:
    return f'<a href="{escape(url, quote=True)}">{texto}</a>'


def _enlace_evaluacion(url_tablero: str, evaluacion: Hashable) -> str:
    destino = f"{_url_base(url_tablero)}/evaluaciones/{quote(str(evaluacion), safe='')}"
    return _enlace(destino, "Abrir en OIP")


def _con_prefijo(lineas: Sequence[str], desarrollo: bool) -> str:
    return "\n".join([PREFIJO_DESARROLLO, *lineas] if desarrollo else lineas)


def _emoji(nivel: Nivel) -> str:
    if nivel not in _EMOJI:
        raise ValueError(f"el nivel {nivel.value} no se avisa por Telegram (guía §10.1)")
    return _EMOJI[nivel]


# --- Modelos -----------------------------------------------------------------------------


@dataclass(frozen=True)
class SucursalMensaje:
    """Una sucursal del aviso: comercio (código de PAR-02), nombre para mostrar, zona (``None``
    sin distancia), confianza del viaje y momento del dato de disponibilidad."""

    cadena: str
    nombre: str
    zona: Zona | None
    confianza: Confianza | None
    dato: Momento | None


@dataclass(frozen=True)
class ViajeMensaje:
    """La recomendación del viaje con su ganancia y su costo (CMP-44, CMP-45).

    ``llamar``: RN-007 §4.1 recomienda llamar antes de ir. ``no_confirmado``: la última
    re-consulta falló (RN-007 §11)."""

    recomendacion: Recomendacion
    ganancia: Decimal
    costo: Decimal
    llamar: bool = False
    no_confirmado: bool = False

    def __post_init__(self) -> None:
        _exigir_monto(self.ganancia, "ganancia")
        _exigir_monto(self.costo, "costo")


@dataclass(frozen=True)
class MensajeInmediato:
    """Un aviso inmediato (un aviso por cadena, C6).

    - ``nivel`` es ``evaluation.alert_level`` (S-33) y ``canal``, el ``chosen_channel``.
    - ``sucursales`` en el orden de ``DecisionAviso.oportunidades`` (por cercanía a la garita);
      vacío en compras por envío (la línea "dónde" dice "{comercio} en línea").
    - ``mejor_ganancia`` (canal y su ``total_profit``) y ``mejor_nivel`` (canal) por separado.
    - ``viaje``: solo en tienda física y recoger en tienda.
    """

    evaluacion: Hashable
    nivel: Nivel
    canal: Canal
    cadena: str
    marca: str | None
    modelo: str | None
    mejor_ganancia: tuple[Canal, Decimal]
    mejor_nivel: Canal
    sucursales: tuple[SucursalMensaje, ...] = ()
    viaje: ViajeMensaje | None = None

    def __post_init__(self) -> None:
        _exigir_monto(self.mejor_ganancia[1], "mejor_ganancia")


@dataclass(frozen=True)
class LineaAgrupado:
    """Una oportunidad del aviso agrupado: nivel, producto, cadena y la ganancia que se
    muestra (la del viaje en tienda, la del canal elegido en envío; la elige el servicio)."""

    nivel: Nivel
    cadena: str
    marca: str | None
    modelo: str | None
    ganancia: Decimal

    def __post_init__(self) -> None:
        _exigir_monto(self.ganancia, "ganancia")


@dataclass(frozen=True)
class LineaResumen:
    """Una oportunidad Recomendable del resumen: margen por unidad, margen % y rendimiento
    mensual (RN-005), sin redondear; el orden del resumen es por ``rendimiento_mensual``."""

    cadena: str
    marca: str | None
    modelo: str | None
    margen: Decimal
    margen_pct: Decimal
    rendimiento_mensual: Decimal
    en_linea: bool = False

    def __post_init__(self) -> None:
        _exigir_monto(self.margen, "margen")
        _exigir_monto(self.margen_pct, "margen_pct")
        _exigir_monto(self.rendimiento_mensual, "rendimiento_mensual")


@dataclass(frozen=True)
class Resumen:
    """El resumen de las 8:00 o las 18:00 (DEC-345 11): recomendables, las que ya no se
    recomiendan (producto y cadena) y las tiendas a las que les falta la distancia."""

    hora: time
    recomendables: tuple[LineaResumen, ...] = ()
    ya_no_recomendadas: tuple[tuple[str, str | None, str | None], ...] = ()
    sin_distancia: tuple[str, ...] = ()


@dataclass(frozen=True)
class AvisoTienda:
    """Aviso de precios distintos de una tienda (C14 a; DEC-345 10)."""

    tienda: str
    distintas: int
    ultimas: int

    def __post_init__(self) -> None:
        if not 0 < self.distintas <= self.ultimas:
            raise ValueError("distintas debe estar entre 1 y ultimas")


# --- Mensajes ----------------------------------------------------------------------------


def _donde(sucursal: SucursalMensaje) -> str:
    zona = textos.etiqueta(sucursal.zona) if sucursal.zona is not None else "sin distancia"
    confianza = (
        textos.etiqueta(sucursal.confianza) if sucursal.confianza is not None else textos.AUSENTE
    )
    antiguedad = sucursal.dato.relativo if sucursal.dato is not None else textos.AUSENTE
    return _SEP.join(
        (
            escape(textos.comercio(sucursal.cadena)),
            f"{escape(sucursal.nombre)} ({escape(zona)})",
            f"Confianza {escape(confianza)}",
            escape(antiguedad),
        )
    )


def _viaje(viaje: ViajeMensaje) -> str:
    partes = [
        f"Viaje: {_VIAJE[viaje.recomendacion]}",
        f"ganancia {_monto(viaje.ganancia)}",
        f"costo {_monto(viaje.costo)}",
    ]
    if viaje.llamar:
        partes.append("llamar antes de ir")
    return _SEP.join(partes)


def mensaje_inmediato(
    aviso: MensajeInmediato, *, url_tablero: str, desarrollo: bool = False
) -> str:
    """Aviso inmediato en el orden fijo de la guía §10.2: nivel y canal, producto, dónde
    (sucursales), viaje, mejor ganancia y mejor nivel, retiros y enlace."""
    canal_ganancia, ganancia = aviso.mejor_ganancia
    lineas = [
        f"{_emoji(aviso.nivel)} <b>{escape(textos.etiqueta(aviso.nivel))}</b>"
        f"{_SEP}{escape(textos.etiqueta(aviso.canal))}",
        f"<b>{_producto(aviso.marca, aviso.modelo)}</b>",
    ]
    if aviso.sucursales:
        lineas.extend(_donde(s) for s in aviso.sucursales)
    else:
        lineas.append(f"{escape(textos.comercio(aviso.cadena))} en línea")
    if aviso.viaje is not None:
        lineas.append(_viaje(aviso.viaje))
    lineas.append(
        f"Mejor ganancia: {escape(textos.etiqueta(canal_ganancia))} {_monto(ganancia)}"
        f"{_SEP}Mejor nivel: {escape(textos.etiqueta(aviso.mejor_nivel))}"
    )
    if aviso.viaje is not None and aviso.viaje.no_confirmado:
        lineas.append(NO_CONFIRMADO)
    lineas.append(RETIROS)
    lineas.append(_enlace_evaluacion(url_tablero, aviso.evaluacion))
    return _con_prefijo(lineas, desarrollo)


def mensaje_agrupado(
    oportunidades: Sequence[LineaAgrupado], *, url_tablero: str, desarrollo: bool = False
) -> str:
    """Aviso agrupado (S-29): encabezado ``⚡ {n} oportunidades en la última hora`` y una línea
    por oportunidad, en el orden en que se acumularon."""
    if not oportunidades:
        raise ValueError("un aviso agrupado lleva al menos una oportunidad")
    n = len(oportunidades)
    lineas = [f"⚡ {n} {'oportunidad' if n == 1 else 'oportunidades'} en la última hora", ""]
    for i, o in enumerate(oportunidades, start=1):
        lineas.append(
            f"{i}. {_emoji(o.nivel)} <b>{escape(textos.etiqueta(o.nivel))}</b>"
            f"{_SEP}{_producto(o.marca, o.modelo)}"
            f"{_SEP}{escape(textos.comercio(o.cadena))}"
            f"{_SEP}ganancia {_monto(o.ganancia)}"
        )
    lineas += ["", RETIROS, _enlace(f"{_url_base(url_tablero)}/", "Ver todas en OIP")]
    return _con_prefijo(lineas, desarrollo)


def mensaje_resumen(resumen: Resumen, *, url_tablero: str, desarrollo: bool = False) -> str:
    """Resumen de las 8:00 y las 18:00 (guía §10.3): recomendables por rendimiento mensual
    (mayor primero; empate en el orden recibido), después "Ya no recomendado" y "Registra la
    distancia de …" (DEC-345 11). El resumen no cuenta en la ventana (S-29)."""
    n = len(resumen.recomendables)
    lineas = [
        f"👍 <b>Resumen {resumen.hora:%H:%M}</b>"
        f"{_SEP}{n} {'recomendable' if n == 1 else 'recomendables'}"
    ]
    ordenadas = sorted(resumen.recomendables, key=lambda r: -r.rendimiento_mensual)
    if ordenadas:
        lineas.append("")
    for i, r in enumerate(ordenadas, start=1):
        donde = escape(textos.comercio(r.cadena)) + (" en línea" if r.en_linea else "")
        lineas.append(f"{i}. <b>{_producto(r.marca, r.modelo)}</b>{_SEP}{donde}")
        lineas.append(
            f"   Margen {_monto(r.margen)} ({escape(formatear_porcentaje(r.margen_pct))})"
            f"{_SEP}Rinde {escape(formatear_porcentaje(r.rendimiento_mensual))}/mes"
        )
    if resumen.ya_no_recomendadas:
        lineas += ["", "<b>Ya no recomendado</b>"]
        lineas.extend(
            f"• {_producto(marca, modelo)}{_SEP}{escape(textos.comercio(cadena))}"
            for cadena, marca, modelo in resumen.ya_no_recomendadas
        )
    if resumen.sin_distancia:
        lineas.append("")
        lineas.extend(f"Registra la distancia de {escape(t)}" for t in resumen.sin_distancia)
    if ordenadas:
        lineas += ["", RETIROS]
    lineas += ["", _enlace(f"{_url_base(url_tablero)}/", "Ver todas en OIP")]
    return _con_prefijo(lineas, desarrollo)


def mensaje_tienda(aviso: AvisoTienda, *, desarrollo: bool = False) -> str:
    """Aviso de tienda (C14 a): ``🏬 {tienda}: 2 de las últimas 5 visitas con precio distinto
    al de la página``. No cuenta en la ventana (S-29)."""
    linea = (
        f"🏬 {escape(aviso.tienda)}: {aviso.distintas} de las últimas {aviso.ultimas} visitas "
        "con precio distinto al de la página"
    )
    return _con_prefijo([linea], desarrollo)


# --- Avisos operativos 🛑 de la parte A (T65; guía §10.1) -------------------------------


@dataclass(frozen=True, slots=True)
class AvisoOperativo:
    """Lo que dice un aviso 🛑 (TAB-24). ``clase`` es ``PAUSA``, ``WORKER_CAIDO`` o
    ``IDENTIDAD``; con ``PAUSA``, el comercio, la tasa y ``hasta`` (``None`` = hasta autorizar,
    ya como texto de fecha de la guía §11). ``silencio_min`` es ``worker_silence_minutes``."""

    clase: str
    comercio: str | None = None
    bloqueadas: int | None = None
    total: int | None = None
    hasta: str | None = None
    silencio_min: int | None = None
    motivo: str | None = None  # DESCUBRIMIENTO_ALTO: el motivo de CTR-35 §3 (T77)


#: El motivo de un ``ALTO`` de descubrimiento en palabras (CTR-35 §3; T77).
MOTIVOS_ALTO = {
    "CAPTCHA": "la página pidió una prueba de “no soy un robot”",
    "ACCESO_NEGADO": "la página negó el acceso",
    "PAGINA_EN_BLANCO": "la página salió en blanco",
    "ERROR_DE_PAGINA": "la página dio un error",
    "TIENDA_DISTINTA": "la página mostraba otra tienda",
    "OTRO": "algo raro en la página",
}


def mensaje_operativo(aviso: AvisoOperativo, *, desarrollo: bool = False) -> str:
    """El 🛑 de un problema operativo de la parte A (guía §10.1): un comercio en pausa por
    bloqueo, el Worker caído, un latido con una identidad no autorizada o el descubrimiento
    detenido por un ``ALTO`` de la fuente externa (DEC-355; T77). No cuenta en la
    ventana. Sin IP, equipo, token ni texto del comercio."""
    if aviso.clase == "PAUSA":
        if aviso.comercio is None or aviso.bloqueadas is None or aviso.total is None:
            raise ValueError("un aviso de pausa necesita el comercio y la tasa")
        lineas = [
            f"🛑 <b>Comercio en pausa</b>{_SEP}{escape(textos.comercio(aviso.comercio))}",
            f"{aviso.bloqueadas} de {aviso.total} consultas bloqueadas en la última hora",
        ]
        if aviso.hasta is None:
            lineas.append(
                "Sigue en pausa hasta que la autorices: "
                f"<code>oip adquisicion autorizar {escape(aviso.comercio)}</code>"
            )
        else:
            lineas.append(f"Se reanuda el {escape(aviso.hasta)}")
    elif aviso.clase == "WORKER_CAIDO":
        minutos = "" if aviso.silencio_min is None else f" en {aviso.silencio_min} min"
        lineas = [
            "🛑 <b>Worker caído</b>",
            f"Sin latido{minutos} y hay trabajos esperando.",
            "No se consulta ningún comercio hasta que vuelva.",
        ]
    elif aviso.clase == "DESCUBRIMIENTO_ALTO":
        if aviso.comercio is None or aviso.motivo not in MOTIVOS_ALTO:
            raise ValueError("un aviso de descubrimiento detenido necesita el comercio y el motivo")
        lineas = [
            f"🛑 <b>Descubrimiento detenido</b>{_SEP}{escape(textos.comercio(aviso.comercio))}",
            f"Se detuvo al primer bloqueo: {escape(MOTIVOS_ALTO[aviso.motivo])}.",
            "El seguimiento con SerpApi sigue. Para reanudar: "
            "<code>oip-worker descubrimiento reanudar --por &lt;nombre&gt;</code>",
        ]
    elif aviso.clase == "IDENTIDAD":
        lineas = [
            "🛑 <b>Worker no autorizado</b>",
            "Un latido llegó con una fase o un equipo distintos de los autorizados.",
            "No recibe trabajos hasta que coincidan.",
        ]
    else:
        raise ValueError("clase de aviso operativo desconocida")
    return _con_prefijo(lineas, desarrollo)


# --- Búsqueda por artículo 🔎 y 🛑 de la parte D (T73; guía §10.1; DEC-351 21) ----------


@dataclass(frozen=True, slots=True)
class RecomendadaBusqueda:
    """La recomendada de una búsqueda para el 🔎: comercio (código de cadena), sucursal (o
    ``None`` = en línea), total, disponibilidad y, si aplican, el ahorro y los costos aparte
    de "Jesús compra y entrega" (viaje + entrega; ``viaje`` ``None`` = sin distancia)."""

    cadena: str
    sucursal: str | None
    total: Decimal
    disponibilidad: StrEnum | str
    ahorro: Decimal | None = None
    viaje: Decimal | None = None
    entrega: Decimal | None = None


@dataclass(frozen=True, slots=True)
class AvisoBusquedaLista:
    """Lo que dice el 🔎 (design.md §7). ``modelos`` son los 1 a 3 textos de la solicitud (sin
    el alias del cliente); ``sin_opciones`` es el texto del resultado sin recomendada
    ("sin opciones disponibles" o "sin resultados, revisar el modelo")."""

    numero: int
    modelos: tuple[str, ...]
    recomendada: RecomendadaBusqueda | None
    sin_opciones: str | None = None


def _enlace_busqueda(url_tablero: str, numero: int, texto: str) -> str:
    return _enlace(f"{_url_base(url_tablero)}/solicitudes/{int(numero)}", texto)


def mensaje_busqueda_lista(
    aviso: AvisoBusquedaLista, *, url_tablero: str, desarrollo: bool = False
) -> str:
    """🔎 Búsqueda N lista: modelo, recomendada (comercio y sucursal, total, disponibilidad),
    ahorro, costos aparte y el enlace al detalle en el tablero. Sin alias ni URL del comercio."""
    lineas = [
        f"🔎 <b>Búsqueda {int(aviso.numero)} lista</b>",
        f"<b>{escape(' · '.join(aviso.modelos))}</b>",
    ]
    r = aviso.recomendada
    if r is None:
        texto = aviso.sin_opciones or "sin opciones disponibles"
        lineas.append(escape(texto[:1].upper() + texto[1:]))
        if texto == "sin opciones disponibles":
            lineas.append("Repetir la búsqueda más tarde")
        elif texto == "elige el artículo":
            lineas.append("Hay artículos parecidos: ábrela y di cuál es")
    else:
        for nombre in ("total", "ahorro", "viaje", "entrega"):
            valor = getattr(r, nombre)
            if valor is not None:
                _exigir_monto(valor, nombre)
        donde = "en línea" if r.sucursal is None else escape(r.sucursal)
        lineas.append(
            f"Recomendada: {escape(textos.comercio(r.cadena))} {donde}{_SEP}{_monto(r.total)}"
            f"{_SEP}{escape(textos.etiqueta(r.disponibilidad))}"
        )
        if r.ahorro is not None:
            lineas.append(f"Ahorro frente a la siguiente: {_monto(r.ahorro)}")
        if r.entrega is not None:
            if r.viaje is None:
                lineas.append(f"Aparte: entrega {_monto(r.entrega)} (viaje sin distancia)")
            else:
                lineas.append(
                    f"Aparte: viaje {_monto(r.viaje)} + entrega {_monto(r.entrega)}"
                    f" = {_monto(r.viaje + r.entrega)}"
                )
    lineas.append(_enlace_busqueda(url_tablero, aviso.numero, "Abrir en OIP"))
    return _con_prefijo(lineas, desarrollo)


def mensaje_busqueda_tarde(
    numero: int, faltan: Sequence[str], *, url_tablero: str, desarrollo: bool = False
) -> str:
    """🛑 Búsqueda N sin terminar a la hora: los comercios que faltan y el enlace al parcial."""
    nombres = ", ".join(escape(textos.comercio(c)) for c in faltan) or textos.AUSENTE
    lineas = [
        f"🛑 <b>Búsqueda {int(numero)} sin terminar a la hora</b>",
        f"Faltan: {nombres}",
        _enlace_busqueda(url_tablero, numero, "Ver el resultado parcial en OIP"),
    ]
    return _con_prefijo(lineas, desarrollo)


# --- Botones del bot (T63; guía §10.2; DEC-343) ------------------------------------------

#: Textos de los botones del aviso de tienda física y recoger en tienda (guía §10.2).
BOTON_RECONSULTAR = "Re-consultar tienda"
BOTON_REGISTRAR = "Registrar visita"
#: Las cuatro respuestas de "Registrar visita", en el orden de ``store_visit.result``.
BOTONES_VISITA: tuple[tuple[AccionBoton, str], ...] = (
    (AccionBoton.FOUND, "Encontrado"),
    (AccionBoton.NOT_FOUND, "No encontrado"),
    (AccionBoton.DIFFERENT_PRICE, "Precio distinto"),
    (AccionBoton.CONFIRMED_BY_CALL, "Confirmado por llamada"),
)
_RESULTADO_VISITA = dict(BOTONES_VISITA)

#: Una fila de un teclado en línea: ``(texto, callback_data)`` por botón.
FilaTeclado = tuple[tuple[str, str], ...]


def _exigir_firma(firma: object) -> None:
    if not isinstance(firma, FirmaBotones):
        raise TypeError("firma: se esperaba un FirmaBotones")


def teclado_tienda(
    sucursales: Sequence[tuple[str, UUID]], firma: FirmaBotones
) -> tuple[FilaTeclado, ...]:
    """Teclado del aviso de tienda física o recoger en tienda: por cada sucursal (código de la
    tienda y su evaluación, en el orden del aviso), "Re-consultar tienda" (obligatorio,
    arquitectura §6.3.1) y "Registrar visita". Con más de una sucursal, cada botón nombra la
    suya. Sin sucursales, sin teclado (``()``)."""
    _exigir_firma(firma)
    filas: list[FilaTeclado] = []
    varias = len(sucursales) > 1
    for tienda, evaluacion in sucursales:
        if not isinstance(tienda, str) or not tienda.strip():
            raise ValueError("sucursales: cada una lleva el código de su tienda")
        reconsultar = f"Re-consultar {tienda}" if varias else BOTON_RECONSULTAR
        registrar = f"{BOTON_REGISTRAR} {tienda}" if varias else BOTON_REGISTRAR
        filas.append(
            (
                (reconsultar, firma.firmar(DatoBoton(AccionBoton.RECONSULTAR, evaluacion))),
                (registrar, firma.firmar(DatoBoton(AccionBoton.REGISTRAR_VISITA, evaluacion))),
            )
        )
    return tuple(filas)


def teclado_visita(evaluacion: UUID, firma: FirmaBotones) -> tuple[FilaTeclado, ...]:
    """Las cuatro respuestas de "Registrar visita", en dos filas."""
    _exigir_firma(firma)
    botones = [(texto, firma.firmar(DatoBoton(a, evaluacion))) for a, texto in BOTONES_VISITA]
    return (tuple(botones[:2]), tuple(botones[2:]))


def mensaje_pedir_visita(tienda: str, *, desarrollo: bool = False) -> str:
    """Respuesta a "Registrar visita": pide el resultado con ``teclado_visita``."""
    return _con_prefijo(
        [f"📝 <b>{BOTON_REGISTRAR}</b>{_SEP}{escape(tienda)}", "¿Qué pasó en la tienda?"],
        desarrollo,
    )


def mensaje_visita_registrada(tienda: str, accion: AccionBoton, *, desarrollo: bool = False) -> str:
    """Confirmación corta de una visita guardada (``store_visit`` con origen telegram)."""
    if accion not in _RESULTADO_VISITA:
        raise ValueError("accion: se esperaba un resultado de visita")
    return _con_prefijo(
        [f"✅ Visita registrada{_SEP}{escape(tienda)}: {_RESULTADO_VISITA[accion]}"], desarrollo
    )


def mensaje_reconsulta(
    tienda: str, confirmadas: int, fallidas: int, *, desarrollo: bool = False
) -> str:
    """Resultado de "Re-consultar tienda" (C8). Una falla dice "No se pudo confirmar la
    disponibilidad" (RN-007 §11); sin viaje "ir" en la tienda no hay nada que re-consultar."""
    encabezado = f"🔄 <b>Re-consulta</b>{_SEP}{escape(tienda)}"
    if confirmadas == 0 and fallidas == 0:
        linea = "No hay publicaciones con viaje recomendado en esta tienda"
    elif fallidas:
        linea = NO_CONFIRMADO
        if confirmadas:
            linea += f" de {fallidas} de {confirmadas + fallidas} publicaciones"
    else:
        linea = (
            "Disponibilidad confirmada"
            + ("" if confirmadas == 1 else f" en {confirmadas} publicaciones")
            + "; el viaje se recalcula en la siguiente vuelta"
        )
    return _con_prefijo([encabezado, linea], desarrollo)


def mensaje_boton_invalido() -> str:
    """Texto de ``answerCallbackQuery`` cuando el botón no se reconoce (dato alterado)."""
    return "No se reconoce este botón"
