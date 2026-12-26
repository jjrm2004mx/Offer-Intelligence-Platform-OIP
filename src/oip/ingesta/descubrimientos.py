"""``POST /v1/descubrimientos``: lectura del documento y filtro previo (CMP-84; CTR-35; T77).

Sin HTTP ni base: recibe el objeto JSON ya leído (``recepcion.leer_json``, con los números con
punto como ``Decimal``) y la configuración, y devuelve la página y los productos listos para
guardar, o levanta ``CuerpoInvalido`` con el nombre del campo (nunca su valor; RNF-8).

El cuerpo es el documento de CTR-35 §1 (``oip-descubrimiento/1``) más lo que agrega el Worker
(CTR-24, design.md §13.3): ``idempotencyKey`` en la raíz (``<comercio>|<pagina.url>|<vistoEn al
minuto>``), ``pagina.categoriaOip`` (texto o ``null``) y ``productos[].urlCanonica``. Reglas:

- **Campos de más → 422** en cualquier nivel (CTR-35 §1: un cambio de fuente no mete datos que
  nadie revisó). Montos como **texto** decimal con 2 decimales como máximo; un número JSON en un
  monto es un cuerpo inválido (DEC-248).
- El comercio debe tener ``acquisition.discovery.<c>.source``; con ``serpapi`` (DEC-365), además
  la ``fuente`` es ``api``. Las URLs, ``https`` de sus ``domains``. ``OK`` lleva de 1 a 48
  productos; ``VACIA`` y ``ALTO``, ninguno; ``ALTO`` lleva su motivo (CTR-35 §3) y los otros,
  ``null``. ``vistoEn`` con desfase y no más de ``TOLERANCIA_FUTURO`` en el futuro. ``itemId``
  sin repetir.
- ``itemId``: 9 dígitos en Home Depot; de 5 a 15 en los demás (T81).
- Un producto cuya ``url`` o ``urlCanonica`` no termina en su ``itemId`` (``A-<itemId>`` en
  Target) se **rechaza solo**
  (``rejected``), sin tirar la página.
- **Filtro previo (A7, RN-003 v2):** pasa si su ``categoriaOip`` es una de
  ``discovery.<c>.categories`` y el descuento anunciado (precio anterior contra actual, sin
  redondear) llega a ``prefilter_min_discount_pct``. La lista de marcas reconocidas por
  categoría (S-04) aún no está en la configuración: sin ella no se filtra por marca. El filtro
  no califica la oferta: solo decide qué se sigue con SerpApi.
- Una página sin ``categoriaOip`` ("Toda la liquidación") no le quita su ``category`` a un
  producto que ya la tenía por otra página: la conserva y se filtra con ella (DEC-379).
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from oip.adquisicion.filtro import cumple_filtro_previo
from oip.adquisicion.servicio import url_del_comercio
from oip.adquisicion.tipos import (
    EstadoPagina,
    FuenteDescubrimiento,
    MotivoAlto,
    a_utc,
    descuento_anunciado,
)
from oip.catalogos import Categoria
from oip.configuracion import Configuracion
from oip.ingesta.recepcion import CuerpoInvalido

__all__ = [
    "ESQUEMA",
    "MAX_PRODUCTOS",
    "MOTIVO_URL",
    "Documento",
    "Producto",
    "leer_documento",
    "pasa_filtro",
]

#: ``schema`` de CTR-35 que se acepta.
ESQUEMA = "oip-descubrimiento/1"
#: Productos por página (CTR-35 §1).
MAX_PRODUCTOS = 48
#: Cuánto puede ir ``vistoEn`` por delante del reloj del Core (relojes de dos equipos).
TOLERANCIA_FUTURO = dt.timedelta(minutes=10)
#: Motivo de rechazo de un producto cuya URL no es la de su ``itemId``.
MOTIVO_URL = "URL DISTINTA DEL ITEM"

_LARGO_CLAVE = 512
_LARGO_URL = 2048
_LARGO_NOMBRE = 300
_LARGO_MODELO = 100
_MAX_NAO = 1_000_000
_CLAVE_CATEGORIA = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*")
_TIENDA = re.compile(r"[A-Za-z0-9]+(?:[_-][A-Za-z0-9]+)*")
#: El ``itemId`` de cada comercio; los que no están, con ``_ITEM``.
_ITEM_DE = {"homedepot": re.compile(r"[0-9]{9}")}
_ITEM = re.compile(r"[0-9]{5,15}")
_LARGO_ITEM = 15
#: Lo que va pegado antes del ``itemId`` en el enlace del producto.
_PREFIJO_DE = {"target": "A-"}
_MONTO = re.compile(r"(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,2})?")

_RAIZ = frozenset({"schema", "fuente", "comercio", "pagina", "productos", "idempotencyKey"})
_PAGINA = frozenset(
    {"categoria", "url", "nao", "tienda", "vistoEn", "estado", "motivo", "categoriaOip"}
)
_PRODUCTO = frozenset(
    {"itemId", "modelo", "nombre", "precioAnterior", "precioActual", "url", "urlCanonica"}
)


@dataclass(frozen=True, slots=True)
class Producto:
    """Un producto leído del documento. ``motivo_rechazo`` no nulo = no se guarda."""

    item_id: str
    modelo: str | None
    nombre: str
    precio_anterior: Decimal | None
    precio_actual: Decimal
    url: str
    motivo_rechazo: str | None = None


@dataclass(frozen=True, slots=True)
class Documento:
    """Una página de CTR-35 ya validada."""

    clave: str
    fuente: FuenteDescubrimiento
    comercio: str
    categoria: str
    categoria_oip: Categoria | None
    url: str
    nao: int
    tienda: str
    visto_en: dt.datetime
    estado: EstadoPagina
    motivo: MotivoAlto | None
    productos: tuple[Producto, ...]


def _solo(datos: dict[str, Any], permitidos: frozenset[str], ruta: str) -> None:
    for clave in datos:
        if clave not in permitidos:
            raise CuerpoInvalido(f"{ruta}campo desconocido")


def _objeto(valor: Any, campo: str) -> dict[str, Any]:
    if not isinstance(valor, dict):
        raise CuerpoInvalido(campo)
    return valor


def _texto(valor: Any, campo: str, *, largo: int, patron: re.Pattern[str] | None = None) -> str:
    if (
        not isinstance(valor, str)
        or not valor.strip()
        or len(valor) > largo
        or (patron is not None and not patron.fullmatch(valor))
    ):
        raise CuerpoInvalido(campo)
    return valor


def _monto(valor: Any, campo: str) -> Decimal:
    if not isinstance(valor, str) or not _MONTO.fullmatch(valor):
        raise CuerpoInvalido(campo)  # número JSON, "$449", "1,299.00" o 3 decimales
    return Decimal(valor)


def _url(valor: Any, campo: str, dominios: tuple[str, ...]) -> str:
    if not isinstance(valor, str) or len(valor) > _LARGO_URL:
        raise CuerpoInvalido(campo)
    if not url_del_comercio(valor, dominios):
        raise CuerpoInvalido(campo)
    return valor


def _instante(valor: Any, campo: str) -> dt.datetime:
    if not isinstance(valor, str) or "T" not in valor:
        raise CuerpoInvalido(campo)
    try:
        instante = dt.datetime.fromisoformat(valor)
    except ValueError:
        raise CuerpoInvalido(campo) from None
    if instante.utcoffset() is None:
        raise CuerpoInvalido(campo)
    return instante


def _termina_en(url: str, final: str) -> bool:
    return urlsplit(url).path.rstrip("/").endswith(f"/{final}")


def _producto(datos: Any, numero: int, comercio: str, dominios: tuple[str, ...]) -> Producto:
    ruta = f"productos.{numero}."
    datos = _objeto(datos, f"productos.{numero}")
    _solo(datos, _PRODUCTO, ruta)
    for obligatorio in ("itemId", "nombre", "precioActual", "url", "urlCanonica"):
        if obligatorio not in datos:
            raise CuerpoInvalido(ruta + obligatorio)
    patron = _ITEM_DE.get(comercio, _ITEM)
    item = _texto(datos["itemId"], ruta + "itemId", largo=_LARGO_ITEM, patron=patron)
    final = _PREFIJO_DE.get(comercio, "") + item
    nombre = _texto(datos["nombre"], ruta + "nombre", largo=_LARGO_NOMBRE)
    if "\n" in nombre or "\r" in nombre:
        raise CuerpoInvalido(ruta + "nombre")
    modelo = datos.get("modelo")
    if modelo is not None:
        modelo = _texto(modelo, ruta + "modelo", largo=_LARGO_MODELO)
    actual = _monto(datos["precioActual"], ruta + "precioActual")
    if actual <= 0:
        raise CuerpoInvalido(ruta + "precioActual")
    anterior = datos.get("precioAnterior")
    if anterior is not None:
        anterior = _monto(anterior, ruta + "precioAnterior")
        if anterior <= 0:
            raise CuerpoInvalido(ruta + "precioAnterior")
    url = _url(datos["url"], ruta + "url", dominios)
    canonica = _url(datos["urlCanonica"], ruta + "urlCanonica", dominios)
    partes = urlsplit(canonica)
    motivo = None
    if (
        partes.query
        or partes.fragment
        or not _termina_en(canonica, final)
        or not _termina_en(url, final)
    ):
        motivo = MOTIVO_URL
    return Producto(item, modelo, nombre.strip(), anterior, actual, canonica, motivo)


def leer_documento(datos: dict[str, Any], cfg: Configuracion, ahora: dt.datetime) -> Documento:
    """El documento validado o ``CuerpoInvalido`` (ver el docstring del módulo)."""
    ahora = a_utc(ahora, "ahora")
    _solo(datos, _RAIZ, "")
    for obligatorio in _RAIZ:
        if obligatorio not in datos:
            raise CuerpoInvalido(obligatorio)
    if datos["schema"] != ESQUEMA:
        raise CuerpoInvalido("schema")
    try:
        fuente = FuenteDescubrimiento(datos["fuente"])
    except ValueError:
        raise CuerpoInvalido("fuente") from None
    comercio = datos["comercio"]
    acquisition = cfg.acquisition
    descubrimiento = (
        None
        if acquisition is None or not isinstance(comercio, str)
        else acquisition.discovery.get(comercio)
    )
    if descubrimiento is None or descubrimiento.source is None:
        raise CuerpoInvalido("comercio")
    if descubrimiento.source == "serpapi" and fuente is not FuenteDescubrimiento.API:
        raise CuerpoInvalido("fuente")
    dominios = cfg.retailers[comercio].domains

    pagina = _objeto(datos["pagina"], "pagina")
    _solo(pagina, _PAGINA, "pagina.")
    for obligatorio in _PAGINA:
        if obligatorio not in pagina:
            raise CuerpoInvalido(f"pagina.{obligatorio}")
    categoria = _texto(pagina["categoria"], "pagina.categoria", largo=64, patron=_CLAVE_CATEGORIA)
    url = _url(pagina["url"], "pagina.url", dominios)
    nao = pagina["nao"]
    if type(nao) is not int or not 0 <= nao <= _MAX_NAO:
        raise CuerpoInvalido("pagina.nao")
    tienda = _texto(pagina["tienda"], "pagina.tienda", largo=32, patron=_TIENDA)
    visto_en = _instante(pagina["vistoEn"], "pagina.vistoEn")
    if visto_en - ahora > TOLERANCIA_FUTURO:
        raise CuerpoInvalido("pagina.vistoEn")
    try:
        estado = EstadoPagina(pagina["estado"])
    except ValueError:
        raise CuerpoInvalido("pagina.estado") from None
    motivo: MotivoAlto | None = None
    if estado is EstadoPagina.ALTO:
        try:
            motivo = MotivoAlto(pagina["motivo"])
        except ValueError:
            raise CuerpoInvalido("pagina.motivo") from None
    elif pagina["motivo"] is not None:
        raise CuerpoInvalido("pagina.motivo")
    categoria_oip: Categoria | None = None
    if pagina["categoriaOip"] is not None:
        try:
            categoria_oip = Categoria(pagina["categoriaOip"])
        except ValueError:
            raise CuerpoInvalido("pagina.categoriaOip") from None

    clave = datos["idempotencyKey"]
    if (
        not isinstance(clave, str)
        or len(clave) > _LARGO_CLAVE
        or not clave.startswith(f"{comercio}|{url}|")
        or clave == f"{comercio}|{url}|"
    ):
        raise CuerpoInvalido("idempotencyKey")

    lista = datos["productos"]
    if not isinstance(lista, list):
        raise CuerpoInvalido("productos")
    if estado is EstadoPagina.OK:
        if not 1 <= len(lista) <= MAX_PRODUCTOS:
            raise CuerpoInvalido("productos")
    elif lista:
        raise CuerpoInvalido("productos")
    productos = tuple(_producto(p, n, comercio, dominios) for n, p in enumerate(lista))
    if len({p.item_id for p in productos}) != len(productos):
        raise CuerpoInvalido("productos.itemId")
    return Documento(
        clave=clave,
        fuente=fuente,
        comercio=comercio,
        categoria=categoria,
        categoria_oip=categoria_oip,
        url=url,
        nao=nao,
        tienda=tienda,
        visto_en=visto_en,
        estado=estado,
        motivo=motivo,
        productos=productos,
    )


def pasa_filtro(
    comercio: str, categoria: Categoria | None, producto: Producto, cfg: Configuracion
) -> bool:
    """El filtro previo (A7): ``category`` acordada y descuento anunciado ≥ el mínimo."""
    anunciado = descuento_anunciado(producto.precio_anterior, producto.precio_actual)
    return cumple_filtro_previo(cfg, comercio, categoria, anunciado)
