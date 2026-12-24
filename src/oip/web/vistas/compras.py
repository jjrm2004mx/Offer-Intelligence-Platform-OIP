"""Pantallas Compras y ventas (CMP-104; DEC-370; T85).

La lista da cada compra con lo que falta por vender, lo que dejó de verdad y la diferencia con lo
que OIP calculó. "Registrar compra" sale de una oferta evaluada (el botón "Ya lo compré" del Detalle
o el buscador de esta pantalla), porque ahí está la cuenta contra la que se compara. En la compra se
registra cada venta y se ve de dónde salió la diferencia.

Mientras se escribe, la vista previa dice cuánto sale cada pieza o cuánto se gana. Las cuentas son
de ``oip.registros.compras``. Registrar exige una sesión de usuario: un token ``Bearer`` solo lee.
Quitar no borra: queda quién y cuándo.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from oip.catalogos import Canal
from oip.configurable.servicio import SinConfiguracion
from oip.lectura import textos
from oip.lectura.filtros import ORDEN_EVALUACIONES, FiltroEvaluaciones, FiltroInvalido
from oip.lectura.formato import Codigo, Monto
from oip.lectura.modelos import CompraLeida, FilaEvaluacion, VentaLeida
from oip.persistencia.compras import (
    CompraNueva,
    NoAlcanzan,
    NoEsta,
    TieneVentas,
    VentaNueva,
)
from oip.persistencia.lectura._compras import calculado_en
from oip.registros.compras import (
    MAX_UNIDADES,
    CompraEscrita,
    Revision,
    VentaEscrita,
    comparar,
    por_pieza,
    repartir_costo,
    revisar_compra,
    revisar_venta,
)
from oip.web.api import ErrorApi, _existe, _uuid
from oip.web.vistas._comun import (
    _consultas,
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

_RUTA = "/compras"
_NUEVA = "/compras/nueva"
_API = "/api/v1/compras"
_ESTADOS = {"por_vender": "Por vender", "vendidas": "Vendidas"}
_ENCONTRADAS = 20
_COLUMNAS = (
    ("producto", "Artículo", False),
    ("comprada", "Comprada", False),
    ("pagado", "Pagaste", True),
    ("estado", "Por vender", False),
    ("ganancia", "Ganancia real", True),
    ("diferencia", "Contra lo calculado", True),
)
_DE_LA_API = "Registrar compras exige entrar con tu usuario; un token solo puede leer."
_SIN_PERMISO = "El tablero no tiene permiso de guardar compras."
_CON_VENTAS = "Esta compra ya tiene ventas. Quita primero sus ventas y vuelve a intentar."
_YA_NO_ESTA = "Esa compra o esa venta ya se había quitado. Vuelve a la lista."
_SIN_CONFIGURACION = "Falta cargar una configuración para poder guardar ventas."


# --- Comunes ---------------------------------------------------------------------------------


def _hoy(solicitud: Request) -> date:
    zona = solicitud.app.state.zona
    ahora: datetime = solicitud.app.state.reloj()
    return ahora.astimezone(ZoneInfo(zona) if zona else None).date()


def _puede_guardar(solicitud: Request) -> bool:
    compras = solicitud.app.state.compras
    return compras is not None and compras.puede_guardar


def _usuario(solicitud: Request) -> str:
    """El usuario que registra; ``403`` con un token o sin permiso de guardar."""
    usuario: str | None = solicitud.app.state.acceso.usuario_de(solicitud)
    if usuario is None:
        raise ErrorApi(403, _DE_LA_API)
    if not _puede_guardar(solicitud):
        raise ErrorApi(403, _SIN_PERMISO)
    return usuario


def _uno(campos: dict[str, list[str]], nombre: str) -> str:
    return " ".join((campos.get(nombre) or [""])[-1].split())


def _id(texto: str) -> UUID | None:
    return _uuid(texto) if texto else None


def _la_compra(solicitud: Request, id_: UUID) -> CompraLeida:
    todas = _consultas(solicitud).compras(solicitud.app.state.reloj()).compras
    return _existe(next((c for c in todas if c.id == id_), None))


def _la_oferta(solicitud: Request, id_: UUID) -> FilaEvaluacion:
    return _existe(_consultas(solicitud).oferta(id_, solicitud.app.state.reloj()))


def _llenos(revision: Revision, campos: dict[str, list[str]]) -> dict[str, str]:
    """A un campo vacío todavía no se le reclama mientras se escribe."""
    return {c: e for c, e in revision.errores.items() if _uno(campos, c)}


def _estado(c: CompraLeida) -> Codigo:
    if c.quedan:
        return Codigo("POR_VENDER", f"{c.quedan} de {c.unidades}")
    return Codigo("VENDIDA", "Todo vendido")


def _calculos(oferta: FilaEvaluacion | None) -> list[dict[str, Any]]:
    """Lo que OIP calculó por pieza en cada canal, para tenerlo a la vista al registrar."""
    lista = []
    for canal in Canal:
        c = calculado_en(oferta, canal)
        if c is not None:
            lista.append(
                {
                    "canal": Codigo.de(canal),
                    "precio": Monto.de(c.precio_venta),
                    "gastos": Monto.de(c.costo_venta),
                    "ganancia": Monto.de(c.ganancia),
                }
            )
    return lista


def _contra(diferencia: Decimal, cosa: str) -> str:
    if not diferencia:
        return f"Justo lo que OIP calculó{cosa}."
    sentido = "más" if diferencia > 0 else "menos"
    return f"{Monto.de(abs(diferencia)).texto} {sentido} de lo que OIP calculó{cosa}."


# --- Lista -----------------------------------------------------------------------------------


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def lista(solicitud: Request) -> Response:
    p = _Formulario(solicitud, frozenset({"estado"}))
    estado = p.uno("estado")
    if estado is not None and estado not in _ESTADOS:
        raise FiltroInvalido("estado", "debe ser por_vender o vendidas")
    datos = _consultas(solicitud).compras(solicitud.app.state.reloj())
    grupos = {
        "por_vender": [c for c in datos.compras if c.quedan],
        "vendidas": [c for c in datos.compras if not c.quedan],
    }
    pestanas = [
        {
            "texto": "Todas",
            "href": _RUTA,
            "activa": estado is None,
            "cuenta": len(datos.compras),
        },
        *(
            {
                "texto": texto,
                "href": _url(_RUTA, {"estado": [codigo]}),
                "activa": estado == codigo,
                "cuenta": len(grupos[codigo]),
            }
            for codigo, texto in _ESTADOS.items()
        ),
    ]
    filas = datos.compras if estado is None else grupos[estado]
    return _responder(
        solicitud,
        "compras.html",
        activa="compras",
        d=datos,
        filas=[{"c": c, "estado": _estado(c)} for c in filas],
        pestanas=pestanas,
        titulos_de_tabla=_titulos_de(_COLUMNAS, None),
        sin_compras=textos.SIN_COMPRAS,
        exportar=_url(_API, {"formato": ["csv"]}) if datos.compras else None,
        nueva=_NUEVA,
        nueva_texto="Registrar compra",
    )


# --- Registrar una compra --------------------------------------------------------------------


def _buscar(solicitud: Request, texto: str) -> tuple[list[FilaEvaluacion], int]:
    """Las ofertas vigentes que tienen todas las palabras, la más reciente primero, y cuántas son.
    Hay una por publicación: el mismo artículo en dos tiendas son dos compras distintas."""
    palabras = texto.casefold().split()
    ofertas = _consultas(solicitud).evaluaciones_todas(
        FiltroEvaluaciones(vista="vigentes"),
        ORDEN_EVALUACIONES,
        solicitud.app.state.reloj(),
        solicitud.app.state.ajustes.csv_max_filas,
    )

    def tiene(f: FilaEvaluacion) -> bool:
        donde = (f.producto, f.titulo, f.gtin, f.comercio.texto, f.sucursal)
        junto = " ".join(d for d in donde if d).casefold()
        return all(p in junto for p in palabras)

    halladas = sorted(filter(tiene, ofertas), key=lambda f: f.evaluada.utc, reverse=True)
    return halladas[:_ENCONTRADAS], len(halladas)


def _barra_de_compra(revision: Revision, oferta: FilaEvaluacion) -> dict[str, Any]:
    v = revision.valores
    if "unidades" not in v or "total" not in v:
        return {"frases": ["Escribe cuántas y cuánto pagaste para ver cuánto te salió cada una."]}
    cada = por_pieza(v["total"], v["unidades"])
    frases = [f"Cada pieza te salió en {Monto.de(cada).texto}."]
    if oferta.costo_compra is not None:
        frases.append(_contra(cada - oferta.costo_compra.valor, " por pieza"))
    return {"frases": frases}


def _pintar_compra(
    solicitud: Request,
    oferta: FilaEvaluacion,
    escrita: CompraEscrita,
    ficha: UUID,
    corrige: CompraLeida | None,
    revision: Revision | None = None,
    estado: int = 200,
) -> Response:
    barra = _barra_de_compra(revision or revisar_compra(escrita, _hoy(solicitud)), oferta)
    return _responder(
        solicitud,
        "compra_nueva.html",
        estado,
        activa="compras",
        o=oferta,
        e=escrita,
        ficha=ficha,
        corrige=corrige,
        errores={} if revision is None else revision.errores,
        barra=barra,
        calculos=_calculos(oferta),
        hoy=_hoy(solicitud).isoformat(),
        max_unidades=MAX_UNIDADES,
        puede_guardar=_puede_guardar(solicitud),
        enlace=enlace_seguro(oferta.enlace_comercio),
    )


@router.get(_NUEVA, include_in_schema=False)
@_pantalla
def nueva(solicitud: Request) -> Response:
    p = _Formulario(solicitud, frozenset({"de", "q", "corrige"}))
    corrige, de = p.uno("corrige"), p.uno("de")
    if corrige is not None:
        compra = _la_compra(solicitud, _uuid(corrige))
        if compra.ventas:
            return pagina_de_error(solicitud, 409, _CON_VENTAS)
        escrita = CompraEscrita(
            str(compra.unidades), f"{compra.total.valor:.2f}", compra.comprada.isoformat()
        )
        oferta = _la_oferta(solicitud, compra.evaluacion)
        return _pintar_compra(solicitud, oferta, escrita, uuid4(), compra)
    if de is not None:
        oferta = _la_oferta(solicitud, _uuid(de))
        escrita = CompraEscrita(fecha=_hoy(solicitud).isoformat())
        return _pintar_compra(solicitud, oferta, escrita, uuid4(), None)
    q = p.uno("q") or ""
    halladas, cuantas = _buscar(solicitud, q)
    return _responder(
        solicitud,
        "compra_elegir.html",
        activa="compras",
        q=q,
        ofertas=halladas,
        cuantas=cuantas,
    )


def _compra_escrita(campos: dict[str, list[str]]) -> CompraEscrita:
    return CompraEscrita(*(_uno(campos, n) for n in ("unidades", "total", "fecha")))


@_pantalla
def _previa_de_compra(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    oferta = _la_oferta(solicitud, _uuid(_uno(campos, "de")))
    revision = revisar_compra(_compra_escrita(campos), _hoy(solicitud))
    return _responder(
        solicitud,
        "_compra_vista_previa.html",
        errores=_llenos(revision, campos),
        nombres=("unidades", "total", "fecha"),
        barra=_barra_de_compra(revision, oferta),
    )


@_pantalla
def _comprar(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = _usuario(solicitud)
    oferta = _la_oferta(solicitud, _uuid(_uno(campos, "de")))
    ficha = _uuid(_uno(campos, "ficha"))
    corrige = _id(_uno(campos, "corrige"))
    escrita = _compra_escrita(campos)
    revision = revisar_compra(escrita, _hoy(solicitud))
    if revision.errores:
        compra = None if corrige is None else _la_compra(solicitud, corrige)
        return _pintar_compra(solicitud, oferta, escrita, ficha, compra, revision, 422)
    v = revision.valores
    nueva_ = CompraNueva(ficha, oferta.id, v["unidades"], v["total"], v["fecha"], usuario)
    try:
        solicitud.app.state.compras.comprar(nueva_, solicitud.app.state.reloj(), corrige=corrige)
    except TieneVentas:
        return pagina_de_error(solicitud, 409, _CON_VENTAS)
    except NoEsta:
        return pagina_de_error(solicitud, 409, _YA_NO_ESTA)
    return RedirectResponse(f"{_RUTA}/{ficha}", status_code=303)


@router.post(f"{_NUEVA}/vista-previa")
async def enviar_previa_de_compra(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _previa_de_compra)


@router.post(_NUEVA)
async def enviar_compra(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _comprar)


# --- Una compra y sus ventas -----------------------------------------------------------------


def _la_venta(compra: CompraLeida, id_: UUID | None) -> VentaLeida | None:
    if id_ is None:
        return None
    return _existe(next((v for v in compra.ventas if v.id == id_), None))


def _por_vender(compra: CompraLeida, corrige: VentaLeida | None) -> int:
    """Lo que se puede poner en el formulario: al corregir una venta, sus piezas vuelven."""
    return compra.quedan + (0 if corrige is None else corrige.unidades)


def _venta_nueva(compra: CompraLeida, solicitud: Request) -> VentaEscrita:
    elegido = None if compra.oferta is None else compra.oferta.canal_elegido
    return VentaEscrita(
        canal="" if elegido is None else elegido.codigo, fecha=_hoy(solicitud).isoformat()
    )


def _de_venta(v: VentaLeida) -> VentaEscrita:
    return VentaEscrita(
        v.canal.codigo,
        str(v.unidades),
        f"{v.precio.valor:.2f}",
        f"{v.gastos.valor:.2f}",
        v.vendida.isoformat(),
    )


def _barra_de_venta(
    revision: Revision, compra: CompraLeida, corrige: VentaLeida | None
) -> dict[str, Any]:
    v = revision.valores
    if not {"unidades", "precio", "gastos"} <= v.keys():
        return {"frases": ["Escribe el precio y los gastos para ver cuánto te queda."]}
    antes = [x.unidades for x in compra.ventas if corrige is None or x.id != corrige.id]
    costos, _ = repartir_costo(compra.total.valor, compra.unidades, [*antes, v["unidades"]])
    calculado = calculado_en(compra.oferta, v["canal"]) if "canal" in v else None
    final = comparar(v["unidades"], v["precio"], costos[-1], v["gastos"], calculado)[-1]
    verbo = "Pierdes" if final.real < 0 else "Ganas"
    frases = [f"{verbo} {Monto.de(abs(final.real)).texto}."]
    if final.calculado is not None:
        frases.append(_contra(final.real - final.calculado, ""))
    elif "canal" in v:
        frases.append("OIP no calculó la ganancia en este canal: no hay contra qué comparar.")
    return {"frases": frases, "peligro": final.real < 0}


def _pintar(
    solicitud: Request,
    compra: CompraLeida,
    corrige: VentaLeida | None = None,
    escrita: VentaEscrita | None = None,
    ficha: UUID | None = None,
    revision: Revision | None = None,
    estado: int = 200,
) -> Response:
    if escrita is None:
        escrita = _venta_nueva(compra, solicitud) if corrige is None else _de_venta(corrige)
    por_vender = _por_vender(compra, corrige)
    revisada = revision or revisar_venta(escrita, por_vender, compra.comprada, _hoy(solicitud))
    return _responder(
        solicitud,
        "compra.html",
        estado,
        activa="compras",
        c=compra,
        o=compra.oferta,
        estado_de_compra=_estado(compra),
        calculos=_calculos(compra.oferta),
        corrige=corrige,
        por_vender=por_vender,
        e=escrita,
        ficha=ficha or uuid4(),
        errores={} if revision is None else revision.errores,
        barra=_barra_de_venta(revisada, compra, corrige),
        canales=[Codigo.de(c) for c in Canal],
        hoy=_hoy(solicitud).isoformat(),
        puede_guardar=_puede_guardar(solicitud),
    )


@router.get(f"{_RUTA}/{{id_texto}}", include_in_schema=False)
@_pantalla
def compra(solicitud: Request, id_texto: str) -> Response:
    p = _Formulario(solicitud, frozenset({"corrige"}))
    la_compra = _la_compra(solicitud, _uuid(id_texto))
    corrige = _la_venta(la_compra, _id(p.uno("corrige") or ""))
    return _pintar(solicitud, la_compra, corrige)


def _venta_escrita(campos: dict[str, list[str]]) -> VentaEscrita:
    return VentaEscrita(
        *(_uno(campos, n) for n in ("canal", "unidades", "precio", "gastos", "fecha"))
    )


@_pantalla
def _previa_de_venta(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    la_compra = _la_compra(solicitud, _uuid(solicitud.path_params["id_texto"]))
    corrige = _la_venta(la_compra, _id(_uno(campos, "corrige")))
    revision = revisar_venta(
        _venta_escrita(campos),
        _por_vender(la_compra, corrige),
        la_compra.comprada,
        _hoy(solicitud),
    )
    return _responder(
        solicitud,
        "_compra_vista_previa.html",
        errores=_llenos(revision, campos),
        nombres=("canal", "unidades", "precio", "gastos", "fecha"),
        barra=_barra_de_venta(revision, la_compra, corrige),
    )


def _id_de_configuracion(solicitud: Request) -> int | None:
    configurador = solicitud.app.state.configurador
    if configurador is None:
        return None
    try:
        return configurador.activa(solicitud.app.state.reloj()).id  # type: ignore[no-any-return]
    except SinConfiguracion:
        return None


@_pantalla
def _vender(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = _usuario(solicitud)
    ficha = _uuid(_uno(campos, "ficha"))
    la_compra = _la_compra(solicitud, _uuid(solicitud.path_params["id_texto"]))
    destino = RedirectResponse(f"{_RUTA}/{la_compra.id}", status_code=303)
    if any(v.id == ficha for v in la_compra.ventas):
        return destino  # el mismo formulario, enviado otra vez
    id_configuracion = _id_de_configuracion(solicitud)
    if id_configuracion is None:
        return pagina_de_error(solicitud, 503, _SIN_CONFIGURACION)
    corrige = _la_venta(la_compra, _id(_uno(campos, "corrige")))
    escrita = _venta_escrita(campos)
    revision = revisar_venta(
        escrita, _por_vender(la_compra, corrige), la_compra.comprada, _hoy(solicitud)
    )
    if revision.errores:
        return _pintar(solicitud, la_compra, corrige, escrita, ficha, revision, 422)
    v = revision.valores
    venta = VentaNueva(
        id=ficha,
        compra=la_compra.id,
        canal=v["canal"],
        unidades=v["unidades"],
        precio=v["precio"],
        gastos=v["gastos"],
        vendida=v["fecha"],
        usuario=usuario,
        id_configuracion=id_configuracion,
    )
    try:
        solicitud.app.state.compras.vender(
            venta,
            solicitud.app.state.reloj(),
            corrige=None if corrige is None else corrige.id,
        )
    except (NoAlcanzan, NoEsta):
        # Otra pestaña guardó o quitó algo mientras tanto.
        return pagina_de_error(
            solicitud, 409, "La compra cambió mientras escribías. Ábrela de nuevo y revisa."
        )
    return destino


@_pantalla
def _quitar_compra(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = _usuario(solicitud)
    id_ = _uuid(solicitud.path_params["id_texto"])
    try:
        solicitud.app.state.compras.quitar_compra(id_, usuario, solicitud.app.state.reloj())
    except TieneVentas:
        return pagina_de_error(solicitud, 409, _CON_VENTAS)
    except NoEsta:
        return pagina_de_error(solicitud, 409, _YA_NO_ESTA)
    return RedirectResponse(_RUTA, status_code=303)


@_pantalla
def _quitar_venta(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = _usuario(solicitud)
    id_ = _uuid(solicitud.path_params["id_texto"])
    venta = _uuid(_uno(campos, "venta"))
    try:
        solicitud.app.state.compras.quitar_venta(id_, venta, usuario, solicitud.app.state.reloj())
    except NoEsta:
        return pagina_de_error(solicitud, 409, _YA_NO_ESTA)
    return RedirectResponse(f"{_RUTA}/{id_}", status_code=303)


@router.post(f"{_RUTA}/{{id_texto}}/venta/vista-previa")
async def enviar_previa_de_venta(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _previa_de_venta)


@router.post(f"{_RUTA}/{{id_texto}}/venta")
async def enviar_venta(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _vender)


@router.post(f"{_RUTA}/{{id_texto}}/quitar")
async def enviar_quitar_compra(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _quitar_compra)


@router.post(f"{_RUTA}/{{id_texto}}/quitar-venta")
async def enviar_quitar_venta(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _quitar_venta)
