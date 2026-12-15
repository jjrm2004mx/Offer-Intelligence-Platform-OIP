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
- Registros de Jesús (T53), en ``CARGA_2``: las visitas de C9 en ``TIENDA_C9`` (``tp-cv``, en
  PAR-03 con distancia en ``CONFIG_V2``: no encontrado, no encontrado, encontrado, encontrado y
  una llamada) y de C14 (a) en ``TIENDA_C14`` (``tp-02``, fuera de PAR-03: encontrado, precio
  distinto, encontrado, precio distinto); los resultados reales ``VENTA_SIERRA`` (C10: la sierra
  de B1 vendida por venta local con canal recomendado Amazon) y ``VENTA_TALADRO`` (B2, venta
  local como se recomendó). Después de ``AL``: un tercer encontrado en ``TIENDA_C9``, un no
  encontrado en ``TIENDA_C14`` capturado después aunque visitado antes y ``VENTA_POSTERIOR``.

``sembrar_avisos`` (T60) agrega, en un ``RepositorioAvisos``, lo que el servicio de avisos
habría guardado (TAB-13 a TAB-16 y TAB-19), a ``AL``:

- ``VIAJE_1`` (``IR``, Zona 1, $55.00 de costo y $79.19 de ganancia, como C1) con B1, Media y
  "no se pudo confirmar"; B2 ``EN_ESPERA`` hasta ``AL + 2 días − 2 h``; un estado viejo de
  ``B2_PREVIA`` (ya no vigente: no debe salir) y, después de ``AL``, ``VIAJE_2`` con
  ``POSTERIOR`` (llamar).
- ``AVISO_C11``: el inmediato de B1 no entregado tras sus reintentos (C11); ``AVISO_C15D``: un
  agrupado no entregado con dos oportunidades acumuladas que hacen de R11 y R12 de C15 (d) (B5 y
  B7 prestadas: la lectura no revisa el motivo de una decisión); ``AVISO_TIENDA`` entregado (de
  precios distintos de ``TIENDA_C14``) y ``AVISO_TARDE``, que a ``AL`` sigue por entregar y
  queda no entregado después. B2 lleva la decisión ``EN_ESPERA`` sin mensaje.
- Avisos de tienda: precios distintos de ``TIENDA_C14`` (abierto), sin distancia de
  ``TIENDA_SIN_DISTANCIA`` (abierto, C14 b), uno de ``TIENDA_C9`` ya limpiado y otro que se
  levanta después de ``AL``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from uuid import UUID

import test_t06_tester as t06
import test_t49_configuracion_v2 as t49
from config_tienda_prueba import SUCURSAL_PRUEBA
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
from oip.configuracion import cargar_configuracion_texto
from oip.entradas.capturas import leer_captura
from oip.evaluacion.contexto import (
    ContextoEvaluacion,
    EvaluacionCanal,
    ObservacionRegistrada,
    ObservacionUsada,
    Referencias,
)
from oip.persistencia.repositorios import (
    CapturaNueva,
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

#: Viajes y avisos (T60).
VIAJE_1, VIAJE_2 = UUID(int=0x6001), UUID(int=0x6002)
AVISO_C11, AVISO_C15D, AVISO_TIENDA, AVISO_TARDE = (UUID(int=0x60A0 + n) for n in range(1, 5))
TIENDA_SIN_DISTANCIA = "tp-nueva"
TIENDA_TARDE = "tp-03"

#: Registros de Jesús (T53).
ZONA = "America/Tijuana"
DIA = dt.timedelta(days=1)
TIENDA_C9 = SUCURSAL_PRUEBA  # en PAR-03; con distancia (12 km de la garita) en CONFIG_V2
TIENDA_C14 = "tp-02"  # la sucursal de las publicaciones; no está en PAR-03
VENTA_SIERRA, VENTA_TALADRO, VENTA_POSTERIOR = (UUID(int=0x53B00 + n) for n in range(1, 4))
#: La configuración de la lectura en esquema "2" (trips y records; ``tp-cv`` con distancia).
CONFIG_V2 = cargar_configuracion_texto(t49._texto_v2(), origen="base.yaml v2 (T53)")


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
    _registros_de_jesus(repo)
    return DatosLectura(repo=repo, config=config, id_config=id_config, al=AL)


def _captura(repo, tipo: TipoRegistro, id_: UUID, capturada: dt.datetime, **datos) -> None:
    guardada = repo.guardar_captura(
        CapturaNueva(
            id=id_,
            captura=leer_captura(tipo, datos, zona=ZONA),
            huella=f"{id_.int:064x}",
            id_carga=CARGA_2,
            capturada_en=capturada,
        )
    )
    assert guardada


def _visita(repo, n: int, tienda: str, evaluacion: UUID, resultado: str, visitada, capturada):
    _captura(
        repo,
        TipoRegistro.STORE_VISIT,
        UUID(int=0x53A00 + n),
        capturada,
        storeCode=tienda,
        evaluationId=str(evaluacion),
        result=resultado,
        visitedAt=visitada.isoformat(),
    )


def _venta(repo, id_: UUID, evaluacion: UUID, canal: str, compra, venta, capturada) -> None:
    _captura(
        repo,
        TipoRegistro.ACTUAL_RESULT,
        id_,
        capturada,
        evaluationId=str(evaluacion),
        channel=canal,
        units=1,
        purchasePrice="31.25",
        salePrice="116.10",
        actualCosts="9.50",
        purchasedOn=compra,
        soldOn=venta,
    )


def _registros_de_jesus(repo) -> None:
    """Visitas de C9 y C14 (a) y resultados reales de C10 (ver el docstring del módulo). Cada
    visita anterior a ``AL`` se captura un minuto después de hacerse."""
    antes = AL - HORA
    c9 = ("not_found", "not_found", "found", "found")
    for n, (resultado, dias) in enumerate(zip(c9, (5, 4, 3, 2), strict=True), start=1):
        _visita(repo, n, TIENDA_C9, B2, resultado, AL - dias * DIA, AL - dias * DIA + MIN)
    # La llamada no entra al historial (design.md §5).
    _visita(repo, 5, TIENDA_C9, B2, "confirmed_by_call", AL - 2 * HORA, AL - 2 * HORA + MIN)
    c14 = ("found", "different_price", "found", "different_price")
    for n, (resultado, dias) in enumerate(zip(c14, (6, 5, 4, 3), strict=True), start=6):
        _visita(repo, n, TIENDA_C14, B1, resultado, AL - dias * DIA, AL - dias * DIA + MIN)
    _venta(repo, VENTA_SIERRA, B1, "local", "2026-11-10", "2026-11-15", antes)
    _venta(repo, VENTA_TALADRO, B2, "local", "2026-11-08", "2026-11-12", antes)
    # Después de AL.
    _visita(repo, 10, TIENDA_C9, B2, "found", AL + HORA, AL + HORA)
    _visita(repo, 11, TIENDA_C14, B1, "not_found", AL - HORA, AL + HORA)
    _venta(repo, VENTA_POSTERIOR, B1, "amazon", "2026-11-10", "2026-11-18", AL + HORA)


def sembrar_avisos(avisos, sembrados: DatosLectura) -> None:
    """Guarda en ``avisos`` (un ``RepositorioAvisos``) los viajes y avisos de T60 (ver el
    docstring del módulo)."""
    from oip.avisos.decision import TipoDecision
    from oip.catalogos import Zona
    from oip.persistencia.avisos import (
        Aviso,
        AvisoDeTienda,
        ClaseAviso,
        DecisionGuardada,
        EstadoDeViajeGuardado,
        TipoAvisoDeTienda,
        ViajeGuardado,
    )
    from oip.viajes.rutas import Recomendacion

    tienda = TIENDA_C9
    avisos.guardar_viaje(
        ViajeGuardado(
            VIAJE_1,
            AL - 30 * MIN,
            (tienda,),
            Zona.ZONA_1,
            D("50"),
            D("3.0"),
            D("55.00"),
            D("134.19"),
            D("79.19"),
            False,
            sembrados.id_config,
        )
    )
    avisos.guardar_viaje(
        ViajeGuardado(
            VIAJE_2,
            AL + HORA,
            (tienda,),
            Zona.ZONA_1,
            D("50"),
            D("3.0"),
            D("55.00"),
            D("300.00"),
            D("245.00"),
            True,
            sembrados.id_config,
        )
    )
    estados = (
        EstadoDeViajeGuardado(
            B1,
            tienda,
            Recomendacion.IR,
            AL - 30 * MIN,
            viaje=VIAJE_1,
            confianza=Confianza.MEDIA,
            sin_confirmar=True,
        ),
        EstadoDeViajeGuardado(
            B2,
            tienda,
            Recomendacion.EN_ESPERA,
            AL - 2 * HORA,
            primera_espera_en=AL - 2 * HORA,
            espera_hasta=AL + 2 * DIA - 2 * HORA,
            confianza=Confianza.ALTA,
        ),
        EstadoDeViajeGuardado(
            B2_PREVIA,
            tienda,
            Recomendacion.EN_ESPERA,
            AL - DIA,
            primera_espera_en=AL - DIA,
            espera_hasta=AL + DIA,
            confianza=Confianza.ALTA,
        ),
        EstadoDeViajeGuardado(
            POSTERIOR,
            tienda,
            Recomendacion.IR,
            AL + HORA,
            viaje=VIAJE_2,
            confianza=Confianza.ALTA,
        ),
    )
    for estado in estados:
        avisos.guardar_estado_de_viaje(estado)

    def decision(evaluacion, producto, decidida, tipo, aviso=None, acumulada=False):
        return DecisionGuardada(
            evaluacion=evaluacion,
            producto=producto,
            cadena="tienda-prueba",
            decidida_en=decidida,
            decision=tipo,
            nivel=Nivel.MUY_RECOMENDABLE,
            precio=D("22.00"),
            aviso=aviso,
            acumulada=acumulada,
        )

    inmediato = TipoDecision.INMEDIATO
    avisos.guardar_aviso(
        Aviso(
            AVISO_C11,
            ClaseAviso.INMEDIATO,
            AL - 30 * MIN,
            intentos=4,
            primer_intento=AL - 30 * MIN,
            no_entregado_en=AL - 15 * MIN,
            cuerpo="<b>B1</b>",
        ),
        [decision(B1, SIERRA, AL - 30 * MIN, inmediato, AVISO_C11)],
    )
    avisos.guardar_aviso(
        Aviso(
            AVISO_C15D,
            ClaseAviso.AGRUPADO,
            AL - 20 * MIN,
            intentos=4,
            primer_intento=AL - 20 * MIN,
            no_entregado_en=AL - 5 * MIN,
            cuerpo="<b>2</b>",
        ),
        [
            decision(B7, REFERENCIA, AL - 40 * MIN, inmediato, AVISO_C15D, acumulada=True),
            decision(B5, SIN_CODIGO, AL - 41 * MIN, inmediato, AVISO_C15D, acumulada=True),
        ],
    )
    avisos.guardar_aviso(
        Aviso(
            AVISO_TIENDA,
            ClaseAviso.TIENDA,
            AL - 3 * DIA,
            intentos=1,
            primer_intento=AL - 3 * DIA,
            entregado_en=AL - 3 * DIA + MIN,
            cuerpo="tienda",
        ),
        aviso_de_tienda=AvisoDeTienda(
            TIENDA_C14, TipoAvisoDeTienda.PRECIOS_DISTINTOS, AL - 3 * DIA, aviso=AVISO_TIENDA
        ),
    )
    avisos.guardar_aviso(
        Aviso(
            AVISO_TARDE,
            ClaseAviso.INMEDIATO,
            AL - 5 * MIN,
            intentos=4,
            primer_intento=AL - 5 * MIN,
            no_entregado_en=AL + HORA,
            cuerpo="tarde",
        )
    )
    avisos.guardar_decision(decision(B2, TALADRO, AL - 2 * HORA, TipoDecision.EN_ESPERA))
    sin_distancia = TipoAvisoDeTienda.SIN_DISTANCIA
    for aviso in (
        AvisoDeTienda(TIENDA_SIN_DISTANCIA, sin_distancia, AL - HORA),
        AvisoDeTienda(TIENDA_C9, sin_distancia, AL - 5 * DIA, limpiado_en=AL - 4 * DIA),
        AvisoDeTienda(TIENDA_TARDE, sin_distancia, AL + HORA),
    ):
        avisos.guardar_aviso_de_tienda(aviso)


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
    "CONFIG_V2",
    "POSTERIOR",
    "TIENDA_C14",
    "TIENDA_C9",
    "VENTA_POSTERIOR",
    "VENTA_SIERRA",
    "VENTA_TALADRO",
    "VIAJE_1",
    "VIAJE_2",
    "AVISO_C11",
    "AVISO_C15D",
    "AVISO_TIENDA",
    "AVISO_TARDE",
    "TIENDA_SIN_DISTANCIA",
    "TIENDA_TARDE",
    "DatosLectura",
    "sembrar_avisos",
    "ContextoEvaluacion",
    "sembrar",
]
