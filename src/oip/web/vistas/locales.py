"""Pantalla Venta local de un artículo (CMP-108; DEC-374; T89).

Aquí Jesús pone en cuánto vendería el artículo cerca y los anuncios que vio, sin archivos ni
comandos. Mientras escribe, la vista previa dice cuánto ganaría en cada oferta de hoy y si con eso
convendría; las cuentas son las del motor (``oip.configurable.locales``). Al guardar,
``oip-ingesta`` vuelve a calcular esas ofertas.

Guardar exige una sesión de usuario: un token ``Bearer`` solo lee. Lo que llegó por archivo se ve,
pero no se quita desde aquí. Quitar no borra: queda quién y cuándo.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from oip.catalogos import Condicion
from oip.configurable.locales import Efecto, medir
from oip.configurable.servicio import SinConfiguracion
from oip.entradas.capturas import ComparableLocal, EstimadoLocal, Moneda
from oip.lectura import textos
from oip.lectura.formato import Codigo, Monto
from oip.lectura.modelos import (
    CapturasArticulo,
    ComparableLeido,
    DetalleArticulo,
    EstimadoLeido,
)
from oip.persistencia.locales import AnuncioNuevo, EstimadoNuevo, NoEsta, YaSeUso
from oip.persistencia.repositorios import VersionConfiguracion
from oip.registros.compras import Revision
from oip.registros.locales import (
    AnuncioEscrito,
    EstimadoEscrito,
    revisar_anuncio,
    revisar_estimado,
)
from oip.web.api import ErrorApi, _existe, _uuid
from oip.web.vistas._comun import (
    _consultas,
    _Formulario,
    _pantalla,
    _responder,
    con_formulario,
    pagina_de_error,
)
from oip.web.vistas.articulos import _etiqueta, nombre_de_ciudad
from oip.web.vistas.compras import _hoy, _id, _llenos, _uno

router = APIRouter()

_RUTA = "/articulos/{id_texto}/venta-local"
#: Si en este tiempo nadie recalculó, ``oip-ingesta`` no está trabajando.
_ESPERA_MIN = 5
#: Cuántas ofertas del artículo se explican; las demás solo se cuentan.
_MAX_OFERTAS = 3
_DE_LA_API = "Guardar precios exige entrar con tu usuario; un token solo puede leer."
_SIN_PERMISO = "El tablero no tiene permiso de guardar precios locales."
_YA_NO_ESTA = "Ese precio ya se había cambiado o quitado. Vuelve a la venta local del artículo."
_YA_SE_USO = "Esa página ya había guardado otro precio. Ábrela de nuevo y vuelve a escribirlo."
_SIN_CONFIGURACION = "Falta cargar una configuración para poder guardar precios."
_CAMPOS_ESTIMADO = ("precio", "condicion")
_CAMPOS_ANUNCIO = ("precio", "moneda", "cambio", "ciudad", "condicion", "fecha", "vendido")


# --- Lo que hay ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Articulo:
    a: DetalleArticulo
    c: CapturasArticulo
    version: VersionConfiguracion | None

    @property
    def ruta(self) -> str:
        return f"/articulos/{self.a.id}/venta-local"

    @property
    def ciudades(self) -> tuple[str, ...]:
        if self.version is None:
            return ()
        return tuple(self.version.configuracion.contenido.private_sellers.cities)

    @property
    def condicion(self) -> str:
        """El estado de sus ofertas: es el que casi siempre se va a escribir."""
        vistas = [p.condicion.codigo for p in self.a.publicaciones if p.condicion is not None]
        return vistas[0] if vistas else Condicion.NEW.value


def _el_articulo(solicitud: Request) -> _Articulo:
    id_ = _uuid(solicitud.path_params["id_texto"])
    al = solicitud.app.state.reloj()
    consultas = _consultas(solicitud)
    configurador = solicitud.app.state.configurador
    try:
        version = None if configurador is None else configurador.activa(al)
    except SinConfiguracion:
        version = None
    return _Articulo(
        _existe(consultas.articulo(id_, al)), _existe(consultas.capturas(id_, al)), version
    )


def _puede_guardar(solicitud: Request) -> bool:
    locales = solicitud.app.state.locales
    return locales is not None and locales.puede_guardar


def _usuario(solicitud: Request) -> str:
    usuario: str | None = solicitud.app.state.acceso.usuario_de(solicitud)
    if usuario is None:
        raise ErrorApi(403, _DE_LA_API)
    if not _puede_guardar(solicitud):
        raise ErrorApi(403, _SIN_PERMISO)
    return usuario


def _anuncio_del_tablero(x: _Articulo, id_: UUID | None) -> ComparableLeido | None:
    if id_ is None:
        return None
    return _existe(next((c for c in x.c.comparables if c.id == id_ and c.del_tablero), None))


def _en_orden_de_captura[T: (ComparableLeido, EstimadoLeido)](leidos: Sequence[T]) -> list[T]:
    """El mismo orden en que los recibe el motor: decide entre dos del mismo día."""
    return sorted(leidos, key=lambda x: (x.capturada.utc, x.id))


def _comparables(x: _Articulo, sin: UUID | None = None) -> list[ComparableLocal]:
    return [
        ComparableLocal.model_validate(
            {
                "condition": c.condicion.codigo,
                "askingPrice": c.precio_pedido.valor,
                "currency": c.moneda,
                "exchangeRate": c.tipo_de_cambio,
                "city": c.ciudad,
                "date": c.fecha,
                "sold": c.vendido,
            }
        )
        for c in _en_orden_de_captura(x.c.comparables)
        if c.id != sin
    ]


def _estimados(x: _Articulo, sin: Condicion | None = None) -> list[EstimadoLocal]:
    """``sin``: el estado cuyo estimado del tablero se va a reemplazar."""
    return [
        EstimadoLocal(
            condition=None if e.condicion is None else Condicion(e.condicion.codigo),
            price=e.precio.valor,
            date=e.fecha,
        )
        for e in _en_orden_de_captura(x.c.estimados)
        if not (e.del_tablero and e.condicion is not None and e.condicion.codigo == sin)
    ]


# --- Cuánto ganaría --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Cuenta:
    """Lo que dice la página de una oferta. ``tono``: ``bien``, ``mal`` o vacío."""

    titulo: str
    href: str
    tono: str
    frases: tuple[str, ...]


def _minuscula(texto: str) -> str:
    return texto[:1].lower() + texto[1:]


def _frases(efecto: Efecto) -> tuple[str, tuple[str, ...]]:
    local, r = efecto.local, efecto.registro
    frases = []
    tono = ""
    causas = (
        ()
        if local is None
        else tuple(Codigo.de(x).texto for x in (*local.causas_cerrado, *local.causas_por_revisar))
    )
    if local is None or local.precio_venta is None:
        falta = f": {', '.join(map(_minuscula, causas))}" if causas else ""
        frases.append(f"Todavía no se puede calcular la venta local{falta}.")
    else:
        venta = Monto.de(local.precio_venta).texto
        if local.margen_ajustado is None:
            frases.append(f"Cuenta con venderlo en {venta}, ya con el regateo.")
        else:
            verbo = "pierdes" if local.margen_ajustado < 0 else "ganas"
            tono = "mal" if local.margen_ajustado < 0 else "bien"
            ganancia = Monto.de(abs(local.margen_ajustado)).texto
            frases.append(
                f"Vendiéndolo en {venta}, ya con el regateo, {verbo} {ganancia} por pieza."
            )
        if efecto.tope is not None:
            tope = Monto.de(efecto.tope).texto
            frases.append(f"Cuenta el anuncio más barato, {tope}, porque pide menos que tú.")
        if causas:
            frases.append(f"Pero la venta local sigue cerrada: {', '.join(causas).lower()}.")
    if r.nivel_aviso is not None:
        frases.append(f"Con eso la oferta es {Codigo.de(r.nivel_aviso).texto}.")
    else:
        por_que = [_minuscula(textos.por_que_no(m.value)) for m in r.motivos]
        if not por_que:
            por_que = [_minuscula(textos.por_que_no(r.resultado.value))]
        frases.append(f"Todavía no se recomienda: {'; '.join(por_que)}.")
    return tono, tuple(frases)


def _cuentas(
    solicitud: Request,
    x: _Articulo,
    comparables: Sequence[ComparableLocal],
    estimados: Sequence[EstimadoLocal],
) -> tuple[list[_Cuenta], int]:
    """Cada oferta vigente con esos precios y cuántas más hay."""
    evaluadas = [p for p in x.a.publicaciones if p.ultima_evaluacion is not None]
    if x.version is None or not evaluadas:
        return [], 0
    elegidas = evaluadas[:_MAX_OFERTAS]
    ids = [p.ultima_evaluacion.id for p in elegidas]  # type: ignore[union-attr]
    entradas = solicitud.app.state.configurador.contextos(ids)
    cuentas = []
    for publicacion, id_ in zip(elegidas, ids, strict=True):
        entrada = entradas.get(id_)
        efecto = (
            None
            if entrada is None
            else medir(entrada, comparables, estimados, x.version.configuracion)
        )
        if efecto is None:
            tono, frases = "", ("No se pudo calcular con lo guardado de esta oferta.",)
        else:
            tono, frases = _frases(efecto)
        titulo = f"{_etiqueta(publicacion.comercio, publicacion.sucursal)}, "
        titulo += publicacion.precio.texto
        cuentas.append(_Cuenta(titulo, f"/evaluaciones/{id_}", tono, frases))
    return cuentas, len(evaluadas) - len(elegidas)


def _otro_estado(x: _Articulo, condicion: Condicion) -> str | None:
    """Un precio de otro estado no mueve las ofertas: hay que decirlo."""
    if not x.a.publicaciones or condicion.value == x.condicion:
        return None
    mio, suyo = (textos.CONDICION[c].lower() for c in (condicion.value, x.condicion))
    return f"Este precio es de uno {mio} y la oferta es de uno {suyo}: no la cambia."


def _previa(
    solicitud: Request, x: _Articulo, revision: Revision, corrige: UUID | None, anuncio: bool
) -> dict[str, Any]:
    """Lo que pinta la barra de abajo mientras se escribe."""
    v = revision.valores
    if revision.errores:
        pide = "Llena los datos del anuncio" if anuncio else "Escribe en cuánto lo venderías"
        return {"pide": f"{pide} para ver cuánto ganarías."}
    if anuncio:
        captura = AnuncioNuevo(
            uuid4(), x.a.id, **_datos_de_anuncio(v), usuario="-", id_configuracion=0
        )
        juntos = [*_comparables(x, corrige), captura._captura()], _estimados(x)
    else:
        nuevo = EstimadoLocal(condition=v["condicion"], price=v["precio"], date=_hoy(solicitud))
        juntos = _comparables(x), [*_estimados(x, v["condicion"]), nuevo]
    cuentas, mas = _cuentas(solicitud, x, *juntos)
    return {"cuentas": cuentas, "mas": mas, "nota": _otro_estado(x, v["condicion"])}


def _datos_de_anuncio(v: Any) -> dict[str, Any]:
    return {
        n: v[n] for n in ("condicion", "precio", "moneda", "cambio", "ciudad", "vendido", "fecha")
    }


# --- Pintar ----------------------------------------------------------------------------------


def _avance(solicitud: Request, c: CapturasArticulo) -> dict[str, Any] | None:
    if c.por_recalcular is None:
        return None
    espera = solicitud.app.state.reloj() - c.por_recalcular.utc
    return {"detenido": espera.total_seconds() >= _ESPERA_MIN * 60}


def _condiciones() -> list[tuple[str, str]]:
    return list(textos.CONDICION.items())


def _estimado_actual(x: _Articulo) -> EstimadoEscrito:
    """El del tablero, para cambiarlo; si no hay, vacío y con el estado de la oferta."""
    puesto = next(
        (
            e
            for e in x.c.estimados
            if e.del_tablero and e.condicion is not None and e.condicion.codigo == x.condicion
        ),
        None,
    )
    return EstimadoEscrito("" if puesto is None else f"{puesto.precio.valor:.2f}", x.condicion)


def _pintar(
    solicitud: Request,
    x: _Articulo,
    escrito: EstimadoEscrito | None = None,
    ficha: UUID | None = None,
    revision: Revision | None = None,
    estado: int = 200,
) -> Response:
    escrito = escrito or _estimado_actual(x)
    return _responder(
        solicitud,
        "venta_local.html",
        estado,
        activa="articulos",
        a=x.a,
        c=x.c,
        ruta=x.ruta,
        e=escrito,
        ficha=ficha or uuid4(),
        errores={} if revision is None else revision.errores,
        previa=_previa(solicitud, x, revision or revisar_estimado(escrito), None, False),
        condiciones=_condiciones(),
        condicion=textos.CONDICION,
        nombre_de_ciudad=nombre_de_ciudad,
        avance=_avance(solicitud, x.c),
        puede_guardar=_puede_guardar(solicitud) and x.version is not None,
    )


def _pintar_anuncio(
    solicitud: Request,
    x: _Articulo,
    escrito: AnuncioEscrito,
    ficha: UUID,
    corrige: ComparableLeido | None,
    revision: Revision | None = None,
    estado: int = 200,
) -> Response:
    hoy = _hoy(solicitud)
    revisada = revision or revisar_anuncio(escrito, x.ciudades, hoy)
    return _responder(
        solicitud,
        "venta_local_anuncio.html",
        estado,
        activa="articulos",
        a=x.a,
        ruta=x.ruta,
        e=escrito,
        ficha=ficha,
        corrige=corrige,
        errores={} if revision is None else revision.errores,
        previa=_previa(solicitud, x, revisada, None if corrige is None else corrige.id, True),
        condiciones=_condiciones(),
        monedas=((Moneda.USD.value, "Dólares"), (Moneda.MXN.value, "Pesos")),
        ciudades=[(c, nombre_de_ciudad(c)) for c in x.ciudades],
        hoy=hoy.isoformat(),
        puede_guardar=_puede_guardar(solicitud) and x.version is not None,
    )


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def venta_local(solicitud: Request, id_texto: str) -> Response:
    _Formulario(solicitud, frozenset())
    return _pintar(solicitud, _el_articulo(solicitud))


@router.get(_RUTA + "/avance", include_in_schema=False)
@_pantalla
def avance(solicitud: Request, id_texto: str) -> Response:
    """La banda del recálculo: se vuelve a pedir sola hasta que termina."""
    al = solicitud.app.state.reloj()
    id_ = _uuid(id_texto)
    c = _existe(_consultas(solicitud).capturas(id_, al))
    sigue = _avance(solicitud, c)
    return _responder(
        solicitud, "_venta_local_avance.html", avance=sigue or {"listo": True}, id_articulo=id_
    )


@router.get(_RUTA + "/anuncio", include_in_schema=False)
@_pantalla
def anuncio(solicitud: Request, id_texto: str) -> Response:
    p = _Formulario(solicitud, frozenset({"corrige"}))
    x = _el_articulo(solicitud)
    corrige = _anuncio_del_tablero(x, _id(p.uno("corrige") or ""))
    cambio = x.c.ultimo_tipo_de_cambio
    if corrige is None:
        escrito = AnuncioEscrito(
            cambio="" if cambio is None else f"{cambio:f}",
            condicion=x.condicion,
            fecha=_hoy(solicitud).isoformat(),
        )
    else:
        cambio = corrige.tipo_de_cambio or cambio
        escrito = AnuncioEscrito(
            f"{corrige.precio_pedido.valor:.2f}",
            corrige.moneda,
            "" if cambio is None else f"{cambio:f}",
            corrige.ciudad,
            corrige.condicion.codigo,
            corrige.fecha.isoformat(),
            "si" if corrige.vendido else "",
        )
    return _pintar_anuncio(solicitud, x, escrito, uuid4(), corrige)


# --- Lo que se manda -------------------------------------------------------------------------


def _estimado_escrito(campos: dict[str, list[str]]) -> EstimadoEscrito:
    return EstimadoEscrito(*(_uno(campos, n) for n in _CAMPOS_ESTIMADO))


def _anuncio_escrito(campos: dict[str, list[str]]) -> AnuncioEscrito:
    return AnuncioEscrito(*(_uno(campos, n) for n in _CAMPOS_ANUNCIO))


def _responder_previa(
    solicitud: Request,
    revision: Revision,
    campos: dict[str, list[str]],
    nombres: tuple[str, ...],
    previa: dict[str, Any],
) -> Response:
    return _responder(
        solicitud,
        "_venta_local_vista_previa.html",
        errores=_llenos(revision, campos),
        nombres=nombres,
        previa=previa,
    )


@_pantalla
def _previa_de_estimado(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    x = _el_articulo(solicitud)
    revision = revisar_estimado(_estimado_escrito(campos))
    previa = _previa(solicitud, x, revision, None, False)
    return _responder_previa(solicitud, revision, campos, _CAMPOS_ESTIMADO, previa)


@_pantalla
def _previa_de_anuncio(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    x = _el_articulo(solicitud)
    revision = revisar_anuncio(_anuncio_escrito(campos), x.ciudades, _hoy(solicitud))
    corrige = _id(_uno(campos, "corrige"))
    previa = _previa(solicitud, x, revision, corrige, True)
    return _responder_previa(solicitud, revision, campos, _CAMPOS_ANUNCIO, previa)


def _guardar(
    solicitud: Request,
    x: _Articulo,
    nuevo: EstimadoNuevo | AnuncioNuevo,
    corrige: UUID | None = None,
) -> Response:
    try:
        solicitud.app.state.locales.guardar(nuevo, solicitud.app.state.reloj(), corrige=corrige)
    except YaSeUso:
        return pagina_de_error(solicitud, 409, _YA_SE_USO)
    except NoEsta:
        return pagina_de_error(solicitud, 409, _YA_NO_ESTA)
    return RedirectResponse(x.ruta, status_code=303)


@_pantalla
def _guardar_estimado(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = _usuario(solicitud)
    x = _el_articulo(solicitud)
    ficha = _uuid(_uno(campos, "ficha"))
    if x.version is None:
        return pagina_de_error(solicitud, 503, _SIN_CONFIGURACION)
    escrito = _estimado_escrito(campos)
    revision = revisar_estimado(escrito)
    if revision.errores:
        return _pintar(solicitud, x, escrito, ficha, revision, 422)
    v = revision.valores
    nuevo = EstimadoNuevo(
        ficha, x.a.id, v["condicion"], v["precio"], _hoy(solicitud), usuario, x.version.id
    )
    return _guardar(solicitud, x, nuevo)


@_pantalla
def _guardar_anuncio(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = _usuario(solicitud)
    x = _el_articulo(solicitud)
    ficha = _uuid(_uno(campos, "ficha"))
    corrige = _id(_uno(campos, "corrige"))
    if x.version is None:
        return pagina_de_error(solicitud, 503, _SIN_CONFIGURACION)
    escrito = _anuncio_escrito(campos)
    revision = revisar_anuncio(escrito, x.ciudades, _hoy(solicitud))
    if revision.errores:
        el_de_antes = _anuncio_del_tablero(x, corrige)
        return _pintar_anuncio(solicitud, x, escrito, ficha, el_de_antes, revision, 422)
    nuevo = AnuncioNuevo(
        ficha,
        x.a.id,
        **_datos_de_anuncio(revision.valores),
        usuario=usuario,
        id_configuracion=x.version.id,
    )
    return _guardar(solicitud, x, nuevo, corrige)


@_pantalla
def _quitar(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = _usuario(solicitud)
    id_ = _uuid(solicitud.path_params["id_texto"])
    precio = _uuid(_uno(campos, "precio"))
    try:
        solicitud.app.state.locales.quitar(id_, precio, usuario, solicitud.app.state.reloj())
    except NoEsta:
        return pagina_de_error(solicitud, 409, _YA_NO_ESTA)
    return RedirectResponse(f"/articulos/{id_}/venta-local", status_code=303)


@router.post(_RUTA + "/vista-previa")
async def enviar_previa_de_estimado(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _previa_de_estimado)


@router.post(_RUTA)
async def enviar_estimado(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _guardar_estimado)


@router.post(_RUTA + "/anuncio/vista-previa")
async def enviar_previa_de_anuncio(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _previa_de_anuncio)


@router.post(_RUTA + "/anuncio")
async def enviar_anuncio(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _guardar_anuncio)


@router.post(_RUTA + "/quitar")
async def enviar_quitar(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _quitar)
