"""Pantalla Oportunidades (CMP-38; design.md §10): vigentes, historial, solo referencia y los
"ya no recomendados"."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import CalidadPrecio, Canal, Categoria, Confianza, Motivo, Nivel, Resultado
from oip.lectura import textos
from oip.lectura.columnas import iso_utc
from oip.lectura.filtros import (
    CLAVES_EVALUACIONES,
    ORDEN_EVALUACIONES,
    FiltroEvaluaciones,
    Orden,
)
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.web.api import _P_EVALUACIONES
from oip.web.busqueda import buscar
from oip.web.vistas._comun import (
    _consultas,
    _es_fragmento,
    _fecha_de_formulario,
    _Formulario,
    _pantalla,
    _responder,
    _url,
    enlace_seguro,
)

router = APIRouter()

_RUTA_OPORTUNIDADES = "/oportunidades"
_RUTA_API_EVALUACIONES = "/api/v1/evaluaciones"
_P_PANTALLA = _P_EVALUACIONES - {"formato"}
_VACIO_OTRA_PESTANA = "Sin resultados con estos filtros"

# Parámetro de la pantalla -> campo del filtro, de los que admiten varios valores.
_MULTIPLES = (
    ("resultado", "resultados"),
    ("nivel", "niveles"),
    ("canal", "canales"),
    ("comercio", "comercios"),
    ("categoria", "categorias"),
    ("calidad", "calidades"),
    ("confianza", "confianzas"),
    ("motivo", "motivos"),
)
_ORDENES = (
    ("nivel,-rendimiento", "Nivel y rendimiento"),
    ("-ganancia", "Ganancia total"),
    ("-margen_pct", "Margen ajustado %"),
    ("-descuento", "Descuento real"),
    ("-evaluada", "Más reciente"),
)


@dataclass(frozen=True)
class _Solicitud:
    """Lo que pide la pantalla Oportunidades, ya validado."""

    filtro: FiltroEvaluaciones
    orden: Orden
    pagina: PedidoDePagina
    al: datetime
    pares: dict[str, list[str]]


def _leer_solicitud(solicitud: Request) -> _Solicitud:
    p = _Formulario(solicitud, _P_PANTALLA)
    zona = solicitud.app.state.zona
    vista = p.uno("vista") or "vigentes"
    resultados = p.varios("resultado") or FiltroEvaluaciones.oportunidades().resultados
    desde = p.instante("desde", zona, fin=False)
    hasta = p.instante("hasta", zona, fin=True)
    filtro = FiltroEvaluaciones(
        vista=vista,  # type: ignore[arg-type]
        resultados=resultados,
        niveles=p.varios("nivel"),
        canales=p.varios("canal"),
        comercios=p.varios("comercio"),
        categorias=p.varios("categoria"),
        calidades=p.varios("calidad"),
        confianzas=p.varios("confianza"),
        motivos=p.varios("motivo"),
        desde=desde,
        hasta=hasta,
        ya_no_recomendada=p.booleano("ya_no_recomendada"),
    )
    orden = p.orden(ORDEN_EVALUACIONES, CLAVES_EVALUACIONES)
    pagina = p.pagina(solicitud)
    al = p.al(solicitud)
    pares: dict[str, list[str]] = {"vista": [filtro.vista]}
    for parametro, campo in _MULTIPLES:
        valores = getattr(filtro, campo)
        if valores:
            pares[parametro] = sorted(valores)
    for nombre in ("desde", "hasta", "ya_no_recomendada", "limite"):
        crudo = p.uno(nombre)
        if crudo is not None:
            pares[nombre] = [crudo]
    pares["orden"] = [orden.texto]
    return _Solicitud(filtro, orden, pagina, al, pares)


# Columnas de la pantalla (DEC-356): las de la maqueta aprobada más el viaje y el aviso
# (CTR-19). El CSV sigue con todas las de CTR-10 (``COLUMNAS_EVALUACIONES``).
COLUMNAS_PANTALLA: tuple[tuple[str, str, bool], ...] = (
    ("producto", "Producto", False),
    ("comercio", "Comercio · suc.", False),
    ("precio", "Precio", True),
    ("descuento_real", "Desc. real", True),
    ("canal", "Canal", False),
    ("margen_ajustado", "Margen aj.", True),
    ("rendimiento", "Rinde/mes", True),
    ("unidades", "U.", True),
    ("nivel", "Nivel", False),
    ("calidad", "Calidad", False),
    ("confianza", "Conf.", False),
    ("observada", "Hace", False),
    ("viaje", "Viaje", False),
    ("aviso", "Aviso", False),
)
# Clave de orden -> columna de la pantalla que lleva ``aria-sort``.
_COLUMNA_DE_ORDEN_PANTALLA = {
    "nivel": "nivel",
    "rendimiento": "rendimiento",
    "descuento": "descuento_real",
    "observada": "observada",
}


@dataclass(frozen=True)
class _FilaPantalla:
    """Una evaluación tal como la pinta Oportunidades: la fila y el canal del nivel (el del
    aviso; sin aviso, el elegido), cuyas cifras van en Margen aj., Rinde/mes y U."""

    f: Any
    canal: Any
    elegido_distinto: Any
    enlace_comercio: str | None
    enlace_amazon: str | None
    buscar: str | None = None


def _fila_pantalla(fila: Any) -> _FilaPantalla:
    codigo = fila.canal_del_nivel or fila.canal_elegido
    canal = None
    if codigo is not None:
        canal = fila.amazon if codigo.codigo == Canal.AMAZON.value else fila.local
    elegido = fila.canal_elegido
    distinto = (
        elegido
        if elegido is not None and codigo is not None and elegido.codigo != codigo.codigo
        else None
    )
    return _FilaPantalla(
        fila,
        canal,
        distinto,
        enlace_seguro(fila.enlace_comercio),
        enlace_seguro(getattr(fila, "enlace_amazon", None)),
        buscar(getattr(fila, "gtin", None), fila.producto),
    )


def _tabla_evaluaciones(
    filas: tuple[Any, ...], orden: Orden, vacio: str, siguiente: str | None = None
) -> dict[str, Any]:
    clave, descendente = orden.claves[0]
    ordenada = _COLUMNA_DE_ORDEN_PANTALLA.get(clave)
    sentido = "descending" if descendente else "ascending"
    return {
        "titulos": [
            {
                "clave": c,
                "encabezado": encabezado,
                "num": num,
                "aria_sort": sentido if c == ordenada else None,
            }
            for c, encabezado, num in COLUMNAS_PANTALLA
        ],
        "filas": [_fila_pantalla(f) for f in filas],
        "vacio": vacio,
        "siguiente": siguiente,
    }


def _opciones(consultas: Any, filtro: FiltroEvaluaciones) -> list[dict[str, Any]]:
    def grupo(parametro: str, titulo: str, opciones: Any, marcados: frozenset[str]) -> dict:
        return {
            "parametro": parametro,
            "titulo": titulo,
            "opciones": [
                {"valor": valor, "texto": texto, "marcada": valor in marcados}
                for valor, texto in opciones
            ],
        }

    def de_enum(enum: Any) -> list[tuple[str, str]]:
        return [(m.value, textos.etiqueta(m)) for m in enum]

    return [
        grupo("resultado", "Resultado", de_enum(Resultado), filtro.resultados),
        grupo("nivel", "Nivel", de_enum(Nivel), filtro.niveles),
        grupo("canal", "Canal elegido", de_enum(Canal), filtro.canales),
        grupo(
            "comercio",
            "Comercio",
            [(c.codigo, c.texto) for c in consultas.comercios()],
            filtro.comercios,
        ),
        grupo("categoria", "Categoría", de_enum(Categoria), filtro.categorias),
        grupo("calidad", "Calidad del precio", de_enum(CalidadPrecio), filtro.calidades),
        grupo("confianza", "Confianza", de_enum(Confianza), filtro.confianzas),
        grupo("motivo", "Motivo", de_enum(Motivo), filtro.motivos),
    ]


@router.get("/", include_in_schema=False)
@router.get(_RUTA_OPORTUNIDADES, include_in_schema=False)
@_pantalla
def oportunidades(solicitud: Request) -> Response:
    pedido = _leer_solicitud(solicitud)
    filtro, orden, pares = pedido.filtro, pedido.orden, pedido.pares
    consultas = _consultas(solicitud)
    pagina = consultas.evaluaciones(filtro, orden, pedido.pagina, pedido.al)
    al = iso_utc(pagina.al)
    es_oportunidades = filtro.resultados == FiltroEvaluaciones.oportunidades().resultados
    es_referencia = filtro.resultados == frozenset({Resultado.SOLO_REFERENCIA.value})
    vacio = textos.ESTADO_VACIO_OPORTUNIDADES if es_oportunidades else _VACIO_OTRA_PESTANA
    siguiente = (
        _url(_RUTA_OPORTUNIDADES, pares, al=al, despues_de=pagina.siguiente)
        if pagina.siguiente
        else None
    )
    principal = _tabla_evaluaciones(pagina.filas, orden, vacio, siguiente)
    ya_no = None
    en_espera: tuple[Any, ...] = ()
    no_entregados: tuple[Any, ...] = ()
    if es_oportunidades and filtro.vista == "vigentes":
        abiertas = consultas.evaluaciones(
            FiltroEvaluaciones(
                vista="vigentes",
                ya_no_recomendada=True,
                comercios=filtro.comercios,
                categorias=filtro.categorias,
            ),
            ORDEN_EVALUACIONES,
            PedidoDePagina(pedido.pagina.limite, None),
            pedido.al,
        )
        if abiertas.filas:
            ya_no = _tabla_evaluaciones(abiertas.filas, ORDEN_EVALUACIONES, "")
        # Bloques "En espera" y "Aviso no entregado" (T60; CTR-19): solo en las vigentes.
        en_espera = consultas.viajes(pedido.al).en_espera
        no_entregados = consultas.avisos_no_entregados(pedido.al)

    def enlace(**cambios: str) -> str:
        return _url(_RUTA_OPORTUNIDADES, {**pares, **{k: [v] for k, v in cambios.items()}}, al=al)

    pestanas = [
        {
            "texto": textos.TITULOS["oportunidades"],
            "href": enlace(resultado=Resultado.NIVEL_ASIGNADO.value),
            "activa": es_oportunidades,
        },
        {
            "texto": "Solo referencia",
            "href": enlace(resultado=Resultado.SOLO_REFERENCIA.value),
            "activa": es_referencia,
        },
    ]
    vistas = [
        {
            "texto": "Vigentes",
            "href": enlace(vista="vigentes"),
            "activa": filtro.vista == "vigentes",
        },
        {
            "texto": "Historial",
            "href": enlace(vista="historial"),
            "activa": filtro.vista == "historial",
        },
    ]
    contexto: dict[str, Any] = {
        "pestanas": pestanas,
        "vistas": vistas,
        "exportar": _url(_RUTA_API_EVALUACIONES, pares, al=al, formato="csv"),
        "principal": principal,
        "ya_no": ya_no,
        # El bloque "Ya no recomendadas" sale aunque esté vacío, solo donde se consulta.
        "mostrar_ya_no": es_oportunidades and filtro.vista == "vigentes",
        "en_espera": en_espera,
        "no_entregados": no_entregados,
        "no_se_pudo_confirmar": textos.NO_SE_PUDO_CONFIRMAR,
    }
    if _es_fragmento(solicitud):
        respuesta = _responder(solicitud, "_resultados.html", **contexto)
    else:
        resumen = consultas.resumen(pedido.al)
        respuesta = _responder(
            solicitud,
            "oportunidades.html",
            activa="oportunidades",
            al=al,
            resumen=resumen,
            vista=filtro.vista,
            grupos=_opciones(consultas, filtro),
            ordenes=[
                {"valor": valor, "texto": texto, "elegida": valor == orden.texto}
                for valor, texto in _ORDENES
            ],
            desde=_fecha_de_formulario(pares, "desde"),
            hasta=_fecha_de_formulario(pares, "hasta"),
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta
