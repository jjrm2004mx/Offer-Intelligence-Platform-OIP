"""Datos sintéticos de B1, B2, B5 y B7 para probar la lectura de la parte C (T38).

Guarda en un ``RepositorioMemoria`` (el de la parte B, sin correr el motor) producto,
publicación, observación de la oferta y ``RegistroEvaluacion`` con los números del REQ de los
escenarios B1, B2, B5 y B7 (``specs/tablero/spec.md``, C12). Comercio ``tienda-prueba`` y URLs de
``example.com``: ninguna prueba abre una URL ni consulta un comercio. Sin reloj; todo a instantes
explícitos.

Qué deja ``sembrar``, a ``AL`` = 2026-11-18T17:00:00Z:

- B1 (``NIVEL_ASIGNADO``, Muy recomendable, Amazon) y B2 (``NIVEL_ASIGNADO``, Vigilar, venta
  local; reevaluada desde ``B2_PREVIA``). B2 se guarda con ids menores que los de B1, para que el
  orden por omisión (nivel) se distinga del orden por id.
- B5 (``REVISION_MANUAL``, ``COINCIDENCIA NO CONFIRMADA``, nivel calculado Muy recomendable en
  Amazon, publicación sin marca ni modelo) y B7 (``SOLO_REFERENCIA``, descuento real 20.0 %).
- Después de ``AL``: ``B1_REEVALUADA`` (``SIN_NIVEL``, "ya no recomendada", reevalúa a B1) y
  ``POSTERIOR`` (otra publicación con ``NIVEL_ASIGNADO``). A ``AL`` no existen.
- Dos cargas: ``CARGA_1`` (jsonl, con dos rechazos, produjo B1) y ``CARGA_2`` (csv, sin rechazos).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from uuid import UUID

import test_t06_tester as t06
from oip.catalogos import (
    CalidadPrecio,
    Canal,
    Categoria,
    Confianza,
    EstadoCanal,
    Identificacion,
    Motivo,
    Nivel,
    Resultado,
    TipoRegistro,
)
from oip.evaluacion.contexto import (
    ContextoEvaluacion,
    EvaluacionCanal,
    ObservacionRegistrada,
    ObservacionUsada,
    Referencias,
)
from oip.persistencia.repositorios import (
    Carga,
    IdentificadorProducto,
    ObservacionNueva,
    Producto,
    Publicacion,
    RechazoCarga,
    ReporteCarga,
    Repositorio,
    RepositorioMemoria,
)

D = Decimal
HORA = dt.timedelta(hours=1)
MIN = dt.timedelta(minutes=1)
AL = dt.datetime(2026, 11, 18, 17, 0, tzinfo=dt.UTC)
SIERRA, TALADRO, SIN_CODIGO, REFERENCIA, FUTURO = (UUID(int=0x3800 + n) for n in range(1, 6))
CARGA_1, CARGA_2 = UUID(int=0x38C1), UUID(int=0x38C2)

#: Ids de las evaluaciones (``UUID(int=0x5000 + n)`` de ``test_t06_tester``).
B2_PREVIA = UUID(int=0x5000 + 1)
B2 = UUID(int=0x5000 + 2)
B1 = UUID(int=0x5000 + 3)
B5 = UUID(int=0x5000 + 4)
B7 = UUID(int=0x5000 + 5)
B1_REEVALUADA = UUID(int=0x5000 + 6)
POSTERIOR = UUID(int=0x5000 + 7)


@dataclasses.dataclass(frozen=True, slots=True)
class DatosLectura:
    repo: Repositorio
    config: object
    id_config: int
    al: dt.datetime


def _observar(
    repo,
    n: int,
    producto: UUID,
    publicacion: UUID,
    extraida: dt.datetime,
    *,
    precio: str,
    antes: str | None,
    titulo: str,
    modelo: str | None,
) -> UUID:
    url = f"https://tienda.example.com/p/t38-{publicacion.int:x}"
    nuevo = repo.leer_producto(producto) is None
    datos = {
        "productUrl": url,
        "title": titulo,
        "price": {"current": precio, "was": antes, "currency": "USD"},
    }
    if modelo is None:
        datos.update(brand=None, model=None)
    else:
        datos.update(brand="MarcaT", model=modelo)
    observacion = t06._obs(extraida.isoformat(), **datos)
    id_ = UUID(int=0x38000 + n)
    repo.guardar_observacion(
        ObservacionNueva(
            registrada=ObservacionRegistrada(observacion, id_, publicacion, producto),
            identificacion=(
                Identificacion.CONFIRMED if modelo is not None else Identificacion.UNCONFIRMED
            ),
            clave_idempotencia=f"t38|{id_.int}",
            origen="worker",
            recibida_en=t06.T0,
            producto=Producto(
                producto,
                t06.T0,
                "MarcaT" if modelo else None,
                modelo,
                categoria=Categoria.ELECTRONICS if producto == REFERENCIA else Categoria.TOOLS,
            )
            if nuevo
            else None,
            identificadores=(
                (IdentificadorProducto("brand_model", f"marcat|{modelo.lower()}"),)
                if modelo and nuevo
                else ()
            ),
            publicacion=Publicacion(publicacion, producto, t06.TIENDA_PRUEBA, url, t06.T0, "tp-02")
            if nuevo
            else None,
        )
    )
    return id_


def _canal_amazon_b1() -> EvaluacionCanal:
    return EvaluacionCanal(
        canal=Canal.AMAZON,
        estado=EstadoCanal.DISPONIBLE,
        precio_venta=D("119.00"),
        costo_venta=D("33.85"),
        margen_neto=D("53.90"),
        margen_neto_pct=D("172.48"),
        costo_devoluciones=D("4.17"),
        castigo=D("5.00"),
        margen_ajustado=D("44.73"),
        margen_ajustado_pct=D("143.1360"),
        unidades=3,
        dias_para_recuperar=37,
        rendimiento_mensual_pct=D("116.12903225806451612903225806"),
        nivel=Nivel.MUY_RECOMENDABLE,
        nivel_calculado=Nivel.MUY_RECOMENDABLE,
        ganancia_total=D("134.19"),
    )


def _canal_local_b1() -> EvaluacionCanal:
    return EvaluacionCanal(
        canal=Canal.LOCAL,
        estado=EstadoCanal.DISPONIBLE,
        precio_venta=D("91.04"),
        costo_venta=D("9.50"),
        margen_neto=D("50.29"),
        margen_neto_pct=D("160.928"),
        costo_devoluciones=D("0.00"),
        castigo=D("0.00"),
        margen_ajustado=D("50.29"),
        margen_ajustado_pct=D("160.928"),
        unidades=2,
        dias_para_recuperar=30,
        rendimiento_mensual_pct=D("160.928"),
        nivel=Nivel.MUY_RECOMENDABLE,
        nivel_calculado=Nivel.MUY_RECOMENDABLE,
        ganancia_total=D("100.58"),
        marcas=("SIN COMPARABLES LOCALES",),
    )


def _canal_amazon_b2() -> EvaluacionCanal:
    return EvaluacionCanal(
        canal=Canal.AMAZON,
        estado=EstadoCanal.DISPONIBLE,
        precio_venta=D("149.00"),
        costo_venta=D("36.35"),
        margen_neto=D("27.53"),
        margen_neto_pct=D("32.34"),
        costo_devoluciones=D("5.22"),
        castigo=D("5.00"),
        margen_ajustado=D("17.31"),
        margen_ajustado_pct=D("20.33"),
        unidades=3,
        dias_para_recuperar=37,
        rendimiento_mensual_pct=D("16.5"),
        ganancia_total=D("51.93"),
    )


def _canal_local_b2() -> EvaluacionCanal:
    return EvaluacionCanal(
        canal=Canal.LOCAL,
        estado=EstadoCanal.DISPONIBLE,
        precio_venta=D("116.10"),
        costo_venta=D("9.50"),
        margen_neto=D("21.48"),
        margen_neto_pct=D("25.23"),
        costo_devoluciones=D("0.00"),
        castigo=D("0.00"),
        margen_ajustado=D("21.48"),
        margen_ajustado_pct=D("25.23"),
        unidades=2,
        dias_para_recuperar=30,
        rendimiento_mensual_pct=D("25.23"),
        nivel=Nivel.VIGILAR,
        nivel_calculado=Nivel.VIGILAR,
        ganancia_total=D("42.96"),
    )


def _registro(
    n: int,
    momento: dt.datetime,
    id_config: int,
    config,
    *,
    producto: UUID,
    oferta: UUID,
    resultado: Resultado,
    canales: tuple[EvaluacionCanal, ...],
    anterior: UUID | None = None,
    carga: UUID | None = None,
    **cambios,
) -> UUID:
    id_ = UUID(int=0x5000 + n)
    contexto = dataclasses.replace(
        t06._contexto(id_, momento, id_config),
        id_evaluacion_anterior=anterior,
        id_carga=carga,
    )
    base = {
        "id_publicacion": UUID(int=0x3900 + (producto.int - 0x3800)),
        "id_producto": producto,
        "id_observacion_oferta": oferta,
        "resultado": resultado,
        "canales": canales,
        "id_evaluacion_anterior": anterior,
        "id_carga": carga,
        "observaciones_usadas": (ObservacionUsada(oferta, momento - HORA),),
        "entrada": contexto,
    }
    base.update(cambios)
    return t06._registro(n, momento, id_config, **base)


def sembrar(repo: Repositorio | None = None) -> DatosLectura:
    """Guarda B1, B2, B5, B7, lo posterior a ``AL`` y las dos cargas."""
    repo = RepositorioMemoria() if repo is None else repo
    config = t06.CONFIG
    id_config = t06._config(repo, t06.T0 - dt.timedelta(days=2))
    antes = AL - 2 * HORA

    # Cargas: una con dos rechazos que produjo a B1 y otra sin rechazos.
    repo.iniciar_carga(
        Carga(CARGA_1, "t38-uno.jsonl", t06._h(1), "jsonl", AL - 5 * HORA, id_config)
    )
    repo.guardar_rechazo_carga(
        RechazoCarga(CARGA_1, 3, "PRECIO INVÁLIDO", TipoRegistro.OBSERVATION, "price")
    )
    repo.guardar_rechazo_carga(
        RechazoCarga(
            CARGA_1, 5, "CAMPO OBLIGATORIO FALTANTE (exchangeRate)", TipoRegistro.LOCAL_ESTIMATE
        )
    )
    repo.terminar_carga(
        CARGA_1,
        ReporteCarga(
            AL - 4 * HORA,
            cargados=1,
            rechazados=2,
            duplicados=0,
            rechazados_por_motivo={
                "PRECIO INVÁLIDO": 1,
                "CAMPO OBLIGATORIO FALTANTE (exchangeRate)": 1,
            },
        ),
    )
    repo.iniciar_carga(
        Carga(CARGA_2, "t38-dos.csv", t06._h(2), "csv", AL - 3 * HORA, id_config, TipoRegistro.MSRP)
    )
    repo.terminar_carga(CARGA_2, ReporteCarga(AL - 2 * HORA, 4, 0, 1, {}))

    # B2 (con una evaluación previa sin nivel) y B1.
    o_taladro = _observar(
        repo,
        1,
        TALADRO,
        UUID(int=0x3902),
        antes,
        precio="79.00",
        antes="199.00",
        titulo="Taladro sintético",
        modelo="T-38B",
    )
    o_sierra = _observar(
        repo,
        2,
        SIERRA,
        UUID(int=0x3901),
        antes,
        precio="29.00",
        antes="129.00",
        titulo="Sierra circular sintética",
        modelo="T-38A",
    )
    o_sin_codigo = _observar(
        repo,
        3,
        SIN_CODIGO,
        UUID(int=0x3903),
        antes,
        precio="29.00",
        antes="129.00",
        titulo="Sierra circular sin código",
        modelo=None,
    )
    o_referencia = _observar(
        repo,
        4,
        REFERENCIA,
        UUID(int=0x3904),
        antes,
        precio="80.00",
        antes=None,
        titulo="Lijadora de referencia",
        modelo="T-38D",
    )
    o_futuro = _observar(
        repo,
        5,
        FUTURO,
        UUID(int=0x3905),
        AL + HORA,
        precio="40.00",
        antes=None,
        titulo="Esmeriladora futura",
        modelo="T-38E",
    )
    o_sierra_2 = _observar(
        repo,
        6,
        SIERRA,
        UUID(int=0x3901),
        AL + HORA,
        precio="60.00",
        antes="129.00",
        titulo="Sierra circular sintética",
        modelo="T-38A",
    )

    referencias_b1 = Referencias(
        precio_habitual=D("119"),
        fuente_precio_habitual="historial_propio",
        precio_mercado_hoy=D("119"),
        minimo_60_dias_amazon=D("109"),
        precio_venta_amazon=D("119"),
    )
    amazon_b2 = _canal_amazon_b2()
    local_b2 = _canal_local_b2()
    guardar = repo.guardar_evaluacion

    guardar(  # B2 antes de reevaluarse: sin nivel
        _registro(
            1,
            antes + 15 * MIN,
            id_config,
            config,
            producto=TALADRO,
            oferta=o_taladro,
            resultado=Resultado.SIN_NIVEL,
            canales=(
                dataclasses.replace(amazon_b2, ganancia_total=None, rendimiento_mensual_pct=None),
                dataclasses.replace(local_b2, nivel=None, nivel_calculado=None),
            ),
            nivel_aviso=None,
            canal_aviso=None,
            canal_elegido=Canal.LOCAL,
            calidad_precio=CalidadPrecio.BUENA_OFERTA,
            descuento_real=D("47.0"),
        )
    )
    guardar(
        _registro(
            2,
            antes + 30 * MIN,
            id_config,
            config,
            producto=TALADRO,
            oferta=o_taladro,
            resultado=Resultado.NIVEL_ASIGNADO,
            canales=(amazon_b2, local_b2),
            anterior=B2_PREVIA,
            nivel_aviso=Nivel.VIGILAR,
            canal_aviso=Canal.LOCAL,
            canal_elegido=Canal.LOCAL,
            calidad_precio=CalidadPrecio.BUENA_OFERTA,
            descuento_anunciado=D("60.3"),
            descuento_real=D("47.0"),
            costo_compra=D("85.12"),
            referencias=Referencias(
                precio_habitual=D("149"),
                fuente_precio_habitual="historial_propio",
                precio_mercado_hoy=D("149"),
                minimo_60_dias_amazon=D("139"),
                precio_venta_amazon=D("149"),
            ),
            marcas=(),
        )
    )
    guardar(
        _registro(
            3,
            antes + 45 * MIN,
            id_config,
            config,
            producto=SIERRA,
            oferta=o_sierra,
            resultado=Resultado.NIVEL_ASIGNADO,
            carga=CARGA_1,
            canales=(_canal_amazon_b1(), _canal_local_b1()),
            nivel_aviso=Nivel.MUY_RECOMENDABLE,
            canal_aviso=Canal.AMAZON,
            canal_elegido=Canal.AMAZON,
            calidad_precio=CalidadPrecio.BUENA_OFERTA,
            descuento_anunciado=D("77.5"),
            descuento_real=D("75.63025210084033613445378151"),
            costo_compra=D("31.25"),
            referencias=referencias_b1,
            marcas=("DESCUENTO ANUNCIADO NO COMPROBADO",),
        )
    )
    # B5: los datos de B1, pero sin código ni modelo: revisión manual, sin aviso.
    guardar(
        _registro(
            4,
            antes + HORA,
            id_config,
            config,
            producto=SIN_CODIGO,
            oferta=o_sin_codigo,
            resultado=Resultado.REVISION_MANUAL,
            canales=(
                dataclasses.replace(_canal_amazon_b1(), nivel=None),
                dataclasses.replace(_canal_local_b1(), nivel=None),
            ),
            motivos=(Motivo.COINCIDENCIA_NO_CONFIRMADA,),
            motivo_principal=Motivo.COINCIDENCIA_NO_CONFIRMADA,
            nivel_aviso=None,
            canal_aviso=None,
            canal_elegido=None,
            identificacion=Identificacion.UNCONFIRMED,
            calidad_precio=CalidadPrecio.BUENA_OFERTA,
            confianza=Confianza.ALTA,
            descuento_real=D("75.63025210084033613445378151"),
            costo_compra=D("31.25"),
            referencias=referencias_b1,
            marcas=("DESCUENTO ANUNCIADO NO COMPROBADO",),
        )
    )
    guardar(
        _registro(
            5,
            antes + HORA,
            id_config,
            config,
            producto=REFERENCIA,
            oferta=o_referencia,
            resultado=Resultado.SOLO_REFERENCIA,
            canales=(),
            motivos=(Motivo.SOLO_REFERENCIA,),
            motivo_principal=Motivo.SOLO_REFERENCIA,
            nivel_aviso=None,
            canal_aviso=None,
            canal_elegido=None,
            descuento_real=D("20.0"),
            costo_compra=None,
            calidad_precio=None,
            marcas=(),
            referencias=Referencias(
                precio_habitual=D("100"), fuente_precio_habitual="historial_propio"
            ),
        )
    )
    # Después de AL: la reevaluación de B1 (pierde el nivel) y otra oportunidad.
    guardar(
        _registro(
            6,
            AL + 2 * HORA,
            id_config,
            config,
            producto=SIERRA,
            oferta=o_sierra_2,
            resultado=Resultado.SIN_NIVEL,
            anterior=B1,
            ya_no_recomendado=True,
            canales=(
                dataclasses.replace(_canal_amazon_b1(), nivel=None, nivel_calculado=None),
                dataclasses.replace(_canal_local_b1(), nivel=None, nivel_calculado=None),
            ),
            nivel_aviso=None,
            canal_aviso=None,
            canal_elegido=Canal.AMAZON,
            calidad_precio=CalidadPrecio.BUENA_OFERTA,
            marcas=(),
        )
    )
    guardar(
        _registro(
            7,
            AL + 3 * HORA,
            id_config,
            config,
            producto=FUTURO,
            oferta=o_futuro,
            resultado=Resultado.NIVEL_ASIGNADO,
            canales=(_canal_amazon_b1(), _canal_local_b1()),
            nivel_aviso=Nivel.MUY_RECOMENDABLE,
            canal_aviso=Canal.AMAZON,
            canal_elegido=Canal.AMAZON,
            marcas=(),
        )
    )
    return DatosLectura(repo=repo, config=config, id_config=id_config, al=AL)


__all__ = [
    "AL",
    "B1",
    "B1_REEVALUADA",
    "B2",
    "B2_PREVIA",
    "B5",
    "B7",
    "CARGA_1",
    "CARGA_2",
    "POSTERIOR",
    "DatosLectura",
    "ContextoEvaluacion",
    "sembrar",
]
