"""Motor de evaluación de la parte B (CMP-17; REQ §3.2, design.md §3).

``evaluar(contexto) -> RegistroEvaluacion`` es **puro**: no lee la base ni el reloj (el
``instante`` viene en el contexto), no usa la red ni aleatoriedad, y la configuración entra
dentro del contexto, nunca como global.

Orquesta los pasos en el orden interno de design.md §3 (igual a REQ §3.2): validar →
identificar → referencias → descuento → calidad → costo de compra → estado y números de
cada canal → nivel → unidades, días y rendimiento → elección y nivel del aviso → motivos y
precedencia → registro. Cada paso recibe el contexto y el ``Avance`` acumulado y devuelve
un ``Avance`` nuevo.

En T04 los pasos 1 a 10 eran **funciones vacías** (devuelven el avance sin cambios): las
llenan las tareas siguientes, cada una con sus reglas. T07 llena el paso 1 (validar); T09,
los pasos 3 y 4 (precio habitual, episodio de liquidación, descuento real y franja); T10,
el precio de mercado hoy y el MSRP del paso 3, el descuento anunciado con sus marcas y
``SIN HISTORIAL SUFICIENTE`` del paso 4 y la calidad del precio del paso 5; T11, la
confianza del paso 2 (RN-007), el mínimo de 60 días y la venta esperada en Amazon del paso 3,
el costo de compra (paso 6), el estado y los números de cada canal (pasos 7 y 8), el nivel,
las unidades, los días y el rendimiento, y la elección del canal con el nivel del aviso
(paso 9). T18, ``SIN CANAL DISPONIBLE`` y ``MARGEN NEGATIVO`` del paso 10 y, con 0
unidades, el canal sin nivel (DEC-285). T20, los usados (valor de referencia de RN-014 en
el paso 3 y su descuento real en el 4), la compra a particular (``PARTICULAR`` y
``RIESGO DE PROCEDENCIA`` en el paso 2, la recogida en el 6). T21, las observaciones
usadas con su fecha en el registro (paso 11, REQ §7). T19, los demás motivos del paso 2
(``EVITAR``, ``COINCIDENCIA NO CONFIRMADA``, ``VENDEDOR EXTERNO`` y el riesgo de procedencia
con un vendedor externo), la coincidencia en el registro, el vendedor externo en la calidad
del paso 5 y ``DEMANDA DESCONOCIDA`` del paso 10 (DEC-294). T31: el registro lleva canal
elegido solo con ``NIVEL_ASIGNADO`` o ``SIN_NIVEL`` (DEC-306). Los motivos y la precedencia
(``resultado``, CMP-16) y el armado del registro ya están completos.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from uuid import UUID

from oip.catalogos import (
    CalidadPrecio,
    Canal,
    Confianza,
    EstadoCanal,
    Identificacion,
    Marca,
    Motivo,
    Nivel,
    Resultado,
)
from oip.entradas.validacion import motivo_de_rechazo
from oip.evaluacion import (
    canales,
    descuento,
    eleccion,
    identificacion,
    referencias,
    rentabilidad,
)
from oip.evaluacion.contexto import (
    CON_CANAL_ELEGIDO,
    ContextoEvaluacion,
    EvaluacionCanal,
    ObservacionUsada,
    Referencias,
    RegistroEvaluacion,
)
from oip.evaluacion.resultado import Decision, decidir, motivos_de_canales, reunir_motivos

__all__ = ["PASOS", "Avance", "evaluar"]


@dataclasses.dataclass(frozen=True, slots=True)
class Avance:
    """Lo que los pasos van calculando. ``motivos`` y ``marcas`` se acumulan; el resultado y
    el motivo principal no: los decide solo el paso de motivos y precedencia."""

    motivo_rechazo: str | None = None
    identificacion: Identificacion | None = None
    confianza: Confianza | None = None
    referencias: Referencias | None = None
    descuento_anunciado: Decimal | None = None
    descuento_real: Decimal | None = None
    calidad_precio: CalidadPrecio | None = None
    costo_compra: Decimal | None = None
    canales: tuple[EvaluacionCanal, ...] = ()
    canal_elegido: Canal | None = None
    nivel_aviso: Nivel | None = None
    canal_aviso: Canal | None = None
    motivos: tuple[Motivo, ...] = ()
    marcas: tuple[str, ...] = ()
    observaciones_usadas: tuple[ObservacionUsada, ...] = ()
    decision: Decision | None = None
    #: Lo que la rentabilidad necesita de cada canal (CMP-13), en el orden de ``canales``.
    insumos_canales: tuple[canales.CanalEvaluado, ...] = ()

    @property
    def rechazada(self) -> bool:
        return self.motivo_rechazo is not None


Paso = Callable[[ContextoEvaluacion, Avance], Avance]


# --- Pasos (design.md §3; REQ §3.2) --------------------------------------------------------


def validar(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 1 (REQ §3.2, §6; CMP-07): primer motivo de rechazo de la oferta o nada.

    La oferta del contexto ya pasó la forma del contrato (``leer_observacion``); aquí se
    comprueba lo que depende de la configuración, en el orden de design.md §6: ``listed``
    del particular (DEC-242), precio, dominio o plataforma (DEC-212) y ciudad. Con un
    motivo, la evaluación termina con ``RECHAZADA_VALIDACION`` (``evaluar``).
    """
    motivo = motivo_de_rechazo(contexto.oferta.observacion, contexto.configuracion.contenido)
    if motivo is None:
        return avance
    return dataclasses.replace(avance, motivo_rechazo=motivo)


def _con_marcas(avance: Avance, nuevas: tuple[str, ...]) -> tuple[str, ...]:
    """Las marcas del registro más las nuevas, en orden y sin repetidos (REQ §3.2.3)."""
    return tuple(dict.fromkeys((*avance.marcas, *nuevas)))


def identificar(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 2 (RN-013, RN-014, RN-015, RN-007; CMP-10): coincidencia, estado, vendedor,
    riesgos, "evitar siempre" y confianza.

    T11: la confianza de la disponibilidad (RN-007 v2; S-25) y, en tienda física con
    confianza Baja, la marca ``CONFIANZA BAJA`` (RN-009 §4.2). T20: ``PARTICULAR`` y, con un
    particular, ``RIESGO DE PROCEDENCIA`` (RN-014 §4, RN-015). T19: ``EVITAR``,
    ``COINCIDENCIA NO CONFIRMADA`` (con la coincidencia de esa observación, design.md §10
    punto 7), ``VENDEDOR EXTERNO`` y ``RIESGO DE PROCEDENCIA`` con un vendedor externo
    (``identificacion.motivos_de_identificacion``).
    """
    configuracion = contexto.configuracion.contenido
    oferta = contexto.oferta.observacion
    parametros = configuracion.levels.confidence
    confianza = identificacion.confianza_disponibilidad(oferta, contexto.instante, parametros)
    marcas = avance.marcas
    if identificacion.es_tienda_fisica(oferta) and confianza is Confianza.BAJA:
        marcas = _con_marcas(avance, (Marca.CONFIANZA_BAJA.value,))
    motivos = (
        *avance.motivos,
        *identificacion.motivos_de_identificacion(contexto.oferta, configuracion),
    )
    return dataclasses.replace(
        avance,
        identificacion=identificacion.coincidencia(contexto.oferta),
        confianza=confianza,
        marcas=marcas,
        motivos=motivos,
    )


def calcular_referencias(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 3 (RN-002; CMP-11): precio habitual y episodio, mercado hoy, MSRP, mínimo de 60
    días y venta esperada en Amazon. T09: el precio habitual con su fuente y su episodio de
    liquidación; T10: el precio de mercado hoy básico y el MSRP (solo se muestra). El mínimo
    de 60 días y la venta esperada en Amazon los agregan sus tareas."""
    return dataclasses.replace(avance, referencias=referencias.calcular_referencias(contexto))


def calcular_descuento(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 4 (RN-003; CMP-12): descuento anunciado y real, franja y marcas.

    En una oferta **nueva** (S-13) se mide contra el precio habitual: sin él no hay
    descuento real y aplica ``SIN HISTORIAL SUFICIENTE`` (REQ §3.2.3). El descuento anunciado
    y sus marcas (``PRECIO ANTES INFLADO``, ``DESCUENTO ANUNCIADO NO COMPROBADO``) se
    calculan con o sin precio habitual.

    En un **no nuevo** (T20) el descuento real se mide contra el valor de referencia de
    RN-014 (REQ §3.2 paso 3; DEC-263), con su franja; sin valor de referencia no hay descuento
    real ni franja (no se evalúan ``MERCADO YA BARATO`` ni ``SOLO REFERENCIA``) y aplica
    ``SIN REFERENCIA DE USADOS`` en lugar de ``SIN HISTORIAL SUFICIENTE`` (B24 a). El
    descuento anunciado de RN-003 compara con el precio típico de la tienda, que es de nuevos:
    en un no nuevo no se calcula.
    """
    oferta = contexto.oferta.observacion
    precio = oferta.price.current
    if precio is None:
        return avance
    parametros = contexto.configuracion.contenido.discount_quality
    if not referencias.es_nuevo(oferta):
        valor = avance.referencias.valor_referencia_usados if avance.referencias else None
        if valor is None:
            motivos = (*avance.motivos, Motivo.SIN_REFERENCIA_DE_USADOS)
            return dataclasses.replace(avance, motivos=motivos)
        real = descuento.descuento_real(valor, precio)
        motivo = descuento.franja(real, parametros)
        motivos = avance.motivos if motivo is None else (*avance.motivos, motivo)
        return dataclasses.replace(avance, descuento_real=real, motivos=motivos)
    tachado = oferta.price.was
    anunciado = descuento.descuento_anunciado(tachado, precio)
    tipico = referencias.precio_tipico_de_la_tienda(contexto) if tachado is not None else None
    marcas = tuple(m.value for m in descuento.marcas_del_anunciado(tachado, tipico, parametros))
    avance = dataclasses.replace(
        avance,
        descuento_anunciado=anunciado,
        marcas=(*avance.marcas, *(m for m in marcas if m not in avance.marcas)),
    )
    habitual = avance.referencias.precio_habitual if avance.referencias else None
    if habitual is None:
        motivos = (*avance.motivos, Motivo.SIN_HISTORIAL_SUFICIENTE)
        return dataclasses.replace(avance, motivos=motivos)
    real = descuento.descuento_real(habitual, precio)
    motivo = descuento.franja(real, parametros)
    motivos = avance.motivos if motivo is None else (*avance.motivos, motivo)
    return dataclasses.replace(avance, descuento_real=real, motivos=motivos)


def calcular_calidad(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 5 (RN-012 v1; S-22, S-28; CMP-12): calidad del precio, que se muestra junto al
    resultado y no lo cambia. En un usado no aplica (DEC-215; S-13 para el estado
    desconocido). Sin datos (ni precio habitual ni precio de mercado hoy) queda vacía, salvo
    con ``PRECIO ANTES INFLADO``, que da Descuento cuestionable (RN-012 §3; T25)."""
    oferta = contexto.oferta.observacion
    precio = oferta.price.current
    if precio is None:
        return avance
    if not referencias.es_nuevo(oferta):
        return dataclasses.replace(avance, calidad_precio=CalidadPrecio.NO_APLICA)
    refs = avance.referencias if avance.referencias is not None else Referencias()
    hoy = referencias.mercado_hoy(contexto)
    datos = descuento.DatosCalidad(
        precio=precio,
        precio_habitual=refs.precio_habitual,
        descuento_real=avance.descuento_real if refs.precio_habitual is not None else None,
        precio_mercado_hoy=None if hoy is None else hoy.precio,
        otros_comercios=0 if hoy is None else len(hoy.otras_cadenas),
        minimo_registrado=referencias.minimo_registrado(contexto),
        dias_historial=referencias.dias_de_historial(contexto),
        descuento_anunciado=avance.descuento_anunciado,
        precio_antes_inflado=Marca.PRECIO_ANTES_INFLADO.value in avance.marcas,
        vendedor_externo=identificacion.vendedor_externo(oferta),
    )
    parametros = contexto.configuracion.contenido.discount_quality
    calidad = descuento.calidad_del_precio(datos, parametros)
    return dataclasses.replace(avance, calidad_precio=calidad)


def calcular_costo_compra(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 6 (RN-001; CMP-13): precio + impuesto + envío hacia mí + recogida con un
    particular (RN-008; S-14, sin impuesto)."""
    costo = canales.costo_compra(contexto.oferta.observacion, contexto.configuracion.contenido)
    return dataclasses.replace(avance, costo_compra=None if costo is None else costo.total)


def evaluar_canales(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Pasos 7 y 8 (§3.2.1; CMP-13, CMP-14): estado, causas, precio y costo de venta y
    márgenes de cada canal. Las marcas de cada canal (también sus causas de cerrado, REQ
    §3.2.3) van en el canal (TAB-11 ``marks``); las de la oferta, en el registro (TAB-10)."""
    if avance.costo_compra is None:
        return avance
    configuracion = contexto.configuracion.contenido
    refs = avance.referencias if avance.referencias is not None else Referencias()
    costo = canales.costo_compra(contexto.oferta.observacion, configuracion)
    insumos = (
        canales.evaluar_amazon(contexto, refs, costo),
        canales.evaluar_local(contexto, refs, costo),
    )
    evaluados = []
    for canal in insumos:
        margenes = rentabilidad.calcular_margenes(
            canal,
            avance.costo_compra,
            refs.minimo_60_dias_amazon,
            configuracion.amazon.drop_penalty,
        )
        evaluados.append(
            EvaluacionCanal(
                canal=canal.canal,
                estado=canal.estado,
                causas_cerrado=canal.causas_cerrado,
                causas_por_revisar=canal.causas_por_revisar,
                precio_venta=canal.precio_venta,
                costo_venta=canal.costo_venta,
                margen_neto=None if margenes is None else margenes.margen_neto,
                margen_neto_pct=None if margenes is None else margenes.margen_neto_pct,
                costo_devoluciones=None if margenes is None else margenes.costo_devoluciones,
                castigo=None if margenes is None else margenes.castigo,
                margen_ajustado=None if margenes is None else margenes.margen_ajustado,
                margen_ajustado_pct=None if margenes is None else margenes.margen_ajustado_pct,
                marcas=canal.marcas,
            )
        )
    return dataclasses.replace(avance, canales=tuple(evaluados), insumos_canales=insumos)


def _con_insumos(avance: Avance) -> bool:
    """Los canales los armó ``evaluar_canales`` con sus insumos (uno por canal)."""
    return bool(avance.canales) and len(avance.canales) == len(avance.insumos_canales)


def asignar_nivel(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Nivel y ``nivel_calculado`` por canal (RN-009; CMP-14), antes que las unidades porque
    el tope depende del nivel (design.md §3)."""
    if avance.costo_compra is None or not _con_insumos(avance):
        return avance
    confianza_ok = identificacion.confianza_permite_nivel(
        contexto.oferta.observacion, avance.confianza
    )
    con_nivel = tuple(
        rentabilidad.asignar_nivel(
            canal,
            insumos,
            descuento_real=avance.descuento_real,
            costo_compra=avance.costo_compra,
            confianza_ok=confianza_ok,
            configuracion=contexto.configuracion.contenido,
        )
        for canal, insumos in zip(avance.canales, avance.insumos_canales, strict=True)
    )
    return dataclasses.replace(avance, canales=con_nivel)


def calcular_unidades_y_rendimiento(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Unidades, días, rendimiento y ganancia total por canal (RN-005; CMP-14)."""
    if not _con_insumos(avance):
        return avance
    calculados = tuple(
        rentabilidad.calcular_unidades(
            canal,
            insumos,
            descuento_real=avance.descuento_real,
            configuracion=contexto.configuracion.contenido,
            producto_vendido=contexto.producto_vendido,
        )
        for canal, insumos in zip(avance.canales, avance.insumos_canales, strict=True)
    )
    return dataclasses.replace(avance, canales=calculados)


def elegir_canal(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 9 (RN-018, S-33; CMP-15): canal elegido y nivel del aviso con su canal."""
    desempate = contexto.configuracion.contenido.levels.channel_tiebreak_pct
    elegida = eleccion.elegir(avance.canales, desempate)
    return dataclasses.replace(
        avance,
        canal_elegido=elegida.canal_elegido,
        nivel_aviso=elegida.nivel_aviso,
        canal_aviso=elegida.canal_aviso,
    )


def decidir_resultado(contexto: ContextoEvaluacion, avance: Avance) -> Avance:
    """Paso 10 (REQ §3.2.3 y §3.2.4; CMP-16): todos los motivos y la precedencia.

    "Algún canal tiene nivel" = algún canal **disponible** con nivel (§3.2.1: un canal por
    revisar solo tiene ``nivel_calculado``, informativo). T18: a los motivos de los pasos
    anteriores se suman ``SIN CANAL DISPONIBLE`` y ``MARGEN NEGATIVO``, que salen de los
    canales (``resultado.motivos_de_canales``); T19, ``DEMANDA DESCONOCIDA`` (DEC-294).
    """
    hay_nivel = any(
        c.estado is EstadoCanal.DISPONIBLE and c.nivel is not None for c in avance.canales
    )
    motivos = reunir_motivos(avance.motivos, motivos_de_canales(avance.canales))
    decision = decidir(motivos, hay_nivel)
    return dataclasses.replace(avance, motivos=decision.motivos, decision=decision)


#: Pasos 1 a 10 en el orden interno de design.md §3. El 11 (registro) es ``_armar_registro``.
PASOS: tuple[Paso, ...] = (
    validar,
    identificar,
    calcular_referencias,
    calcular_descuento,
    calcular_calidad,
    calcular_costo_compra,
    evaluar_canales,
    asignar_nivel,
    calcular_unidades_y_rendimiento,
    elegir_canal,
    decidir_resultado,
)


def evaluar(contexto: ContextoEvaluacion) -> RegistroEvaluacion:
    """Evalúa la oferta del contexto y devuelve su registro (REQ §3.2 y §7). Puro."""
    if not isinstance(contexto, ContextoEvaluacion):
        raise TypeError("se esperaba un ContextoEvaluacion")
    avance = Avance()
    for paso in PASOS:
        avance = paso(contexto, avance)
        if avance.rechazada:
            # Paso 1: RECHAZADA_VALIDACION termina la evaluación (REQ §3.2 paso 1).
            break
    return _armar_registro(contexto, avance)


def _observaciones_usadas(contexto: ContextoEvaluacion) -> tuple[ObservacionUsada, ...]:
    """Observaciones usadas con su fecha (REQ §7, ``observations_used``; T21): cada
    observación guardada del contexto (la oferta, el historial y las fichas de Amazon), una
    vez, con su ``extractedAt``, en orden de fecha e id. Una oferta sin id (no guardada) no
    cuenta."""
    usadas: dict[UUID, dt.datetime] = {}
    for registrada in (contexto.oferta, *contexto.historial, *contexto.fichas_amazon):
        if registrada.id is not None:
            usadas.setdefault(registrada.id, registrada.observacion.extracted_at)
    orden = sorted(usadas.items(), key=lambda par: (par[1], par[0]))
    return tuple(ObservacionUsada(id=i, fecha=f) for i, f in orden)


def _armar_registro(contexto: ContextoEvaluacion, avance: Avance) -> RegistroEvaluacion:
    """Paso 11 (REQ §7): arma el registro. Guardarlo es de la persistencia (CMP-21)."""
    oferta = contexto.oferta
    if avance.rechazada:
        return RegistroEvaluacion(
            id=contexto.id_evaluacion,
            evaluado_en=contexto.evaluado_en,
            # Una oferta rechazada no se guarda (TAB-10: offer_observation_id null).
            id_observacion_oferta=None,
            id_publicacion=oferta.id_publicacion,
            id_producto=oferta.id_producto,
            id_version_configuracion=contexto.id_version_configuracion,
            versiones_rn=contexto.versiones_rn,
            resultado=Resultado.RECHAZADA_VALIDACION,
            motivo_principal=None,
            motivos=(),
            motivo_rechazo=avance.motivo_rechazo,
            marcas=(),
            calidad_precio=None,
            confianza=None,
            identificacion=None,
            referencias=None,
            descuento_anunciado=None,
            descuento_real=None,
            costo_compra=None,
            canal_elegido=None,
            nivel_aviso=None,
            canal_aviso=None,
            canales=(),
            observaciones_usadas=(),
            entrada=contexto,
            id_evaluacion_anterior=contexto.id_evaluacion_anterior,
            referencias_cambiadas=contexto.referencias_cambiadas,
            id_carga=contexto.id_carga,
        )
    decision = avance.decision
    if decision is None:
        raise RuntimeError("el paso de motivos y precedencia no corrió")
    asignado = decision.resultado is Resultado.NIVEL_ASIGNADO
    return RegistroEvaluacion(
        id=contexto.id_evaluacion,
        evaluado_en=contexto.evaluado_en,
        id_observacion_oferta=oferta.id,
        id_publicacion=oferta.id_publicacion,
        id_producto=oferta.id_producto,
        id_version_configuracion=contexto.id_version_configuracion,
        versiones_rn=contexto.versiones_rn,
        resultado=decision.resultado,
        motivo_principal=decision.motivo_principal,
        motivos=decision.motivos,
        motivo_rechazo=None,
        marcas=avance.marcas,
        calidad_precio=avance.calidad_precio,
        confianza=avance.confianza,
        identificacion=avance.identificacion,
        referencias=avance.referencias,
        descuento_anunciado=avance.descuento_anunciado,
        descuento_real=avance.descuento_real,
        costo_compra=avance.costo_compra,
        # Canal elegido solo con NIVEL_ASIGNADO o SIN_NIVEL (DEC-306; design.md §10.6).
        canal_elegido=avance.canal_elegido if decision.resultado in CON_CANAL_ELEGIDO else None,
        # Nivel del aviso y su canal solo con NIVEL_ASIGNADO (design.md §10.6).
        nivel_aviso=avance.nivel_aviso if asignado else None,
        canal_aviso=avance.canal_aviso if asignado else None,
        canales=avance.canales,
        observaciones_usadas=_observaciones_usadas(contexto),
        entrada=contexto,
        id_evaluacion_anterior=contexto.id_evaluacion_anterior,
        referencias_cambiadas=contexto.referencias_cambiadas,
        id_carga=contexto.id_carga,
    )
