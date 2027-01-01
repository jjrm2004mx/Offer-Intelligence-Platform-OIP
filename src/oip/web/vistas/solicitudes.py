"""Pantallas Solicitudes, detalle de una búsqueda (T74, DEC-360; d-busqueda-articulo design.md
§2 CMP-79) y Nueva búsqueda (T80, DEC-364; CMP-100).

La lista da cada búsqueda de un cliente (artículo, número, alias, estado, recomendada, total y
fecha) con pestañas por estado y filtro de fechas; el detalle, la recomendada en grande y luego
todas las disponibles, la opción de juntar piezas si hay, las otras opciones con su motivo, cada
comercio sin opciones con su texto, el ahorro, el impuesto y los costos aparte de "Jesús compra y
entrega". Mientras la búsqueda sigue abierta, el detalle se vuelve a pedir solo. Nada se calcula
aquí: las cifras vienen guardadas por el servicio de búsqueda (T73) y ya formateadas (guía §11).
El alias del cliente solo se ve en estas pantallas (design.md §9).

Nueva búsqueda guarda la solicitud de un cliente y abre su detalle. Mientras se escribe, dice cómo
se va a buscar cada artículo y cuántas consultas gasta; si hoy no se puede consultar ningún
comercio, no guarda nada y conserva lo escrito. Pedir una búsqueda exige una sesión de usuario: un
token ``Bearer`` solo lee.

Si se escribió un nombre, el detalle enseña lo que encontró el comercio y Jesús dice cuál es
(DEC-366): se guarda otra búsqueda con el modelo exacto y los mismos datos, que no gasta consultas
si lo encontrado es de hace menos de 1 h.

Si se acabaron las consultas de hoy, Jesús puede buscar de todos modos con consultas **extra**
(DEC-389): una casilla en Nueva búsqueda y un botón en el detalle de la que se quedó sin consultar
algún comercio. Salen de las que quedan en el mes, que nunca se rebasan.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from oip.busqueda.alta import (
    MAX_ALIAS,
    MAX_ARTICULO,
    ComercioDeHoy,
    Escrito,
    Revision,
    comercios_de_hoy,
    revisar,
    ya_consultado,
)
from oip.busqueda.modelos import EstadoComercio
from oip.catalogos import Condicion
from oip.configurable.servicio import SinConfiguracion
from oip.configuracion import Configuracion
from oip.entradas.capturas import Modalidad
from oip.lectura import textos
from oip.lectura.filtros import ESTADOS_BUSQUEDA, FiltroSolicitudes
from oip.lectura.modelos import DetalleSolicitud, FilaSolicitud, Hoy
from oip.persistencia.busqueda.alta import SolicitudNueva
from oip.persistencia.repositorios import VersionConfiguracion
from oip.web.api import (
    _P_SOLICITUD,
    _P_SOLICITUDES,
    ErrorApi,
    _entero,
    _existe,
    filtro_solicitudes,
)
from oip.web.vistas._comun import (
    _consultas,
    _elegidos,
    _es_fragmento,
    _fecha_de_formulario,
    _Formulario,
    _pantalla,
    _responder,
    _titulos_de,
    _url,
    con_formulario,
    enlace_seguro,
    pagina_de_error,
)

router = APIRouter()

_RUTA = "/solicitudes"
_RUTA_NUEVA = "/solicitudes/nueva"
_RUTA_API = "/api/v1/solicitudes"
_P_PANTALLA = _P_SOLICITUDES - {"formato"}
_VACIO_CON_FILTROS = "Sin búsquedas con estos filtros"
_ESTADOS = tuple(
    (e, texto)
    for e, texto in (("LISTA", "Listas"), ("PARCIAL", "Parciales"), ("BUSCANDO", "Buscando"))
    if e in ESTADOS_BUSQUEDA
)
# Una búsqueda en estos estados todavía puede cambiar: su detalle se actualiza solo.
_ABIERTAS = frozenset({"BUSCANDO", "PARCIAL"})
_COLUMNAS = (
    ("articulos", "Artículo", False),
    ("alias", "Cliente", False),
    ("estado", "Estado", False),
    ("recomendada", "Recomendada", False),
    ("total", "Total", True),
    ("fecha", "Pedida", False),
)
_MAX_CLIENTES = 50
_SIN_PARTE_D = "Falta cargar una configuración con las búsquedas de clientes (esquema 4)."
_DE_LA_API = "Pedir una búsqueda exige entrar con tu usuario; un token solo puede leer."
_YA_NO_ESTA = "Ese artículo ya no está en la búsqueda. Vuelve a abrirla y elige otra vez."


def _iso(instante: datetime) -> str:
    """El ``al`` de la página en ISO UTC: el CSV exporta lo mismo que se ve."""
    return instante.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _pestanas(
    todas: tuple[FilaSolicitud, ...],
    elegidos: frozenset[str],
    pares: dict[str, list[str]],
    extra: dict[str, str],
) -> list[dict[str, Any]]:
    """Todas y cada estado, con su cuenta en las fechas elegidas."""
    cuentas = Counter(f.estado.codigo for f in todas)
    base = {k: v for k, v in pares.items() if k != "estado"}
    return [
        {
            "texto": "Todas",
            "href": _url(_RUTA, base, **extra),
            "activa": not elegidos,
            "cuenta": len(todas),
        },
        *(
            {
                "texto": texto,
                "href": _url(_RUTA, {**base, "estado": [codigo]}, **extra),
                "activa": elegidos == {codigo},
                "cuenta": cuentas[codigo],
            }
            for codigo, texto in _ESTADOS
            if cuentas[codigo] or codigo in elegidos
        ),
    ]


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def solicitudes(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    zona = solicitud.app.state.zona
    filtro = filtro_solicitudes(
        p, p.instante("desde", zona, fin=False), p.instante("hasta", zona, fin=True)
    )
    al = p.al(solicitud)
    pares: dict[str, list[str]] = {}
    for nombre in ("desde", "hasta"):
        crudo = p.uno(nombre)
        if crudo is not None:
            pares[nombre] = [crudo]
    if filtro.estados:
        pares["estado"] = sorted(filtro.estados)
    al_pedido = p.uno("al")
    extra = {"al": al_pedido} if al_pedido is not None else {}

    # Una sola lectura: las del rango de fechas; el estado se cuenta y se filtra aquí.
    todas = _consultas(solicitud).solicitudes(dataclasses.replace(filtro, estados=frozenset()), al)
    filas = [f for f in todas if not filtro.estados or f.estado.codigo in filtro.estados]
    contexto: dict[str, Any] = {
        "fragmento": _es_fragmento(solicitud),
        "filas": filas,
        "titulos_de_tabla": _titulos_de(_COLUMNAS, None),
        "pestanas": _pestanas(todas, filtro.estados, pares, extra),
        "elegidos": _elegidos(
            _RUTA, pares, [], (("desde", "Desde {}"), ("hasta", "Hasta {}")), **extra
        ),
        "limpiar": _url(_RUTA, {}, **extra) if extra else _RUTA,
        "sin_solicitudes": _VACIO_CON_FILTROS if pares else textos.SIN_SOLICITUDES,
        "hay_filtros": bool(pares),
        "exportar": _url(_RUTA_API, pares, al=_iso(al), formato="csv"),
        "nueva": _RUTA_NUEVA,
    }
    if contexto["fragmento"]:
        respuesta = _responder(solicitud, "_solicitudes_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "solicitudes.html",
            activa="solicitudes",
            al=al_pedido or "",
            estados=sorted(filtro.estados),
            desde=_fecha_de_formulario(pares, "desde"),
            hasta=_fecha_de_formulario(pares, "hasta"),
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta


# --- Nueva búsqueda --------------------------------------------------------------------------


def _activa(solicitud: Request) -> VersionConfiguracion | None:
    """La configuración con la que se pide la búsqueda; ``None`` si no tiene la parte D."""
    configurador = solicitud.app.state.configurador
    if configurador is None:
        return None
    try:
        version: VersionConfiguracion = configurador.activa(solicitud.app.state.reloj())
    except SinConfiguracion:
        return None
    cfg = version.configuracion.contenido
    return None if cfg.client_search is None or cfg.acquisition is None else version


def _puede_guardar(solicitud: Request) -> bool:
    altas = solicitud.app.state.altas
    return altas is not None and altas.puede_guardar


def _limpio(campos: dict[str, list[str]], nombre: str) -> list[str]:
    return [" ".join(v.split()) for v in campos.get(nombre, [])]


def _escrito(campos: dict[str, list[str]]) -> Escrito:
    def uno(nombre: str) -> str:
        return (_limpio(campos, nombre) or [""])[-1]

    return Escrito(
        articulos=tuple(uno(f"articulo-{n}") for n in (1, 2, 3)),
        alias=uno("cliente"),
        cantidad=uno("cantidad"),
        estados=tuple(_limpio(campos, "estado")),
        modalidad=uno("modalidad"),
        codigo_postal=uno("cp"),
    )


def _de_otra(solicitud: Request, numero: str) -> Escrito:
    """Los datos de una búsqueda anterior, para pedir otra parecida."""
    d = _existe(_consultas(solicitud).solicitud(_entero(numero), solicitud.app.state.reloj()))
    return _datos_de(d)


def _datos_de(d: DetalleSolicitud) -> Escrito:
    return Escrito(
        articulos=d.articulos,
        alias="" if d.alias == textos.AUSENTE else d.alias,
        cantidad=str(d.cantidad),
        estados=tuple(c.codigo for c in d.estados_aceptados),
        modalidad=d.modalidad.codigo,
        codigo_postal=d.codigo_postal or "",
    )


@dataclasses.dataclass(frozen=True, slots=True)
class _Mes:
    """Las consultas del mes según la PC. ``quedan``: ``None`` si todavía no lo ha dicho; entonces
    se deja pedir y quien decide es su contador."""

    quedan: int | None = None
    tope: int | None = None


def _mes(solicitud: Request, ahora: datetime, cfg: Configuracion) -> _Mes:
    r = _consultas(solicitud).reporte_worker()
    if r is None or r.dia is None or r.topes is None or r.topes.mensual is None:
        return _Mes()
    hoy = ahora.astimezone(ZoneInfo(cfg.general.timezone)).date()
    del_mes = (r.dia.year, r.dia.month) == (hoy.year, hoy.month)
    usadas = r.usadas_mes if del_mes else 0
    return _Mes(max(0, r.topes.mensual - usadas), r.topes.mensual)


def _extra_de(campos: dict[str, list[str]]) -> bool:
    return _limpio(campos, "extra")[-1:] == ["1"]


def _comercios(
    hoy: Hoy,
    revision: Revision | None,
    ahora: datetime,
    cfg: Configuracion,
    *,
    extra: bool = False,
) -> tuple[ComercioDeHoy, ...]:
    return comercios_de_hoy(
        () if revision is None else revision.items,
        {c.comercio.codigo: c.usadas for c in hoy.consultas},
        {p.comercio.codigo for p in hoy.pausas},
        ahora,
        cfg,
        agotados={c.comercio.codigo for c in hoy.consultas if c.agotadas},
        extra=extra,
    )


def _consultas_de(n: int) -> str:
    return f"{n} consulta" if n == 1 else f"{n} consultas"


def _frase(c: ComercioDeHoy) -> str:
    """Qué pasa hoy con un comercio."""
    nombre = textos.comercio(c.comercio)
    if c.estado is EstadoComercio.EN_PAUSA:
        return f"{nombre} está en pausa y no se consulta. Puedes reanudarlo desde Inicio."
    if c.usa is None or c.quedan is None:
        if c.estado is EstadoComercio.TOPE_DIARIO:
            return f"{nombre} llegó a su tope de hoy."
        return f"Se busca en {nombre}."
    if c.extra:
        return f"Se busca en {nombre} con {_consultas_de(c.usa)} extra."
    if c.estado is EstadoComercio.TOPE_DIARIO or not c.quedan:
        if not c.quedan:
            return f"{nombre} ya no tiene consultas por hoy. Mañana se renuevan."
        quedan = f"queda{'' if c.quedan == 1 else 'n'} {c.quedan}"
        return (
            f"Esta búsqueda pide {_consultas_de(c.usa)} a {nombre} y hoy {quedan}. "
            "Quita un artículo o pídela mañana."
        )
    if not c.usa:
        return f"Hoy {'queda' if c.quedan == 1 else 'quedan'} {_consultas_de(c.quedan)} a {nombre}."
    return f"Se busca en {nombre}: usa {c.usa} de las {_consultas_de(c.quedan)} que quedan hoy."


def _extras(comercios: tuple[ComercioDeHoy, ...]) -> int:
    """Cuántas consultas extra gastaría la búsqueda en los comercios sin cupo hoy."""
    return sum(c.usa or 0 for c in comercios if c.le_falta_cupo)


def _alcanza(necesita: int, mes: _Mes) -> bool:
    return mes.quedan is None or 0 < mes.quedan >= necesita


def _oferta(comercios: tuple[ComercioDeHoy, ...], mes: _Mes, marcada: bool) -> dict[str, Any]:
    """La casilla de consultas extra; vacío si a ningún comercio le falta cupo hoy."""
    faltan = [textos.comercio(c.comercio) for c in comercios if c.le_falta_cupo]
    if not faltan:
        return {}
    necesita = _extras(comercios)
    if not _alcanza(necesita, mes):
        quedan = "no quedan consultas" if not mes.quedan else f"solo quedan {mes.quedan}"
        return {
            "nota": f"Este mes {quedan} de {mes.tope}: no alcanza para buscar con consultas extra."
        }
    donde = faltan[0] if len(faltan) == 1 else f"{', '.join(faltan[:-1])} y {faltan[-1]}"
    partes = []
    if necesita:
        partes.append(f"Usa {_consultas_de(necesita)} extra")
    if mes.quedan is not None:
        partes.append(f"este mes quedan {mes.quedan} de {mes.tope}")
    detalle = "; ".join(partes)
    return {
        "casilla": f"Buscar hoy de todos modos en {donde}",
        "detalle": f"{detalle[:1].upper()}{detalle[1:]}." if detalle else "",
        "marcada": marcada,
    }


def _cupo(
    comercios: tuple[ComercioDeHoy, ...], mes: _Mes | None = None, extra: bool = False
) -> dict[str, Any]:
    """Lo que dice la barra de abajo: en qué comercios se busca y cuánto gasta."""
    return {
        "extra": _oferta(comercios, mes or _Mes(), extra),
        "frases": [_frase(c) for c in comercios]
        or ["Ningún comercio está activo para buscar. Actívalo antes de pedir una búsqueda."],
        "se_puede": any(c.se_consulta and (c.extra or c.quedan != 0) for c in comercios),
    }


def _pintar_nueva(
    solicitud: Request,
    version: VersionConfiguracion,
    escrito: Escrito,
    revision: Revision | None = None,
    estado: int = 200,
    *,
    extra: bool = False,
) -> Response:
    ahora = solicitud.app.state.reloj()
    consultas = _consultas(solicitud)
    hoy = consultas.hoy(ahora)
    anteriores = consultas.solicitudes(FiltroSolicitudes(), ahora)
    clientes = list(dict.fromkeys(f.alias for f in anteriores if f.alias != textos.AUSENTE))
    cfg = version.configuracion.contenido
    return _responder(
        solicitud,
        "solicitud_nueva.html",
        estado,
        activa="solicitudes",
        e=escrito,
        errores={} if revision is None else revision.errores,
        notas={} if revision is None else revision.notas,
        clientes=clientes[:_MAX_CLIENTES],
        condiciones=[(c.value, textos.CONDICION[c.value]) for c in Condicion],
        modalidades=[(m.value, textos.MODALIDAD[m.value]) for m in Modalidad],
        cupo=_cupo(
            _comercios(hoy, revision, ahora, cfg, extra=extra), _mes(solicitud, ahora, cfg), extra
        ),
        sin_worker=not hoy.worker_activo,
        puede_guardar=_puede_guardar(solicitud),
        max_articulo=MAX_ARTICULO,
        max_alias=MAX_ALIAS,
    )


def _revisar(version: VersionConfiguracion, escrito: Escrito, ahora: datetime) -> Revision:
    cfg = version.configuracion.contenido
    zona = ZoneInfo(cfg.general.timezone)
    return revisar(escrito, cfg, zona, ahora.astimezone(zona).date())


@router.get(_RUTA_NUEVA, include_in_schema=False)
@_pantalla
def nueva(solicitud: Request) -> Response:
    p = _Formulario(solicitud, frozenset({"de"}))
    version = _activa(solicitud)
    if version is None:
        return pagina_de_error(solicitud, 503, _SIN_PARTE_D)
    de = p.uno("de")
    if de is not None:
        escrito = _de_otra(solicitud, de)
        revision = _revisar(version, escrito, solicitud.app.state.reloj())
        return _pintar_nueva(solicitud, version, escrito, revision)
    cfg = version.configuracion.contenido
    return _pintar_nueva(
        solicitud,
        version,
        Escrito(estados=tuple(c.value for c in cfg.client_search.default_conditions)),
    )


@_pantalla
def _vista_previa(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    """Lo que cambia mientras se escribe: la nota o el error de cada campo ya lleno y la barra de
    abajo. A un campo vacío todavía no se le reclama."""
    version = _activa(solicitud)
    if version is None:
        return pagina_de_error(solicitud, 503, _SIN_PARTE_D)
    escrito, ahora = _escrito(campos), solicitud.app.state.reloj()
    revision = _revisar(version, escrito, ahora)
    llenos = {nombre for nombre in campos if any(_limpio(campos, nombre))}
    hoy = _consultas(solicitud).hoy(ahora)
    cfg, extra = version.configuracion.contenido, _extra_de(campos)
    mes = _mes(solicitud, ahora, cfg)
    return _responder(
        solicitud,
        "_solicitud_vista_previa.html",
        errores={c: e for c, e in revision.errores.items() if c in llenos or c == "estado"},
        notas=revision.notas,
        cupo=_cupo(_comercios(hoy, revision, ahora, cfg, extra=extra), mes, extra),
    )


def _para_guardar(solicitud: Request) -> VersionConfiguracion | None:
    """La configuración con la que se guarda (``None`` sin la parte D). Exige usuario y permiso."""
    if solicitud.app.state.acceso.usuario_de(solicitud) is None:
        raise ErrorApi(403, _DE_LA_API)
    version = _activa(solicitud)
    if version is not None and not _puede_guardar(solicitud):
        raise ErrorApi(403, "El tablero no tiene permiso de guardar búsquedas.")
    return version


@_pantalla
def _pedir(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    version = _para_guardar(solicitud)
    if version is None:
        return pagina_de_error(solicitud, 503, _SIN_PARTE_D)
    return _guardar(solicitud, version, _escrito(campos), extra=_extra_de(campos))


@_pantalla
def _con_extra(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    """ "Buscar de todos modos": la misma solicitud, ahora con consultas extra si hacen falta."""
    version = _para_guardar(solicitud)
    if version is None:
        return pagina_de_error(solicitud, 503, _SIN_PARTE_D)
    escrito = _de_otra(solicitud, solicitud.path_params["numero_texto"])
    return _guardar(solicitud, version, escrito, extra=True)


@_pantalla
def _elegir(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    """ "Es este": la misma solicitud, ahora con el modelo exacto de lo que se encontró."""
    version = _para_guardar(solicitud)
    if version is None:
        return pagina_de_error(solicitud, 503, _SIN_PARTE_D)
    ahora = solicitud.app.state.reloj()
    numero = _entero(solicitud.path_params["numero_texto"])
    d = _existe(_consultas(solicitud).solicitud(numero, ahora))
    elegido = (_limpio(campos, "articulo") or [""])[-1]
    iguales = [o for o in d.otras if o.se_puede_elegir and str(o.articulo) == elegido]
    if not iguales:
        return pagina_de_error(solicitud, 409, _YA_NO_ESTA)
    escrito = dataclasses.replace(
        _datos_de(d), articulos=(iguales[0].modelo or iguales[0].gtin or "",)
    )
    # Con datos de hace un momento no se vuelve a consultar: da igual cuántas consultas queden.
    vistas: dict[str, dict[str | None, datetime]] = {}
    for o in iguales:
        vistas.setdefault(o.comercio.codigo, {})[o.sucursal] = o.consultada.utc
    cfg = version.configuracion.contenido
    gratis = any(ya_consultado(c, v, ahora, cfg) for c, v in vistas.items())
    return _guardar(solicitud, version, escrito, gratis=gratis)


def _guardar(
    solicitud: Request,
    version: VersionConfiguracion,
    escrito: Escrito,
    *,
    gratis: bool = False,
    extra: bool = False,
) -> Response:
    """Revisa y guarda. ``gratis``: ya hay datos recientes, no hace falta que quede cupo.
    ``extra``: los comercios sin cupo hoy usan las del mes, si alcanzan (DEC-389)."""
    ahora = solicitud.app.state.reloj()
    revision = _revisar(version, escrito, ahora)
    if revision.solicitud is None:
        return _pintar_nueva(solicitud, version, escrito, revision, 422, extra=extra)
    hoy, cfg = _consultas(solicitud).hoy(ahora), version.configuracion.contenido
    comercios = _comercios(hoy, revision, ahora, cfg)
    if extra and (necesita := _extras(comercios)):
        if not _alcanza(necesita, _mes(solicitud, ahora, cfg)):
            return _pintar_nueva(solicitud, version, escrito, revision, 409)
        comercios = _comercios(hoy, revision, ahora, cfg, extra=True)
    if not gratis and not any(c.se_consulta for c in comercios):
        # Saldría "no consultado" en todos: mejor decirlo aquí y no perder lo escrito.
        return _pintar_nueva(solicitud, version, escrito, revision, 409)
    numero = solicitud.app.state.altas.guardar(
        SolicitudNueva(uuid4(), uuid4(), revision.solicitud, version.id, extra), ahora
    )
    return RedirectResponse(f"{_RUTA}/{numero}", status_code=303)


@router.post(f"{_RUTA_NUEVA}/vista-previa")
async def enviar_vista_previa(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _vista_previa)


@router.post(_RUTA_NUEVA)
async def enviar_nueva(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _pedir)


@router.post(f"{_RUTA}/{{numero_texto}}/elegir")
async def enviar_elegido(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _elegir)


@router.post(f"{_RUTA}/{{numero_texto}}/extra")
async def enviar_con_extra(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _con_extra)


# --- Detalle ---------------------------------------------------------------------------------


def _sin_consultar(solicitud: Request, d: DetalleSolicitud, ahora: datetime) -> dict[str, Any]:
    """El botón para buscar donde no se consultó por el tope del día; vacío si no aplica."""
    sin = [c.comercio.texto for c in d.sin_opciones if c.tope_diario]
    version = _activa(solicitud) if sin and d.estado.codigo not in _ABIERTAS else None
    if version is None or not _puede_guardar(solicitud):
        return {}
    cfg = version.configuracion.contenido
    revision = _revisar(version, _datos_de(d), ahora)
    comercios = _comercios(_consultas(solicitud).hoy(ahora), revision, ahora, cfg)
    return {
        "comercios": sin,
        "oferta": _oferta(comercios, _mes(solicitud, ahora, cfg), False),
    }


@router.get(f"{_RUTA}/{{numero_texto}}", include_in_schema=False)
@_pantalla
def solicitud_detalle(solicitud: Request, numero_texto: str) -> Response:
    p = _Formulario(solicitud, _P_SOLICITUD - {"formato"})
    al = p.al(solicitud)
    detalle = _existe(_consultas(solicitud).solicitud(_entero(numero_texto), al))
    al_pedido = p.uno("al")
    se_actualiza = detalle.estado.codigo in _ABIERTAS and al_pedido is None
    consulta = {"formato": ["csv"], **({"al": [al_pedido]} if al_pedido else {})}
    return _responder(
        solicitud,
        "solicitud.html",
        activa="solicitudes",
        d=detalle,
        enlace=enlace_seguro,
        # Con ``al`` fijo la respuesta sería siempre la misma: solo se actualiza la vigente.
        se_actualiza=se_actualiza,
        puede_elegir=_puede_guardar(solicitud),
        sin_consultar={} if al_pedido else _sin_consultar(solicitud, detalle, al),
        sin_worker=se_actualiza and not _consultas(solicitud).hoy(al).worker_activo,
        exportar=_url(f"{_RUTA_API}/{detalle.numero}", consulta),
    )
