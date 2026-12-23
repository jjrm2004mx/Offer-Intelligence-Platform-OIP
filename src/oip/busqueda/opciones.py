"""Motor de opciones de la búsqueda por artículo (CMP-74; RN-011 v2 §4; design.md §3).

``armar_opciones`` es **pura**: sin reloj (``ahora`` llega como dato) ni I/O. No depende del
comercio: todo sale de la observación y de la configuración "4". Reutiliza sin cambiarlas
las reglas de B y C (DEC-351; design.md, Goals): ``confianza_disponibilidad`` (RN-007),
``calidad_del_precio`` (RN-012 eje 1), la entrega local (S-24) y ``costo_viaje`` (RN-008).

Dinero en ``Decimal``: el total (precio × piezas + envío) ya viene en centavos y no se
redondea; impuesto, viaje y entrega se redondean **una vez** con ``oip.dinero.redondear``.
Los porcentajes (ahorro del par) se comparan sin redondear (DEC-207, DEC-222).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
from collections.abc import Collection, Mapping, Sequence
from decimal import Decimal

from oip.busqueda.modelos import (
    AVISO_REPETIR,
    CostosAparte,
    DatoBusqueda,
    EstadoComercio,
    Grupo,
    Item,
    ListaDeOpciones,
    MarcaOpcion,
    MotivoOpcion,
    Opcion,
    ParDeComercios,
    Resultado,
    TipoItem,
    item_de,
    normalizar_modelo,
)
from oip.catalogos import (
    CalidadPrecio,
    Condicion,
    Confianza,
    EstadoDisponibilidad,
    ModoCompra,
    Vendedor,
)
from oip.configuracion import BusquedaCliente, Configuracion
from oip.dinero import TipoMonto, redondear
from oip.entradas.capturas import Modalidad, SolicitudCliente
from oip.entradas.contrato import Observacion
from oip.evaluacion.canales._local import costo_entrega
from oip.evaluacion.descuento import (
    DatosCalidad,
    calidad_del_precio,
    descuento_anunciado,
    descuento_real,
)
from oip.evaluacion.identificacion import confianza_disponibilidad
from oip.viajes.costos import SucursalViaje, costo_viaje

__all__ = ["armar_opciones", "coincidencia", "tasa_impuesto_pct"]

_CIEN = Decimal(100)
_CERO = Decimal(0)
_RANGO_CONFIANZA = {Confianza.ALTA: 3, Confianza.MEDIA: 2, Confianza.BAJA: 1, None: 0}
_EXTERNO = frozenset({Vendedor.EXTERNO, Vendedor.DESCONOCIDO})
#: Modos de compra que sugieren "Jesús compra y entrega" (RN-011 v2 §4.5).
_COMPRA_Y_ENTREGA = frozenset({ModoCompra.TIENDA, ModoCompra.RECOLECCION})


# --- Pasos sobre una observación -------------------------------------------------------


def _coincidencia(observacion: Observacion, items: Sequence[Item]) -> tuple[Item | None] | None:
    """Paso 1 (RN-013; DEC-351 5): ``(item,)`` si coincide por GTIN o modelo normalizado;
    ``(None,)`` si solo podría ser por nombre; ``None`` si trae un código del mismo tipo que
    alguno de la solicitud y no coincide (es otro producto: no entra a la lista)."""
    gtin = observacion.gtin.strip().zfill(14) if observacion.gtin_valido else None
    modelo = None
    if observacion.model is not None and observacion.model.strip():
        modelo = normalizar_modelo(observacion.model) or None
    for item in items:
        if item.tipo is TipoItem.GTIN and gtin == item.clave:
            return (item,)
        if item.tipo is TipoItem.MODELO and modelo == item.clave:
            return (item,)
    tipos = {i.tipo for i in items}
    if (gtin is not None and TipoItem.GTIN in tipos) or (
        modelo is not None and TipoItem.MODELO in tipos
    ):
        return None
    return (None,)


def coincidencia(observacion: Observacion, items: Sequence[Item]) -> tuple[Item | None] | None:
    """El paso 1 del motor (``_coincidencia``) para el servicio de búsqueda (T73): ``(item,)``
    por GTIN o modelo, ``(None,)`` si solo podría ser por nombre, ``None`` si es otro."""
    return _coincidencia(observacion, items)


def _clave_producto(dato: DatoBusqueda) -> str:
    """Qué producto es, para separar los productos distintos de un modelo (DEC-351 6)."""
    if dato.producto is not None:
        return f"producto:{dato.producto}"
    observacion = dato.observacion
    if observacion.gtin_valido:
        return f"gtin:{observacion.gtin.strip().zfill(14)}"  # type: ignore[union-attr]
    marca = normalizar_modelo(observacion.brand or "")
    return f"modelo:{marca}|{normalizar_modelo(observacion.model or '')}"


def _disponible(observacion: Observacion, confianza: Confianza | None) -> bool:
    """§4.1: en línea y recoger en tienda, "disponible confirmada"; tienda física, confianza
    Alta o Media (RN-007). Una cantidad de 0 no está disponible."""
    if observacion.availability.quantity == 0:
        return False
    if observacion.purchase_mode is ModoCompra.TIENDA:
        return confianza in (Confianza.ALTA, Confianza.MEDIA)
    return observacion.availability.state is EstadoDisponibilidad.IN_STOCK_CONFIRMED


def _motivo(
    dato: DatoBusqueda,
    condicion: Condicion,
    confirmado: bool,
    disponible: bool,
    insuficiente: bool,
    solicitud: SolicitudCliente,
) -> MotivoOpcion | None:
    """Paso 3: el **primer** motivo que aplica, en el orden de design.md §3."""
    observacion = dato.observacion
    if condicion not in solicitud.accepted_conditions:
        return MotivoOpcion.ESTADO_NO_ACEPTADO
    if not confirmado:
        return MotivoOpcion.SOLO_POR_NOMBRE
    if observacion.seller in _EXTERNO:
        return MotivoOpcion.VENDEDOR_EXTERNO
    if dato.cuenta_especial:
        return MotivoOpcion.CUENTA_ESPECIAL
    if dato.membresia:
        return MotivoOpcion.MEMBRESIA
    if not disponible:
        sin_existencia = (
            observacion.purchase_mode is not ModoCompra.TIENDA
            or observacion.availability.state is EstadoDisponibilidad.OUT_OF_STOCK
            or observacion.availability.quantity == 0
        )
        return MotivoOpcion.NO_DISPONIBLE if sin_existencia else MotivoOpcion.CONFIANZA_BAJA
    if insuficiente:
        return MotivoOpcion.PIEZAS_INSUFICIENTES
    return None


def tasa_impuesto_pct(solicitud: SolicitudCliente, busqueda: BusquedaCliente) -> Decimal:
    """Tasa del impuesto estimado en puntos (S-25; DEC-351 16): la del código postal capturado
    si está en ``tax_by_postal_code``; si no, ``default_tax_rate_pct``."""
    codigo = solicitud.postal_code.strip() if solicitud.postal_code else None
    if codigo and codigo in busqueda.tax_by_postal_code:
        return busqueda.tax_by_postal_code[codigo]
    return busqueda.default_tax_rate_pct


def _impuesto(total: Decimal, tasa_pct: Decimal) -> Decimal:
    return redondear(TipoMonto.IMPUESTO, total * tasa_pct / _CIEN)


def _orden(opcion: Opcion) -> tuple[Decimal, Decimal, int, float]:
    """Paso 5: total → menor envío → mayor confianza → consultada más recientemente."""
    return (
        opcion.total,
        opcion.envio,
        -_RANGO_CONFIANZA[opcion.confianza],
        -opcion.consultada_en.timestamp(),
    )


def _opcion(
    dato: DatoBusqueda,
    solicitud: SolicitudCliente,
    items: Sequence[Item],
    ahora: dt.datetime,
    configuracion: Configuracion,
    tasa_pct: Decimal,
    *,
    candidata: bool = False,
) -> Opcion | None:
    """La opción de una observación, todavía sin calidad del precio ni recomendada; ``None``
    si no entra a la lista (ficha de Amazon, particular, sin precio u otro producto). Una
    ``candidata`` entra aunque sea otro producto, sin artículo confirmado (DEC-366)."""
    observacion = dato.observacion
    if observacion.es_ficha_amazon or observacion.es_particular or observacion.precio_invalido:
        return None
    coincide = (None,) if candidata else _coincidencia(observacion, items)
    if coincide is None:
        return None
    (item,) = coincide
    confianza = confianza_disponibilidad(observacion, ahora, configuracion.levels.confidence)
    disponible = _disponible(observacion, confianza)
    cantidad = solicitud.quantity
    hay = observacion.availability.quantity
    insuficiente = hay is not None and 0 < hay < cantidad
    piezas = hay if insuficiente else cantidad
    # S-13: de un comercio, un estado desconocido cuenta como nuevo.
    condicion = observacion.condition or Condicion.NEW
    motivo = _motivo(dato, condicion, item is not None, disponible, insuficiente, solicitud)
    precio = observacion.price.current
    if precio is None:  # pragma: no cover - precio_invalido ya lo descartó
        return None
    envio = _CERO
    if observacion.shipping is not None and observacion.shipping.to_me_cost is not None:
        envio = observacion.shipping.to_me_cost
    total = precio * piezas + envio
    marcas = (MarcaOpcion.CONFIRMAR_PIEZAS,) if hay is None and cantidad > 1 else ()
    comercio = observacion.retailer_code.strip()
    datos_comercio = configuracion.retailers.get(comercio)
    return Opcion(
        grupo=Grupo.DISPONIBLE if motivo is None else Grupo.OTRA,
        item=None if item is None else item.texto,
        comercio=comercio,
        cadena=comercio if datos_comercio is None else datos_comercio.chain,
        sucursal=observacion.store_code,
        vendedor=observacion.seller.value,
        estado=condicion,
        modo_compra=observacion.purchase_mode,
        precio=precio,
        envio=envio,
        piezas=piezas,
        disponibles=hay,
        total=total,
        impuesto_estimado=_impuesto(total, tasa_pct),
        disponibilidad=observacion.availability.state,
        confianza=confianza,
        calidad=None,
        consultada_en=observacion.extracted_at,
        url=observacion.product_url,
        referencias=() if dato.referencia is None else (dato.referencia,),
        motivo=motivo,
        marcas=marcas,
    )


# --- Pasos sobre la lista --------------------------------------------------------------


def _calidad(
    opcion: Opcion,
    dato: DatoBusqueda,
    disponibles: Sequence[Opcion],
    configuracion: Configuracion,
) -> CalidadPrecio | None:
    """Paso 8 (RN-012 eje 1; DEC-351 15): comercio = cadena (EXT-032) y, como precio de
    mercado hoy, el más barato de las **opciones disponibles** de las otras cadenas para el
    mismo artículo. Un estado que no es nuevo: no aplica (DEC-215)."""
    if opcion.estado is not Condicion.NEW:
        return CalidadPrecio.NO_APLICA
    otras = [
        o
        for o in disponibles
        if o.cadena != opcion.cadena and (opcion.item is None or o.item == opcion.item)
    ]
    mercado = min((o.precio for o in otras), default=None)
    habitual = dato.precio_habitual
    datos = DatosCalidad(
        precio=opcion.precio,
        precio_habitual=habitual,
        descuento_real=None if habitual is None else descuento_real(habitual, opcion.precio),
        precio_mercado_hoy=mercado,
        otros_comercios=len({o.cadena for o in otras}),
        minimo_registrado=dato.minimo_registrado,
        dias_historial=dato.dias_historial,
        descuento_anunciado=descuento_anunciado(dato.observacion.price.was, opcion.precio),
        precio_antes_inflado=False,
        vendedor_externo=dato.observacion.seller in _EXTERNO,
    )
    return calidad_del_precio(datos, configuracion.discount_quality)


def _marcar_modelos_ambiguos(
    pares: list[tuple[Opcion, DatoBusqueda]],
) -> list[tuple[Opcion, DatoBusqueda]]:
    """DEC-351 6: si un artículo da varios productos confirmados distintos, cada opción de
    ese artículo lleva "confirmar el modelo"."""
    productos: dict[str, set[str]] = {}
    for opcion, dato in pares:
        if opcion.item is not None:
            productos.setdefault(opcion.item, set()).add(_clave_producto(dato))
    ambiguos = {item for item, claves in productos.items() if len(claves) > 1}
    return [
        (
            dataclasses.replace(o, marcas=(*o.marcas, MarcaOpcion.CONFIRMAR_MODELO))
            if o.item in ambiguos
            else o,
            d,
        )
        for o, d in pares
    ]


def _par(
    disponibles: Sequence[Opcion],
    otras: Sequence[Opcion],
    cantidad: int,
    busqueda: BusquedaCliente,
    tasa_pct: Decimal,
) -> ParDeComercios | None:
    """Paso 6 (RN-011 v2 §4.4; DEC-351 13): de las opciones disponibles y las que solo
    fallan por piezas, todos los pares de cadenas distintas del mismo artículo cuyas piezas
    suman la cantidad (la más barata por pieza llena primero); el par más barato se muestra
    si ahorra ``combine.min_savings_pct`` o más frente a la mejor opción en un solo comercio
    (comparado sin redondear)."""
    if cantidad < 2 or busqueda.combine.max_retailers < 2 or not disponibles:
        return None
    candidatas = [
        o
        for o in (*disponibles, *otras)
        if o.item is not None
        and o.disponibles is not None
        and (o.motivo is None or o.motivo is MotivoOpcion.PIEZAS_INSUFICIENTES)
    ]
    mejor: tuple[Decimal, tuple[tuple[Opcion, int], tuple[Opcion, int]]] | None = None
    for a, b in itertools.combinations(candidatas, 2):
        if a.cadena == b.cadena or a.item != b.item:
            continue
        primera, segunda = sorted((a, b), key=lambda o: (o.precio, _orden(o)))
        n1 = min(primera.disponibles or 0, cantidad)
        n2 = cantidad - n1
        if n2 < 1 or n2 > (segunda.disponibles or 0):
            continue
        total = primera.precio * n1 + primera.envio + segunda.precio * n2 + segunda.envio
        if mejor is None or total < mejor[0]:
            mejor = (total, ((primera, n1), (segunda, n2)))
    if mejor is None:
        return None
    total, partes = mejor
    sola = disponibles[0].total
    if sola <= 0:
        return None
    ahorro_pct = (sola - total) / sola * _CIEN
    if ahorro_pct < busqueda.combine.min_savings_pct:
        return None
    return ParDeComercios(
        partes=partes,
        total=total,
        impuesto_estimado=_impuesto(total, tasa_pct),
        ahorro=sola - total,
        ahorro_pct=ahorro_pct,
    )


def _costos_aparte(
    recomendada: Opcion, capturada: Modalidad, sugerida: Modalidad, configuracion: Configuracion
) -> CostosAparte | None:
    """Paso 10 (RN-011 v2 §4.5; DEC-168; DEC-351 17): con "Jesús compra y entrega" (la
    capturada o la sugerida) y la recomendada en tienda física o recoger en tienda, el viaje a
    su sucursal (RN-008) y la entrega local; aparte, sin cambiar el orden."""
    if recomendada.modo_compra not in _COMPRA_Y_ENTREGA:
        return None
    if Modalidad.BUY_AND_DELIVER not in (capturada, sugerida):
        return None
    traslados = configuracion.local_sale.transport
    viaje = None
    sucursal = configuracion.stores.get(recomendada.sucursal or "")
    if sucursal is not None and configuracion.trips is not None:
        tienda = SucursalViaje.desde_configuracion(recomendada.sucursal or "", sucursal)
        if tienda is not None:
            viaje = costo_viaje([tienda], configuracion.trips, traslados)
    return CostosAparte(viaje=viaje, entrega=costo_entrega(traslados))


def _candidatas(
    datos: Sequence[DatoBusqueda], items: Sequence[Item], encontrados: Collection[str]
) -> list[DatoBusqueda]:
    """Lo que dio el buscador para un texto que no resultó ser el modelo de nada (DEC-366): un
    nombre ("taladro Milwaukee") o un modelo mal escrito. Un código de barras no se adivina."""
    sin_encontrar = {
        i.texto for i in items if i.tipo is TipoItem.MODELO and i.texto not in encontrados
    }
    return [
        d
        for d in datos
        if d.pedido in sin_encontrar and _coincidencia(d.observacion, items) is None
    ]


def _se_puede_elegir(dato: DatoBusqueda) -> bool:
    """Trae con qué pedirlo exacto: su modelo o su código de barras."""
    return dato.observacion.gtin_valido or bool(normalizar_modelo(dato.observacion.model or ""))


# --- Motor -----------------------------------------------------------------------------


def armar_opciones(
    solicitud: SolicitudCliente,
    datos: Sequence[DatoBusqueda],
    estados: Mapping[str, EstadoComercio],
    ahora: dt.datetime,
    configuracion: Configuracion,
) -> ListaDeOpciones:
    """Arma la lista de RN-011 v2 (D1 a D6) con los ``datos`` de la búsqueda y el estado de
    cada comercio (``estados``: comercio → ``EstadoComercio``, del planificador, T73).

    Los ``datos`` los elige el servicio (1 h o menos, design.md §1): el motor no filtra por
    antigüedad, solo la usa para la confianza en tienda física."""
    if not isinstance(solicitud, SolicitudCliente):
        raise TypeError("se esperaba la SolicitudCliente")
    if not isinstance(configuracion, Configuracion):
        raise TypeError("se esperaba la Configuracion")
    busqueda = configuracion.client_search
    if busqueda is None:
        raise ValueError('la búsqueda por artículo necesita la configuración "4" (client_search)')
    if not isinstance(ahora, dt.datetime) or ahora.utcoffset() is None:
        raise TypeError("ahora debe ser un datetime con desfase")
    for dato in datos:
        if not isinstance(dato, DatoBusqueda):
            raise TypeError("cada dato debe ser un DatoBusqueda")
    for comercio, estado in estados.items():
        if not isinstance(estado, EstadoComercio):
            raise TypeError(f"el estado de {comercio} debe ser un EstadoComercio")

    items = tuple(item_de(texto) for texto in solicitud.items)
    tasa_pct = tasa_impuesto_pct(solicitud, busqueda)
    pares: list[tuple[Opcion, DatoBusqueda]] = []
    for dato in datos:
        opcion = _opcion(dato, solicitud, items, ahora, configuracion, tasa_pct)
        if opcion is not None:
            pares.append((opcion, dato))
    encontrados = {o.item for o, _ in pares if o.item is not None}
    for dato in _candidatas(datos, items, encontrados):
        opcion = _opcion(dato, solicitud, items, ahora, configuracion, tasa_pct, candidata=True)
        if opcion is not None:
            pares.append((opcion, dato))
    pares = _marcar_modelos_ambiguos(pares)

    disponibles_sin_calidad = [o for o, _ in pares if o.grupo is Grupo.DISPONIBLE]
    con_calidad = [
        (dataclasses.replace(o, calidad=_calidad(o, d, disponibles_sin_calidad, configuracion)))
        for o, d in pares
    ]
    disponibles = sorted((o for o in con_calidad if o.grupo is Grupo.DISPONIBLE), key=_orden)
    otras = sorted((o for o in con_calidad if o.grupo is Grupo.OTRA), key=_orden)
    if disponibles:
        disponibles[0] = dataclasses.replace(disponibles[0], recomendada=True)

    con_opciones = {o.comercio for o in con_calidad}
    sin_opciones = {c: e.texto for c, e in estados.items() if c not in con_opciones}

    if disponibles:
        resultado = Resultado.CON_OPCIONES
    elif not encontrados and any(_se_puede_elegir(d) for _, d in pares):
        resultado = Resultado.POR_ELEGIR
    elif otras:
        resultado = Resultado.SIN_DISPONIBLES
    else:
        resultado = Resultado.SIN_RESULTADOS

    recomendada = disponibles[0] if disponibles else None
    sugerida = None
    costos = None
    if recomendada is not None:
        sugerida = (
            Modalidad.BUY_AND_DELIVER
            if recomendada.modo_compra in _COMPRA_Y_ENTREGA
            else Modalidad.LINK_ONLY
        )
        costos = _costos_aparte(recomendada, solicitud.modality, sugerida, configuracion)

    return ListaDeOpciones(
        resultado=resultado,
        disponibles=tuple(disponibles),
        otras=tuple(otras),
        par=_par(disponibles, otras, solicitud.quantity, busqueda, tasa_pct),
        comercios_sin_opciones=sin_opciones,
        ahorro=disponibles[1].total - disponibles[0].total if len(disponibles) > 1 else None,
        modalidad_capturada=solicitud.modality,
        modalidad_sugerida=sugerida,
        costos_aparte=costos,
        tasa_impuesto_pct=tasa_pct,
        aviso=AVISO_REPETIR if resultado is Resultado.SIN_DISPONIBLES else None,
    )
