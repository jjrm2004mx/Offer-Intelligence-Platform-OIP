"""Pantalla Oportunidades (CMP-38; design.md §10): vigentes, historial, las que no convienen y las
"ya no recomendadas"."""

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
from oip.lectura.formato import Codigo
from oip.web.api import _P_EVALUACIONES
from oip.web.busqueda import Busqueda, atajos
from oip.web.vistas._comun import (
    _consultas,
    _de_enum,
    _elegidos,
    _es_fragmento,
    _fecha_de_formulario,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _titulos_de,
    _url,
    enlace_seguro,
)
from oip.web.vistas._motivos import EN_CONTRA, por_que_no

router = APIRouter()

_RUTA_OPORTUNIDADES = "/oportunidades"
_RUTA_API_EVALUACIONES = "/api/v1/evaluaciones"
_P_PANTALLA = _P_EVALUACIONES - {"formato"}
_VACIO_OTRA_PESTANA = "Sin resultados con estos filtros"
# Parámetros que siempre van en la URL y no filtran la lista por omisión.
_SIN_FILTRAR = frozenset({"vista", "orden", "limite", "resultado"})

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


# Columnas de la pantalla (DEC-356, DEC-360): lo que hace falta para decidir, en grupos. El
# producto lleva su comercio; el precio, el de antes; la ganancia, su porcentaje; el total, las
# unidades y el canal; el nivel, la calidad del precio; la confianza, la antigüedad del dato. El
# CSV sigue con todas las de CTR-10 (``COLUMNAS_EVALUACIONES``).
COLUMNAS_PANTALLA: tuple[tuple[str, str, bool], ...] = (
    ("producto", "Producto", False),
    ("precio", "Precio", True),
    ("descuento_real", "Desc. real", True),
    ("margen_ajustado", "Ganas por unidad", True),
    ("ganancia_total", "En total", True),
    ("rendimiento", "Rinde/mes", True),
    ("nivel", "Nivel", False),
    ("confianza", "Confianza", False),
    ("viaje", "Viaje y aviso", False),
)
# Clave de orden -> columna de la pantalla que lleva ``aria-sort``.
_COLUMNA_DE_ORDEN_PANTALLA = {
    "nivel": "nivel",
    "rendimiento": "rendimiento",
    "descuento": "descuento_real",
    "ganancia": "ganancia_total",
    "margen_pct": "margen_ajustado",
    "observada": "confianza",
}


@dataclass(frozen=True)
class _FilaPantalla:
    """Una evaluación tal como la pinta Oportunidades: la fila y el canal del nivel (el del
    aviso; sin aviso, el elegido), cuyas cifras van en Ganas por unidad, En total y Rinde/mes."""

    f: Any
    canal: Any
    elegido_distinto: Any
    enlace_comercio: str | None
    enlace_amazon: str | None
    atajos: tuple[Busqueda, ...] = ()


def _fila_pantalla(fila: Any, dominio_amazon: str | None) -> _FilaPantalla:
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
    enlace_amazon = enlace_seguro(getattr(fila, "enlace_amazon", None))
    return _FilaPantalla(
        fila,
        canal,
        distinto,
        enlace_seguro(fila.enlace_comercio),
        enlace_amazon,
        # Con su página de Amazon ya enlazada, no se busca ahí: serían dos "Amazon" (DEC-390).
        atajos(
            getattr(fila, "gtin", None),
            fila.producto,
            None if enlace_amazon else dominio_amazon,
        ),
    )


def _tabla_evaluaciones(
    filas: tuple[Any, ...],
    orden: Orden,
    vacio: str,
    dominio_amazon: str | None,
    siguiente: str | None = None,
) -> dict[str, Any]:
    return {
        "titulos": _titulos_de(COLUMNAS_PANTALLA, orden, _COLUMNA_DE_ORDEN_PANTALLA),
        "filas": [_fila_pantalla(f, dominio_amazon) for f in filas],
        "vacio": vacio,
        "siguiente": siguiente,
    }


def _grupos(consultas: Any, filtro: FiltroEvaluaciones) -> list[dict[str, Any]]:
    comercios = [(c.codigo, c.texto) for c in consultas.comercios()]
    return [
        _grupo_de_chips("nivel", "Nivel", _de_enum(Nivel), filtro.niveles),
        _grupo_de_chips("comercio", "Comercio", comercios, filtro.comercios),
        _grupo_de_chips("categoria", "Categoría", _de_enum(Categoria), filtro.categorias),
        _grupo_de_chips("canal", "Canal", _de_enum(Canal), filtro.canales),
        _grupo_de_chips("calidad", "Calidad del precio", _de_enum(CalidadPrecio), filtro.calidades),
        _grupo_de_chips("confianza", "Confianza", _de_enum(Confianza), filtro.confianzas),
        _grupo_de_chips("motivo", "Motivo", _de_enum(Motivo), filtro.motivos),
        {
            **_grupo_de_chips("resultado", "Resultado", _de_enum(Resultado), filtro.resultados),
            # Lo que se ve sin elegir nada: el botón no se pinta como filtro en uso.
            "omision": Resultado.NIVEL_ASIGNADO.value,
        },
    ]


def _pestanas(pedido: _Solicitud, resumen: Any, no_convienen: int, al: str) -> list[dict[str, Any]]:
    """Todas, cada nivel y No convienen. Las cuentas son de las vigentes: solo salen ahí y sin otro
    filtro, que es cuando coinciden con lo que muestra cada pestaña."""
    filtro, pares = pedido.filtro, pedido.pares
    abiertas = filtro.resultados == FiltroEvaluaciones.oportunidades().resultados
    base = {k: v for k, v in pares.items() if k not in ("nivel", "resultado")}
    solo_abiertas = {**base, "resultado": [Resultado.NIVEL_ASIGNADO.value]}
    cuenta = filtro.vista == "vigentes" and not base.keys() - {"vista", "orden", "limite"}

    def pestana(texto: str, destino: dict[str, list[str]], activa: bool, n: int | None) -> dict:
        return {
            "texto": texto,
            "href": _url(_RUTA_OPORTUNIDADES, destino, al=al),
            "activa": activa,
            "cuenta": n if cuenta else None,
        }

    por_nivel = resumen.por_nivel or tuple((Codigo.de(n), None) for n in Nivel)
    return [
        pestana("Todas", solo_abiertas, abiertas and not filtro.niveles, resumen.abiertas),
        *(
            pestana(
                nivel.texto,
                {**solo_abiertas, "nivel": [nivel.codigo]},
                abiertas and filtro.niveles == {nivel.codigo},
                n,
            )
            for nivel, n in por_nivel
        ),
        pestana(
            "No convienen",
            {**base, "resultado": EN_CONTRA},
            bool(filtro.resultados) and filtro.resultados <= set(EN_CONTRA),
            no_convienen,
        ),
    ]


@router.get(_RUTA_OPORTUNIDADES, include_in_schema=False)
@_pantalla
def oportunidades(solicitud: Request) -> Response:
    pedido = _leer_solicitud(solicitud)
    filtro, orden, pares = pedido.filtro, pedido.orden, pedido.pares
    consultas = _consultas(solicitud)
    pagina = consultas.evaluaciones(filtro, orden, pedido.pagina, pedido.al)
    al = iso_utc(pagina.al)
    es_oportunidades = filtro.resultados == FiltroEvaluaciones.oportunidades().resultados
    vacio = textos.ESTADO_VACIO_OPORTUNIDADES if es_oportunidades else _VACIO_OTRA_PESTANA
    siguiente = (
        _url(_RUTA_OPORTUNIDADES, pares, al=al, despues_de=pagina.siguiente)
        if pagina.siguiente
        else None
    )
    dominio_amazon = solicitud.app.state.dominio_amazon
    principal = _tabla_evaluaciones(pagina.filas, orden, vacio, dominio_amazon, siguiente)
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
            ya_no = _tabla_evaluaciones(abiertas.filas, ORDEN_EVALUACIONES, "", dominio_amazon)
        # Bloques "En espera" y "Aviso no entregado" (T60; CTR-19): solo en las vigentes.
        en_espera = consultas.viajes(pedido.al).en_espera
        no_entregados = consultas.avisos_no_entregados(pedido.al)

    resumen = consultas.resumen(pedido.al)
    no_convienen = consultas.no_convienen(pedido.al)
    sin_abiertas = es_oportunidades and not (pares.keys() - _SIN_FILTRAR)
    grupos = _grupos(consultas, filtro)
    vistas = [
        {
            "texto": texto,
            "href": _url(_RUTA_OPORTUNIDADES, {**pares, "vista": [vista]}, al=al),
            "activa": filtro.vista == vista,
        }
        for vista, texto in (("vigentes", "Vigentes"), ("historial", "Historial"))
    ]
    # La pestaña ya dice cuáles se ven: solo se listan los demás filtros en uso.
    con_pestana = es_oportunidades or filtro.resultados == set(EN_CONTRA)
    contexto: dict[str, Any] = {
        "fragmento": _es_fragmento(solicitud),
        "ultimo_dato": resumen.ultimo_dato,
        "pestanas": _pestanas(pedido, resumen, no_convienen.total, al),
        "vistas": vistas,
        "elegidos": _elegidos(
            _RUTA_OPORTUNIDADES,
            pares,
            [g for g in grupos if not (con_pestana and g["parametro"] == "resultado")],
            (("desde", "Desde {}"), ("hasta", "Hasta {}")),
            al=al,
        ),
        "limpiar": _url(_RUTA_OPORTUNIDADES, {"vista": pares["vista"]}, al=al),
        "actualizar": _url(_RUTA_OPORTUNIDADES, pares),
        "exportar": _url(_RUTA_API_EVALUACIONES, pares, al=al, formato="csv"),
        "principal": principal,
        "ya_no": ya_no,
        # El bloque "Ya no recomendadas" sale aunque esté vacío, solo donde se consulta.
        "mostrar_ya_no": es_oportunidades and filtro.vista == "vigentes",
        "sin_abiertas": sin_abiertas,
        # Sin ninguna abierta, por qué no convienen las que hay.
        "por_que_no": por_que_no(no_convienen)
        if sin_abiertas and filtro.vista == "vigentes" and not pagina.filas
        else None,
        "en_espera": en_espera,
        "no_entregados": no_entregados,
        "no_se_pudo_confirmar": textos.NO_SE_PUDO_CONFIRMAR,
    }
    if contexto["fragmento"]:
        respuesta = _responder(solicitud, "_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "oportunidades.html",
            activa="oportunidades",
            al=al,
            resumen=resumen,
            vista=filtro.vista,
            grupos=grupos,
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
