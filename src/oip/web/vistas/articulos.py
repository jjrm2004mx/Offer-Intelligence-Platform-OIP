"""Pantalla Artículos (CMP-38 y CMP-39; design.md §10; mapa de pantallas §4): la lista de
artículos y la ficha de cada uno, con su gráfica de precio por comercio."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import Categoria
from oip.lectura import textos
from oip.lectura.columnas import iso_utc
from oip.lectura.filtros import CLAVES_ARTICULOS, ORDEN_ARTICULOS, FiltroArticulos, FiltroInvalido
from oip.lectura.formato import Codigo
from oip.lectura.modelos import (
    DetalleArticulo,
    IdentificadorLeido,
    PublicacionLeida,
    ReferenciasLeidas,
)
from oip.web.api import _P_ARTICULOS, _existe, _uuid
from oip.web.busqueda import atajos, busquedas, marca_y_modelo, upc
from oip.web.grafica import franjas_de_disponibilidad, grafica_de_precios
from oip.web.vistas._comun import (
    _consultas,
    _de_enum,
    _elegidos,
    _es_fragmento,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _titulos_de,
    _url,
    enlace_seguro,
)

router = APIRouter()

_RUTA = "/articulos"
_RUTA_API = "/api/v1/articulos"
_P_PANTALLA = _P_ARTICULOS - {"formato"}
_P_FICHA = frozenset({"rango", "comercio", "al"})
_VACIO = "Sin artículos con estos filtros"
_ORDENES = (
    ("-visto", "Visto más reciente"),
    ("nombre", "Nombre"),
    ("-descuento", "Mejor descuento real"),
)
# Columnas de la pantalla (DEC-360), en grupos: el artículo lleva su título, su código de barras y
# el atajo para buscarlo; lo más barato, su comercio. El CSV sigue con las de CTR-10.
_COLUMNAS = (
    ("nombre", "Artículo", False),
    ("precio_mas_bajo", "Más barato", True),
    ("comercios", "Comercios", True),
    ("disponibilidad", "Disponibilidad", False),
    ("ultima_evaluacion", "Última evaluación", False),
    ("visto", "Visto", False),
)
_MULTIPLES = (("categoria", "categorias"), ("comercio", "comercios"))
# De dónde salió cada artículo (DEC-382). Sin elegir, las ofertas.
_ORIGENES = (
    ("ofertas", "Ofertas"),
    ("clientes", "De tus clientes"),
    ("todos", "Todos"),
)
_CASILLAS = (
    ("con_oportunidad", "Con oportunidad abierta"),
    ("en_revision", "En revisión manual"),
)
# Las evaluaciones más recientes de la ficha van a la vista; las demás, en un plegable.
_EVALUACIONES_A_LA_VISTA = 6
# Cómo se lee en la ficha un código de la captura que no tiene etiqueta en el catálogo.
_LEGIBLES = {
    "vendedor": textos.VENDEDOR,
    "condicion": textos.CONDICION,
    "alcance": textos.ALCANCE,
    "demanda": textos.DEMANDA_LOCAL,
}
_RANGOS = (7, 30, 60, 90)
_RANGO_POR_OMISION = 60


# --- Lista -----------------------------------------------------------------------------------


def _leer_origen(crudo: str | None) -> str:
    origen = crudo or _ORIGENES[0][0]
    if origen not in {codigo for codigo, _ in _ORIGENES}:
        raise FiltroInvalido("origen", "debe ser ofertas, clientes o todos")
    return origen


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def articulos(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    origen = _leer_origen(p.uno("origen"))
    filtro = FiltroArticulos(
        texto=p.uno("q"),
        categorias=p.varios("categoria"),
        comercios=p.varios("comercio"),
        con_oportunidad=p.booleano("con_oportunidad"),
        en_revision=p.booleano("en_revision"),
        origen=None if origen == "todos" else origen,
    )
    orden = p.orden(ORDEN_ARTICULOS, CLAVES_ARTICULOS)
    pedido = p.pagina(solicitud)
    al_pedido = p.al(solicitud)
    pares: dict[str, list[str]] = {}
    if filtro.texto is not None:
        pares["q"] = [p.uno("q") or ""]
    for parametro, campo in _MULTIPLES:
        valores = getattr(filtro, campo)
        if valores:
            pares[parametro] = sorted(valores)
    for nombre in ("con_oportunidad", "en_revision", "limite"):
        crudo = p.uno(nombre)
        if crudo is not None:
            pares[nombre] = [crudo]
    pares["orden"] = [orden.texto]

    consultas = _consultas(solicitud)
    pagina = consultas.articulos(filtro, orden, pedido, al_pedido)
    al = iso_utc(pagina.al)
    comercios = [(c.codigo, c.texto) for c in consultas.comercios()]
    grupos = [
        _grupo_de_chips("categoria", "Categoría", _de_enum(Categoria), filtro.categorias),
        _grupo_de_chips("comercio", "Comercio", comercios, filtro.comercios),
    ]
    con_origen = {**pares, "origen": [origen]}
    # El CSV sale de la API, donde "todos" es no decir el origen.
    de_api = pares if origen == "todos" else con_origen
    dominio_amazon = solicitud.app.state.dominio_amazon
    contexto: dict[str, Any] = {
        "fragmento": _es_fragmento(solicitud),
        "pestanas": [
            {
                "texto": texto,
                "href": _url(_RUTA, {**pares, "origen": [codigo]}, al=al),
                "activa": codigo == origen,
                "cuenta": None,
            }
            for codigo, texto in _ORIGENES
        ],
        "titulos_de_tabla": _titulos_de(_COLUMNAS, orden),
        "filas": [
            {
                "f": fila,
                "codigo": upc(_gtin_de(fila.identificadores)),
                "atajos": atajos(_gtin_de(fila.identificadores), fila.nombre, dominio_amazon),
            }
            for fila in pagina.filas
        ],
        "vacio_texto": _VACIO,
        "siguiente_href": _url(_RUTA, con_origen, al=al, despues_de=pagina.siguiente)
        if pagina.siguiente
        else None,
        "elegidos": _elegidos(
            _RUTA,
            pares,
            grupos,
            (("q", "“{}”"), *_CASILLAS),
            al=al,
            origen=origen,
        ),
        "limpiar": _url(_RUTA, {"origen": [origen]}),
        "exportar": _url(_RUTA_API, de_api, al=al, formato="csv"),
    }
    if contexto["fragmento"]:
        respuesta = _responder(solicitud, "_articulos_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "articulos.html",
            activa="articulos",
            al=al,
            q=p.uno("q") or "",
            origen=origen,
            grupos=grupos,
            casillas=[
                {"parametro": nombre, "texto": texto, "marcada": p.uno(nombre) == "true"}
                for nombre, texto in _CASILLAS
            ],
            ordenes=[
                {"valor": valor, "texto": texto, "elegida": valor == orden.texto}
                for valor, texto in _ORDENES
            ],
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta


# --- Ficha -----------------------------------------------------------------------------------


def _rango(p: _Formulario) -> int:
    crudo = p.uno("rango")
    if crudo is None:
        return _RANGO_POR_OMISION
    if crudo not in {str(r) for r in _RANGOS}:
        raise FiltroInvalido("rango", "debe ser 7, 30, 60 o 90")
    return int(crudo)


def _referencias(publicaciones: tuple[PublicacionLeida, ...]) -> ReferenciasLeidas | None:
    """Las de la publicación cuya última evaluación es la más reciente; ``None`` si ninguna
    tiene evaluación (o la más reciente no guardó referencias)."""
    evaluadas = [p for p in publicaciones if p.ultima_evaluacion is not None]
    if not evaluadas:
        return None
    reciente = max(evaluadas, key=lambda p: p.ultima_evaluacion.evaluada.utc)  # type: ignore[union-attr]
    return reciente.referencias


def _legible(clase: str, codigo: Codigo | None) -> str:
    """El texto en español de un código de la captura; sin traducción, el código."""
    if codigo is None:
        return textos.AUSENTE
    return _LEGIBLES[clase].get(codigo.codigo, codigo.texto)


def nombre_de_ciudad(clave: str) -> str:
    """``san_diego`` como ``San Diego``, igual que en Configuración."""
    return clave.replace("_", " ").title()


def _iso(instante: datetime) -> str:
    """Como ``iso_utc``, pero de un ``datetime``."""
    return instante.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _etiqueta(comercio: Any, sucursal: str | None) -> str:
    return f"{comercio.texto} · {sucursal}" if sucursal else comercio.texto


def _gtin_de(identificadores: tuple[IdentificadorLeido, ...]) -> str | None:
    return next((i.valor for i in identificadores if i.clase.codigo == "gtin"), None)


def _identificadores(modelo: DetalleArticulo, dominio_amazon: str | None) -> list[dict[str, Any]]:
    """Los identificadores de la ficha, legibles y con sus búsquedas (DEC-357): el código de
    barras sin ceros de relleno y ``marca|modelo`` como ``Marca · MODELO``."""
    renglones = []
    for i in modelo.identificadores:
        if i.clase.codigo == "gtin":
            valor = upc(i.valor) or i.valor
            enlaces = busquedas(i.valor, None, dominio_amazon)
        elif i.clase.codigo == "brand_model":
            valor = marca_y_modelo(i.valor, modelo.nombre)
            enlaces = busquedas(None, valor.replace(" · ", " "), dominio_amazon)
        else:
            valor, enlaces = i.valor, ()
        renglones.append(
            {"clase": i.clase.texto, "valor": valor, "crudo": i.valor, "busquedas": enlaces}
        )
    return renglones


def _comercios_de(modelo: DetalleArticulo) -> list[tuple[str, str]]:
    vistos: dict[str, str] = {}
    for publicacion in modelo.publicaciones:
        vistos.setdefault(publicacion.comercio.codigo, publicacion.comercio.texto)
    return sorted(vistos.items(), key=lambda par: par[1])


@router.get(_RUTA + "/{id_texto}", include_in_schema=False)
@_pantalla
def articulo(solicitud: Request, id_texto: str) -> Response:
    p = _Formulario(solicitud, _P_FICHA)
    rango = _rango(p)
    comercio = p.uno("comercio")
    al = p.al(solicitud)
    id_: UUID = _uuid(id_texto)
    consultas = _consultas(solicitud)
    modelo: DetalleArticulo = _existe(consultas.articulo(id_, al))
    desde, hasta = al - timedelta(days=rango), al
    precios = _existe(consultas.precios(id_, desde, hasta, comercio, al))
    disponibilidad = _existe(consultas.disponibilidad(id_, desde, hasta, comercio, al))
    amazon = _existe(consultas.amazon(id_, desde, hasta, al))
    capturas = _existe(consultas.capturas(id_, al))

    # Las fechas cortas del eje x salen en la zona de PAR-01 (si está configurada).
    zona = solicitud.app.state.zona
    local = ZoneInfo(zona) if zona is not None else UTC
    grafica = grafica_de_precios(
        precios,
        _referencias(modelo.publicaciones),
        desde.astimezone(local),
        hasta.astimezone(local),
    )

    al_texto = _iso(al)
    ruta = f"{_RUTA}/{modelo.id}"
    base = {"comercio": [comercio]} if comercio is not None else {}
    rangos = [
        {
            "dias": r,
            "href": _url(ruta, {**base, "rango": [str(r)]}, al=al_texto),
            "activo": r == rango,
        }
        for r in _RANGOS
    ]
    evaluaciones = sorted(modelo.evaluaciones, key=lambda e: e.evaluada.utc, reverse=True)
    publicaciones = [
        {
            "p": pub,
            "etiqueta": _etiqueta(pub.comercio, pub.sucursal),
            "enlace": enlace_seguro(pub.enlace),
        }
        for pub in modelo.publicaciones
    ]
    return _responder(
        solicitud,
        "articulo.html",
        activa="articulos",
        a=modelo,
        identificadores=_identificadores(modelo, solicitud.app.state.dominio_amazon),
        rango=rango,
        rangos=rangos,
        al=al_texto,
        comercio=comercio,
        comercios=_comercios_de(modelo),
        grafica=grafica,
        referencias=_referencias(modelo.publicaciones),
        publicaciones=publicaciones,
        # La de menor precio entre las que se ven: elegirla no es calcular un monto.
        mas_barata=min(publicaciones, key=lambda x: x["p"].precio.valor, default=None),
        franjas=franjas_de_disponibilidad(
            disponibilidad, desde.astimezone(local), hasta.astimezone(local)
        ),
        amazon=sorted(amazon, key=lambda punto: punto.observada.utc, reverse=True),
        capturas=capturas,
        evaluaciones=evaluaciones[:_EVALUACIONES_A_LA_VISTA],
        evaluaciones_anteriores=evaluaciones[_EVALUACIONES_A_LA_VISTA:],
        legible=_legible,
        nombre_de_ciudad=nombre_de_ciudad,
    )
