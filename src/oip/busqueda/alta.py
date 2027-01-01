"""La solicitud de un cliente escrita en el tablero (CMP-98; DEC-364): revisar lo escrito y decir
qué comercios se van a consultar.

``revisar`` convierte los textos del formulario en el mismo ``client_request`` que lee el cargador
(``leer_captura``, CTR-04), con un mensaje por campo cuando algo no sirve. ``comercios_de_hoy``
dice, con la misma regla que la búsqueda (``planear``), qué pasaría con cada comercio activo y
cuántas consultas gastaría. Puro: sin reloj ni I/O. Nada de aquí consulta comercios (DEC-173).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

from oip.adquisicion.pausas import Pausa
from oip.adquisicion.planificador import busquedas_externas, tiendas_externas, via_api
from oip.busqueda.modelos import EstadoComercio, Item, TipoItem, item_de
from oip.busqueda.servicio import planear, tiendas_del_pedido
from oip.catalogos import Condicion, TipoRegistro
from oip.configuracion import Configuracion
from oip.entradas.capturas import Modalidad, RegistroInvalido, SolicitudCliente, leer_captura

__all__ = [
    "MARGEN",
    "MAX_ALIAS",
    "MAX_ARTICULO",
    "MAX_ARTICULOS",
    "ComercioDeHoy",
    "Escrito",
    "Revision",
    "comercios_de_hoy",
    "revisar",
    "ya_consultado",
]

MAX_ARTICULOS = 3  # RN-011 v2: de 1 a 3 modelos por solicitud (DEC-152)
MAX_ARTICULO = 80
MAX_ALIAS = 40
#: Cuánto antes de vencer deja de contar un dato ya consultado.
MARGEN = dt.timedelta(minutes=5)
_CANTIDAD = re.compile(r"[1-9][0-9]{0,3}")
_CODIGO_POSTAL = re.compile(r"[0-9]{5}")
_LARGOS_DE_GTIN = frozenset({8, 12, 13, 14})
_DIGITOS_DE_TELEFONO = 7


@dataclass(frozen=True, slots=True)
class Escrito:
    """Lo que lleva el formulario, tal como se escribió (sin espacios de sobra)."""

    articulos: tuple[str, ...] = ()
    alias: str = field(default="", repr=False)
    cantidad: str = "1"
    estados: tuple[str, ...] = ()
    modalidad: str = Modalidad.LINK_ONLY.value
    codigo_postal: str = ""

    @property
    def articulo(self) -> tuple[str, ...]:
        """Los tres renglones del formulario, con ``""`` en los vacíos."""
        return (*self.articulos, *("",) * MAX_ARTICULOS)[:MAX_ARTICULOS]


@dataclass(frozen=True, slots=True)
class Revision:
    """``solicitud`` es ``None`` si hay errores. ``errores`` y ``notas`` van por el nombre del
    campo (``articulo-1``, ``cliente``, ``cantidad``, ``estado``, ``modalidad``, ``cp``)."""

    solicitud: SolicitudCliente | None
    items: tuple[Item, ...]
    errores: Mapping[str, str]
    notas: Mapping[str, str]


def _nota(item: Item) -> str:
    if item.tipo is TipoItem.GTIN:
        return "Se buscará como código de barras."
    if item.texto.isdigit() and len(item.texto) in _LARGOS_DE_GTIN:
        return (
            "Parece un código de barras, pero algún número no cuadra. Revísalo; si no, se "
            "buscará como modelo."
        )
    if " " in item.texto or not any(c.isdigit() for c in item.texto):
        return "Se buscará tal cual. Si no es un modelo exacto, eliges entre lo que encuentre."
    return "Se buscará como modelo."


def _articulos(
    escrito: Escrito, errores: dict[str, str], notas: dict[str, str]
) -> tuple[Item, ...]:
    items: dict[str, Item] = {}
    for n, texto in enumerate(escrito.articulo, start=1):
        campo = f"articulo-{n}"
        if not texto:
            continue
        if len(texto) > MAX_ARTICULO:
            errores[campo] = f"Es muy largo: caben {MAX_ARTICULO} letras."
            continue
        try:
            item = item_de(texto)
        except ValueError:
            errores[campo] = "Escribe un modelo, un código de barras o un nombre."
            continue
        if item.clave in items:
            notas[campo] = "Es el mismo de arriba: se buscará una sola vez."
            continue
        items[item.clave] = item
        notas[campo] = _nota(item)
    if not items and not errores:
        errores["articulo-1"] = "Escribe qué busca tu cliente."
    return tuple(items.values())


def _error_de_alias(alias: str) -> str | None:
    if not alias:
        return "Escribe un nombre corto para reconocerlo."
    if len(alias) > MAX_ALIAS:
        return f"Es muy largo: caben {MAX_ALIAS} letras."
    # Clientes solo por alias (R-20): ni correo ni teléfono.
    if "@" in alias or sum(c.isdigit() for c in alias) >= _DIGITOS_DE_TELEFONO:
        return "Usa solo un nombre corto, sin teléfono ni correo."
    return None


def revisar(escrito: Escrito, cfg: Configuracion, zona: dt.tzinfo, dia: dt.date) -> Revision:
    """Lo escrito como ``client_request`` del ``dia``, o el error de cada campo."""
    errores: dict[str, str] = {}
    notas: dict[str, str] = {}
    items = _articulos(escrito, errores, notas)
    alias = _error_de_alias(escrito.alias)
    if alias is not None:
        errores["cliente"] = alias
    if not _CANTIDAD.fullmatch(escrito.cantidad):
        errores["cantidad"] = "Escribe un número entero, de 1 a 9999."
    if not escrito.estados or not set(escrito.estados) <= {c.value for c in Condicion}:
        errores["estado"] = "Elige al menos uno."
    if escrito.modalidad not in {m.value for m in Modalidad}:
        errores["modalidad"] = "Elige una."
    if escrito.codigo_postal and not _CODIGO_POSTAL.fullmatch(escrito.codigo_postal):
        errores["cp"] = "Son 5 números; también lo puedes dejar vacío."
    if errores:
        return Revision(None, items, errores, notas)
    datos = {
        "clientAlias": escrito.alias,
        "items": [i.texto for i in items],
        "quantity": int(escrito.cantidad),
        "acceptedConditions": [c.value for c in Condicion if c.value in escrito.estados],
        "modality": escrito.modalidad,
        "postalCode": escrito.codigo_postal or None,
        "date": dia.isoformat(),
    }
    try:
        solicitud = leer_captura(
            TipoRegistro.CLIENT_REQUEST.value, datos, zona=zona, dia_de_carga=dia
        )
    except RegistroInvalido:  # pragma: no cover - lo de arriba ya revisó cada campo
        return Revision(None, items, {"articulo-1": "Revisa lo que escribiste."}, notas)
    return Revision(solicitud, items, {}, notas)  # type: ignore[arg-type]


@dataclass(frozen=True, slots=True)
class ComercioDeHoy:
    """Un comercio que OIP consulta y qué pasaría hoy con la búsqueda. ``usa`` y ``quedan`` son
    consultas de su servicio externo (``None`` si no tiene)."""

    comercio: str
    estado: EstadoComercio
    usa: int | None = None
    quedan: int | None = None
    extra: bool = False  # sus consultas saldrían del mes, no de las de hoy (DEC-389)

    @property
    def se_consulta(self) -> bool:
        return self.estado in (EstadoComercio.PENDIENTE, EstadoComercio.CONSULTADO)

    @property
    def le_falta_cupo(self) -> bool:
        """Hoy no le alcanza, pero tiene un servicio externo al que pedirle extra (DEC-389)."""
        if self.usa is None or self.estado is EstadoComercio.EN_PAUSA:
            return False
        return self.estado is EstadoComercio.TOPE_DIARIO or not self.quedan


def ya_consultado(
    comercio: str, vistas: Mapping[str | None, dt.datetime], ahora: dt.datetime, cfg: Configuracion
) -> bool:
    """``True`` si lo que se acaba de ver de un artículo alcanza para no volver a consultar el
    comercio: en línea y en cada tienda que se le pide (``vistas``: tienda → cuándo). Deja
    ``MARGEN`` para que siga sirviendo cuando ``oip-ingesta`` lo planee."""
    if cfg.client_search is None:
        return False
    desde = ahora - dt.timedelta(minutes=cfg.client_search.max_age_minutes) + MARGEN
    return all(
        lugar in vistas and vistas[lugar] > desde
        for lugar in (None, *tiendas_del_pedido(comercio, cfg))
    )


def comercios_de_hoy(
    items: Sequence[Item],
    usadas: Mapping[str, int],
    en_pausa: Collection[str],
    ahora: dt.datetime,
    cfg: Configuracion,
    *,
    agotados: Collection[str] = (),
    extra: bool = False,
) -> tuple[ComercioDeHoy, ...]:
    """Cada comercio con adquisición, en orden de código. ``usadas`` son las consultas de hoy a
    los servicios externos y ``en_pausa``, los comercios en pausa; a los
    ``agotados`` el Worker ya no les puede preguntar hoy (DEC-369). Con ``extra``, los que
    no tienen cupo se consultan con lo que queda del mes (DEC-389). Es un aviso antes de pedir: no
    ve los datos de hace menos de 1 h (que no gastan) y quien decide es la búsqueda."""
    pausas = {
        c: (Pausa(comercio=c, inicio=ahora, hasta=None, escalon=1, bloqueadas=0, total=0),)
        for c in en_pausa
    }
    pedido = SolicitudCliente.model_construct(items=tuple(i.texto for i in items))
    plan = planear(pedido, pausas, {}, usadas, (), ahora, cfg, agotados=agotados, extra=extra)
    externos = {} if cfg.acquisition is None else (cfg.acquisition.tracking.sources or {})
    salida = []
    for comercio, estado in plan.comercios.items():
        if estado is EstadoComercio.SIN_ADQUISICION:
            continue
        usa = quedan = None
        if comercio in externos and via_api(comercio, cfg):
            tiendas = tiendas_externas(comercio, cfg)
            usa = sum(busquedas_externas(i.texto, tiendas) for i in items)
            quedan = max(0, externos[comercio].daily_cap - usadas.get(comercio, 0))
            if comercio in agotados:
                quedan = 0
        salida.append(ComercioDeHoy(comercio, estado, usa, quedan, comercio in plan.extras))
    return tuple(salida)
