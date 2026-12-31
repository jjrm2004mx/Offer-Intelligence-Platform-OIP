"""Del formulario a una configuración nueva (CMP-89; DEC-361).

``editar`` toma lo que Jesús escribió en una sección, lo valida campo por campo con los límites del
catálogo, revisa que los valores tengan sentido juntos y arma la configuración nueva con el mismo
esquema del archivo (``configuracion_de_datos``). Un valor que no cambia conserva el que ya estaba,
así que guardar sin tocar nada no cambia nada.

Cada mensaje de error dice qué está mal y cómo arreglarlo; ninguno repite lo escrito.

``con_los_valores_de`` vuelve a los valores de otra versión y ``solo_lo_cambiado`` separa lo que
Jesús tocó de lo que solo venía en la página, por si alguien guardó mientras editaba.

Nombres del formulario: la ruta del parámetro. Un interruptor y una lista de casillas llevan
además un campo oculto vacío con su nombre, para distinguir "apagado" de "no vino". En una
colección, ``<ruta>.<clave>.quitar`` quita un renglón y ``<ruta>.+<n>.…`` agrega uno.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from oip.catalogos import Nivel
from oip.configurable.catalogo import (
    Campo,
    Coleccion,
    Ruta,
    Seccion,
    Tipo,
    clave_de,
    secciones,
    valor_en,
)
from oip.configuracion import (
    Configuracion,
    ConfiguracionVersionada,
    ErrorConfiguracion,
    configuracion_de_datos,
    datos_de_configuracion,
)

__all__ = [
    "CLAVE_NUEVA",
    "MESES",
    "Edicion",
    "Formulario",
    "como_texto",
    "con_los_valores_de",
    "editar",
    "es_distinto",
    "escrito_en",
    "fuera_de_orden",
    "leido",
    "solo_lo_cambiado",
]

Formulario = Mapping[str, Sequence[str]]

#: Nombre del campo con la clave de un renglón nuevo (``stores.+1.clave``).
CLAVE_NUEVA = "clave"
MESES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)

_MILES = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?")
_NUMERO = re.compile(r"[0-9]+(?:\.[0-9]+)?|\.[0-9]+")
_COMA_DECIMAL = re.compile(r"[0-9]+,[0-9]+")
_HORA = re.compile(r"((?:[01][0-9]|2[0-3]):[0-5][0-9])(?::[0-5][0-9])?")
_DE_FECHA = re.compile(r"[0-9]{1,2}")
_GTIN = re.compile(r"[0-9]{8,14}")
_MAX_RENGLONES = 500
_MAX_TEXTO = 120
_DECIMALES = 2


class _Invalido(ValueError):
    """Un valor que no se puede usar, con su mensaje para la pantalla."""


@dataclass(frozen=True, slots=True)
class Edicion:
    """El resultado de leer el formulario. ``configuracion`` es ``None`` si hay errores;
    ``errores`` va por nombre de campo y ``generales`` son los que no son de un solo campo."""

    escrito: Formulario
    errores: Mapping[str, str] = field(default_factory=dict)
    generales: tuple[str, ...] = ()
    configuracion: ConfiguracionVersionada | None = None

    @property
    def valida(self) -> bool:
        return self.configuracion is not None


# --- Del valor al texto ----------------------------------------------------------------------


def _decimal(valor: Decimal | int) -> str:
    texto = format(Decimal(valor), "f")
    return texto.rstrip("0").rstrip(".") if "." in texto else texto


def _producto(p: Mapping[str, Any]) -> str:
    return " | ".join(str(p[k]) for k in ("gtin", "brand", "model") if p.get(k) is not None)


def _nombre(p: Mapping[str, Any]) -> str:
    """Un producto en una frase: ``Marca Modelo`` y, si no los tiene, su código de barras."""
    return " ".join(str(p[k]) for k in ("brand", "model") if p.get(k) is not None) or str(p["gtin"])


def como_texto(campo: Campo, valor: Any) -> tuple[str, ...]:
    """El valor como se escribe en el formulario: uno o varios textos."""
    if valor is None:
        return ()
    match campo.tipo:
        case Tipo.PORCENTAJE | Tipo.DECIMAL:
            return (_decimal(valor),)
        case Tipo.MONTO:
            texto = _decimal(valor)
            _, _, decimales = texto.partition(".")
            return (texto if len(decimales) > _DECIMALES else f"{Decimal(valor):,.2f}",)
        case Tipo.ENTERO:
            return (f"{valor:,}",)
        case Tipo.SI_NO:
            return ("si",) if valor else ()
        case Tipo.VARIAS | Tipo.HORAS:
            return tuple(str(v) for v in valor)
        case Tipo.LISTA:
            return ("\n".join(valor),)
        case Tipo.PRODUCTOS:
            return ("\n".join(_producto(p) for p in valor),)
        case Tipo.DIA:
            mes, dia = str(valor).split("-")
            return (str(int(mes)), str(int(dia)))
        case Tipo.FECHA:
            return (valor.isoformat(),)
        case _:
            return (str(valor),)


def leido(campo: Campo, valor: Any) -> str:
    """El valor como se lee en una frase: ``70 %``, ``$10.00``, ``48 h``, ``Sí``. El número y su
    unidad nunca quedan en renglones distintos."""
    if valor is None:
        return "Sin dato"
    match campo.tipo:
        case Tipo.MONTO:
            texto = _decimal(valor)
            _, _, decimales = texto.partition(".")
            return f"${Decimal(valor):,}" if len(decimales) > _DECIMALES else f"${valor:,.2f}"
        case Tipo.SI_NO:
            return "Sí" if valor else "No"
        case Tipo.OPCION | Tipo.VARIAS:
            rotulos = dict(campo.opciones)
            elegidos = valor if campo.tipo is Tipo.VARIAS else (valor,)
            return ", ".join(rotulos.get(str(v), str(v)) for v in elegidos) or "Ninguno"
        case Tipo.HORAS:
            return " y ".join(valor)
        case Tipo.LISTA | Tipo.PRODUCTOS:
            nombres = [v if isinstance(v, str) else _nombre(v) for v in valor]
            resto = len(nombres) - 3
            return (", ".join(nombres[:3]) + (f" y {resto} más" if resto > 0 else "")) or "Ninguno"
        case Tipo.DIA:
            mes, dia = str(valor).split("-")
            return f"{int(dia)} de {MESES[int(mes) - 1]}"
        case Tipo.FECHA:
            return f"{valor.day} de {MESES[valor.month - 1]} de {valor.year}"
        case Tipo.ENTERO:
            return f"{valor:,}\u00a0{campo.unidad}".rstrip()
        case Tipo.PORCENTAJE | Tipo.DECIMAL:
            return f"{_decimal(valor)}\u00a0{campo.unidad}".rstrip()
        case _:
            return str(valor)


# --- Del texto al valor ----------------------------------------------------------------------


def _numero(texto: str) -> Decimal:
    limpio = re.sub(r"[\s$%\u00a0]", "", texto)
    if limpio.startswith("-"):
        raise _Invalido("No puede ser negativo.")
    if _MILES.fullmatch(limpio):
        limpio = limpio.replace(",", "")
    if _COMA_DECIMAL.fullmatch(limpio):
        raise _Invalido("Usa punto para los decimales, por ejemplo 12.5.")
    if not _NUMERO.fullmatch(limpio) or len(limpio) > 15:
        raise _Invalido("Escribe un número.")
    return Decimal(limpio)


def _en_limites(campo: Campo, valor: Decimal) -> Decimal:
    minimo, maximo = campo.minimo, campo.maximo
    if minimo is None or maximo is None or minimo <= valor <= maximo:
        return valor
    raise _Invalido(f"Debe estar entre {leido(campo, minimo)} y {leido(campo, maximo)}.")


def _cantidad(campo: Campo, texto: str) -> Decimal | int:
    valor = _numero(texto)
    if campo.tipo is Tipo.ENTERO:
        if valor != valor.to_integral_value():
            raise _Invalido("Escribe un número entero, sin decimales.")
        return int(_en_limites(campo, valor))
    if len(_decimal(valor).partition(".")[2]) > _DECIMALES:
        raise _Invalido("Usa como máximo dos decimales.")
    return _en_limites(campo, valor)


def _renglones(texto: str) -> list[str]:
    lineas = [" ".join(linea.split()) for linea in texto.splitlines()]
    lineas = [linea for linea in lineas if linea]
    if len(lineas) > _MAX_RENGLONES:
        raise _Invalido(f"Son demasiados: caben {_MAX_RENGLONES}.")
    if any(len(linea) > _MAX_TEXTO for linea in lineas):
        raise _Invalido(f"Un renglón es muy largo: caben {_MAX_TEXTO} letras.")
    vistos: set[str] = set()
    for linea in lineas:
        if linea.casefold() in vistos:
            raise _Invalido("Hay un renglón repetido.")
        vistos.add(linea.casefold())
    return lineas


def _productos(texto: str) -> list[dict[str, str]]:
    salida: list[dict[str, str]] = []
    for numero, linea in enumerate(_renglones(texto), start=1):
        partes = [p.strip() for p in linea.split("|")]
        producto: dict[str, str] = {}
        if _GTIN.fullmatch(partes[0].replace(" ", "")):
            producto["gtin"] = partes.pop(0).replace(" ", "")
        if partes:
            if len(partes) != 2 or not all(partes):
                raise _Invalido(
                    f"Renglón {numero}: escribe el código de barras, o la marca y el modelo "
                    "separados por |."
                )
            producto["brand"], producto["model"] = partes
        salida.append(producto)
    return salida


def _horas(campo: Campo, textos: Sequence[str]) -> list[str]:
    leidas = [_HORA.fullmatch(t.strip()) for t in textos if t.strip()]
    if not all(leidas):
        raise _Invalido("Escribe la hora como 08:00.")
    horas = sorted({hora[1] for hora in leidas if hora is not None})
    if not horas:
        raise _Invalido("Deja al menos una hora.")
    if campo.maximo is not None and len(horas) > campo.maximo:
        raise _Invalido(f"Caben {campo.maximo} horas.")
    return horas


def _dia(textos: Sequence[str]) -> str:
    if len(textos) != 2 or not all(_DE_FECHA.fullmatch(t.strip()) for t in textos):
        raise _Invalido("Elige el mes y el día.")
    mes, dia = (int(t) for t in textos)
    try:
        date(2024, mes, dia)  # bisiesto: admite el 29 de febrero
    except ValueError:
        raise _Invalido("Ese día no existe en ese mes.") from None
    return f"{mes:02d}-{dia:02d}"


def _opciones(campo: Campo, textos: Sequence[str]) -> list[str]:
    conocidas = [valor for valor, _ in campo.opciones]
    elegidas = {t for t in textos if t}
    if not elegidas <= set(conocidas):
        raise _Invalido("Elige una de las opciones.")
    if not elegidas:
        raise _Invalido("Elige al menos una.")
    return [v for v in conocidas if v in elegidas]


def _leer(campo: Campo, textos: Sequence[str], actual: Any) -> Any:
    """El valor de un campo a partir de lo escrito. Levanta ``_Invalido`` con su mensaje."""
    primero = textos[-1].strip() if textos else ""
    match campo.tipo:
        case Tipo.SI_NO:
            return "si" in textos
        case Tipo.VARIAS:
            return _opciones(campo, textos)
        case Tipo.HORAS:
            return _horas(campo, textos)
        case Tipo.DIA:
            return _dia(textos)
        case Tipo.LISTA:
            return _renglones(primero and textos[-1])
        case Tipo.PRODUCTOS:
            return _productos(primero and textos[-1])
    if not primero:
        if campo.opcional:
            return None
        raise _Invalido("Falta este valor.")
    match campo.tipo:
        case Tipo.OPCION:
            (elegida,) = _opciones(campo, (primero,))
            return int(elegida) if isinstance(actual, int) else elegida
        case Tipo.FECHA:
            try:
                return date.fromisoformat(primero)
            except ValueError:
                raise _Invalido("Escribe una fecha válida.") from None
        case Tipo.TEXTO:
            texto = " ".join(primero.split())
            if len(texto) > _MAX_TEXTO:
                raise _Invalido(f"Es muy largo: caben {_MAX_TEXTO} letras.")
            return texto
        case _:
            return _cantidad(campo, primero)


def _claves(campo: Campo) -> tuple[str, ...]:
    """Los nombres del formulario de un campo: uno, o el mes y el día."""
    if campo.tipo is Tipo.DIA:
        return f"{campo.clave}.mes", f"{campo.clave}.dia"
    return (campo.clave,)


def escrito_en(formulario: Formulario, campo: Campo) -> Sequence[str] | None:
    """Lo escrito en un campo; ``None`` si no vino en el formulario."""
    if campo.tipo is Tipo.DIA:
        partes = [formulario.get(clave) for clave in _claves(campo)]
        return None if None in partes else [p[-1] for p in partes if p]
    return formulario.get(campo.clave)


def es_distinto(campo: Campo, textos: Sequence[str], actual: Any) -> bool:
    """Si lo escrito ya no es el valor guardado (``70.0`` y ``70`` son el mismo)."""
    try:
        return bool(_leer(campo, textos, actual) != actual)
    except _Invalido:
        return True


def _poner(datos: Any, ruta: Ruta, valor: Any) -> None:
    for parte in ruta[:-1]:
        if isinstance(datos, dict) and datos.get(parte) is None:
            datos[parte] = {}  # una sección opcional que todavía no estaba
        datos = datos[parte]
    if valor is None and isinstance(datos, dict):
        datos.pop(ruta[-1], None)  # opcional sin valor: la clave se omite (DEC-234 punto 7)
    else:
        datos[ruta[-1]] = valor


# --- Colecciones -----------------------------------------------------------------------------


def _editar_coleccion(
    c: Coleccion, formulario: Formulario, datos: dict[str, Any], errores: dict[str, str]
) -> None:
    base = clave_de(c.ruta)
    renglones = dict(valor_en(datos, c.ruta) or {})
    for clave in c.claves:
        if formulario.get(f"{base}.{clave}.quitar"):
            renglones.pop(clave, None)
    _poner(datos, c.ruta, renglones)
    for n in range(1, c.nuevas + 1):
        prefijo = f"{base}.+{n}"
        clave = (formulario.get(f"{prefijo}.{CLAVE_NUEVA}") or [""])[-1].strip().lower()
        textos = {
            campo.clave: formulario.get(f"{prefijo}.{campo.clave}" if campo.clave else prefijo, [])
            for campo in c.campos
        }
        lleno = any(
            t.strip()
            for campo in c.campos
            if campo.tipo is not Tipo.OPCION
            for t in textos[campo.clave]
        )
        if not clave:
            if lleno:
                errores[f"{prefijo}.{CLAVE_NUEVA}"] = f"Falta: {c.encabezado.lower()}."
            continue
        if not re.fullmatch(c.patron, clave):
            errores[f"{prefijo}.{CLAVE_NUEVA}"] = f"Escríbelo como {c.ejemplo}."
            continue
        if clave in renglones:
            errores[f"{prefijo}.{CLAVE_NUEVA}"] = "Ya está en la lista."
            continue
        nuevo: dict[str, Any] = {}
        for campo in c.campos:
            nombre = f"{prefijo}.{campo.clave}" if campo.clave else prefijo
            try:
                valor = _leer(campo, textos[campo.clave], None)
            except _Invalido as error:
                errores[nombre] = str(error)
                continue
            if c.escalar:
                renglones[clave] = valor
            elif valor is not None:
                nuevo[clave_de(campo.ruta)] = valor
        if not c.escalar:
            renglones[clave] = nuevo


# --- Que los valores tengan sentido juntos ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Orden:
    """Dos valores que van en orden: ``menor`` no pasa de ``mayor``; con ``estricto`` tampoco lo
    iguala. ``de_menor`` y ``de_mayor`` los nombran dentro del mensaje del otro."""

    menor: str
    mayor: str
    de_menor: str
    de_mayor: str
    estricto: bool = False


_CONFIANZA = "levels.confidence"
_RANKING = "amazon.sale_days_by_rank"

_EMPIEZA, _TERMINA = "acquisition.worker.start_hour", "acquisition.worker.end_hour"

_ORDENES: tuple[_Orden, ...] = (
    _Orden(
        "discount_quality.discard_below_pct",
        "discount_quality.reference_only_below_pct",
        "el corte para descartar",
        "el de solo referencia",
    ),
    _Orden(
        "price_reference.sufficient_history_days",
        "price_reference.sufficient_history_observations",
        "los días distintos que pides",
        "los precios necesarios",
    ),
    *(
        orden
        for tipo in ("normal", "clearance")
        for orden in (
            _Orden(
                f"{_CONFIANZA}.{tipo}.exact_high_max_hours",
                f"{_CONFIANZA}.{tipo}.no_number_medium_max_hours",
                "las horas de confianza alta",
                "las de confianza media",
            ),
            _Orden(
                f"{_CONFIANZA}.{tipo}.no_number_medium_max_hours",
                f"{_CONFIANZA}.{tipo}.max_age_hours",
                "las horas de confianza media",
                "las de confianza baja",
            ),
        )
    ),
    _Orden(
        f"{_RANKING}.fast_below_rank",
        f"{_RANKING}.medium_up_to_rank",
        "el ranking de la venta rápida",
        "el de la venta media",
    ),
    _Orden(
        f"{_RANKING}.fast_days",
        f"{_RANKING}.medium_days",
        "los días de la venta rápida",
        "los de la venta media",
    ),
    _Orden(
        f"{_RANKING}.medium_days",
        f"{_RANKING}.slow_days",
        "los días de la venta media",
        "los de la venta lenta",
    ),
    _Orden(
        "amazon.first_purchase_cap.units",
        "amazon.first_purchase_cap.boosted_units",
        "el tope normal",
        "el tope de los mejores casos",
    ),
    _Orden(
        "local_sale.demand.days_per_unit_high",
        "local_sale.demand.days_per_unit_medium",
        "los días con demanda alta",
        "los días con demanda media",
    ),
    _Orden(
        "records.local_recalibration.high_max_days",
        "records.local_recalibration.medium_max_days",
        "los días de la demanda alta",
        "los de la demanda media",
        estricto=True,
    ),
    _Orden(
        "records.store_history.failures_to_downgrade",
        "records.store_history.last_n",
        "las fallas que bajan la confianza",
        "las visitas que se miran",
    ),
    _Orden(
        "trips.zones.zone1_max_km",
        "trips.zones.zone2_max_km",
        "la distancia de la Zona 1",
        "la de la Zona 2",
        estricto=True,
    ),
    _Orden(
        "trips.call.min_profit_medium",
        "trips.call.min_profit",
        "la ganancia con confianza media",
        "la que pide llamar siempre",
    ),
    _Orden(
        _EMPIEZA,
        _TERMINA,
        "la hora en que empieza",
        "la hora en que termina",
        estricto=True,
    ),
)


def _ordenes_de_consultas(datos: Mapping[str, Any]) -> Iterator[_Orden]:
    """Lo reservado para clientes, en cada comercio que se lee por un servicio externo."""
    fuentes = valor_en(datos, ("acquisition", "tracking", "sources")) or {}
    for comercio in fuentes:
        base = f"acquisition.tracking.sources.{comercio}"
        yield _Orden(
            f"{base}.client_reserve",
            f"{base}.daily_cap",
            "las reservadas para tus clientes",
            "las consultas del día",
            estricto=True,
        )


def _ordenes_de_niveles() -> Iterator[tuple[str, str, str, str]]:
    """``(menor, mayor, nombre del menor, nombre del mayor)`` de los mínimos de cada nivel."""
    niveles = list(Nivel)
    for arriba, abajo in zip(niveles, niveles[1:], strict=False):
        for parametro in ("min_real_discount_pct", "min_adjusted_margin_pct"):
            yield (
                f"levels.thresholds.{abajo.value}.{parametro}",
                f"levels.thresholds.{arriba.value}.{parametro}",
                *(n.value.replace("_", " ").capitalize() for n in (abajo, arriba)),
            )


def _ordenes_de_precios(datos: dict[str, Any]) -> Iterator[_Orden]:
    """El precio mínimo de cada comercio no pasa de su máximo (DEC-384)."""
    for comercio in valor_en(datos, ("acquisition", "discovery")) or {}:
        base = f"acquisition.discovery.{comercio}"
        yield _Orden(
            f"{base}.min_price", f"{base}.max_price", "el precio mínimo", "el precio máximo"
        )


def _incoherencias(
    datos: dict[str, Any], campos: Mapping[str, Campo], cambiados: set[str]
) -> Iterator[tuple[str, str]]:
    """``(campo, mensaje)`` de los valores que no van en orden. El mensaje queda en el campo que
    se cambió; si se cambiaron los dos, en el mayor."""

    def pareja(menor: str, mayor: str, estricto: bool) -> tuple[bool, str, str] | None:
        """Si el mensaje va en el menor y cómo se lee cada valor; ``None`` si van en orden."""
        if menor not in campos or mayor not in campos:
            return None
        a, b = (valor_en(datos, campos[c].ruta) for c in (menor, mayor))
        if a is None or b is None or (a < b if estricto else a <= b):
            return None
        en_el_menor = menor in cambiados and mayor not in cambiados
        return en_el_menor, leido(campos[menor], a), leido(campos[mayor], b)

    for menor, mayor, abajo, arriba in _ordenes_de_niveles():
        if (caso := pareja(menor, mayor, False)) is None:
            continue
        en_el_menor, a, b = caso
        if en_el_menor:
            yield menor, f"No puede pedir más que {arriba} ({b})."
        else:
            yield mayor, f"No puede pedir menos que {abajo} ({a})."
    for orden in (*_ORDENES, *_ordenes_de_consultas(datos), *_ordenes_de_precios(datos)):
        if (caso := pareja(orden.menor, orden.mayor, orden.estricto)) is None:
            continue
        en_el_menor, a, b = caso
        igual = "" if orden.estricto else "igual o "
        if en_el_menor:
            yield orden.menor, f"Debe ser {igual}menor que {orden.de_mayor} ({b})."
        else:
            yield orden.mayor, f"Debe ser {igual}mayor que {orden.de_menor} ({a})."
    if _EMPIEZA in campos:  # el horario de la PC va completo o vacío
        horas = {k: valor_en(datos, campos[k].ruta) for k in (_EMPIEZA, _TERMINA)}
        if len(vacias := [k for k, hora in horas.items() if hora is None]) == 1:
            yield vacias[0], "Falta esta hora. Para no cambiar el horario, deja vacías las dos."
    pesos = valor_en(datos, ("shipping", "weight_bands")) or []
    for i in range(1, len(pesos)):
        anterior, este = (f"shipping.weight_bands.{n}.max_kg" for n in (i - 1, i))
        if (caso := pareja(anterior, este, True)) is None:
            continue
        en_el_menor, a, b = caso
        if en_el_menor:
            yield anterior, f"Debe ser menor que el del rango siguiente ({b})."
        else:
            yield este, f"Debe ser mayor que el del rango anterior ({a})."


def fuera_de_orden(configuracion: Configuracion) -> tuple[str, ...]:
    """Lo que las pantallas no dejarían guardar en una configuración completa, en renglones como
    ``Comprar ya: descuento real mínimo: No puede pedir menos que Muy recomendable (70 %).``"""
    datos = datos_de_configuracion(configuracion)
    campos = {c.clave: c for s in secciones(configuracion) for c in s.campos()}
    return tuple(
        f"{campos[clave].nombre}: {mensaje}"
        for clave, mensaje in _incoherencias(datos, campos, set())
    )


def _ajustar(datos: dict[str, Any]) -> None:
    """Lo que depende de otro valor y no se pregunta: arriba del último peso, se cotiza."""
    pesos = valor_en(datos, ("shipping", "weight_bands"))
    if pesos:
        datos["shipping"]["quote_above_kg"] = pesos[-1]["max_kg"]
    externos = valor_en(datos, ("acquisition", "tracking", "sources")) or {}
    keepa = valor_en(datos, ("acquisition", "amazon", "source")) is not None
    for codigo, comercio in datos["retailers"].items():
        if "active" not in comercio:
            continue  # esquemas "1" y "2"
        # Encendido y con servicio externo, nunca se consulta directo con la IP de casa (DEC-355).
        if comercio["active"] and (keepa if comercio["amazon_listing"] else codigo in externos):
            comercio["access_mode"] = "api"
        comercio.setdefault("terms_reviewed_on", None)  # siempre va escrita, aunque no haya


def _sin_terminos(
    seccion: Seccion, datos: Mapping[str, Any], hoy: date | None
) -> Iterator[tuple[str, str]]:
    """Un comercio encendido necesita la fecha en que se revisaron sus términos (RN-010 §4.4)."""
    for campo in seccion.campos():
        if campo.ruta[0] != "retailers" or campo.ruta[-1] != "terms_reviewed_on":
            continue
        fecha = valor_en(datos, campo.ruta)
        if fecha is not None and hoy is not None and fecha > hoy:
            yield campo.clave, "Esa fecha todavía no llega."
        elif fecha is None and valor_en(datos, (*campo.ruta[:-1], "active")):
            yield campo.clave, "Falta la fecha en que revisaste sus términos para encenderlo."


# --- Editar ----------------------------------------------------------------------------------


def _del_esquema(
    error: ErrorConfiguracion, conocidos: set[str]
) -> tuple[dict[str, str], list[str]]:
    """Los errores del esquema, cada uno en su campo; los demás, generales."""
    por_campo: dict[str, str] = {}
    generales: list[str] = []
    for mensaje in error.errores:
        ruta, _, _ = mensaje.partition(":")
        if ruta in conocidos:
            por_campo[ruta] = "Este valor no se puede usar."
        else:
            generales.append(f"El conjunto no es válido ({ruta}).")
    return por_campo, generales


def editar(
    seccion: Seccion,
    base: Configuracion,
    formulario: Formulario,
    version: str,
    origen: str,
    *,
    hoy: date | None = None,
) -> Edicion:
    """La configuración ``base`` con lo escrito en ``seccion``, con su ``version`` nueva. Un campo
    que no vino en el formulario se queda como está. ``hoy`` (la fecha de Jesús) es el límite de
    lo que ya tuvo que pasar."""
    datos = copy.deepcopy(datos_de_configuracion(base))
    errores: dict[str, str] = {}
    quitados = {
        (*c.ruta, clave)
        for c in seccion.colecciones()
        for clave in c.claves
        if formulario.get(f"{clave_de((*c.ruta, clave))}.quitar")
    }
    campos = [f for f in seccion.campos() if not any(f.ruta[: len(q)] == q for q in quitados)]
    cambiados: set[str] = set()
    for campo in campos:
        textos = escrito_en(formulario, campo)
        if textos is None:
            continue
        actual = valor_en(datos, campo.ruta)
        try:
            valor = _leer(campo, textos, actual)
        except _Invalido as error:
            errores[campo.clave] = str(error)
            continue
        if valor != actual:
            _poner(datos, campo.ruta, valor)
            cambiados.add(campo.clave)
    for coleccion in seccion.colecciones():
        _editar_coleccion(coleccion, formulario, datos, errores)
    _ajustar(datos)
    if not errores:
        for clave, mensaje in _incoherencias(datos, {f.clave: f for f in campos}, cambiados):
            errores.setdefault(clave, mensaje)
        for clave, mensaje in _sin_terminos(seccion, datos, hoy):
            errores.setdefault(clave, mensaje)
    if errores:
        return Edicion(formulario, errores)
    try:
        nueva = configuracion_de_datos({**datos, "version": version}, origen)
    except ErrorConfiguracion as error:
        por_campo, generales = _del_esquema(error, {f.clave for f in campos})
        return Edicion(formulario, por_campo, tuple(dict.fromkeys(generales)))
    return Edicion(formulario, configuracion=nueva)


def solo_lo_cambiado(seccion: Seccion, vista: Configuracion, formulario: Formulario) -> Formulario:
    """Del formulario, solo lo que ya no es igual a ``vista``, la configuración que se estaba
    viendo: con eso, un cambio que otra pestaña guardó en otro campo no se deshace."""
    datos = datos_de_configuracion(vista)
    propios: dict[str, Sequence[str]] = {}
    de_campos: set[str] = set()
    for campo in seccion.campos():
        de_campos.update(_claves(campo))
        textos = escrito_en(formulario, campo)
        if textos is not None and es_distinto(campo, textos, valor_en(datos, campo.ruta)):
            propios.update({clave: formulario[clave] for clave in _claves(campo)})
    # Lo demás son los renglones que se agregan o se quitan: siempre son de quien edita.
    return {**{k: v for k, v in formulario.items() if k not in de_campos}, **propios}


# --- Volver a otra versión -------------------------------------------------------------------


def _hasta_la_lista(ruta: Ruta) -> Ruta:
    """Los tramos de un peso o de una comisión se copian completos, no uno por uno."""
    return next((ruta[:i] for i, parte in enumerate(ruta) if isinstance(parte, int)), ruta)


def con_los_valores_de(
    anterior: Configuracion, actual: Configuracion, version: str, origen: str
) -> ConfiguracionVersionada:
    """La configuración ``actual`` con los valores del catálogo que tenía ``anterior``.

    Lo que no se cambia desde el tablero se queda como está, y también los comercios: volver a una
    versión vieja nunca enciende ni apaga uno ni cambia cómo se consulta (RN-010; DEC-367). Eso
    siempre es un interruptor que se movió a propósito. Un parámetro que la
    versión vieja no tenía también se queda. ``ErrorConfiguracion`` si el conjunto no es válido."""
    datos = copy.deepcopy(datos_de_configuracion(actual))
    viejos = datos_de_configuracion(anterior)
    for seccion in filter(lambda s: s.regresa, secciones(actual)):
        colecciones = [c.ruta for c in seccion.colecciones()]
        sueltos = [
            campo
            for campo in seccion.campos()
            if not any(campo.ruta[: len(ruta)] == ruta for ruta in colecciones)
        ]
        opcionales = {campo.ruta for campo in sueltos if campo.opcional}
        for ruta in dict.fromkeys((*colecciones, *(_hasta_la_lista(c.ruta) for c in sueltos))):
            valor = valor_en(viejos, ruta)
            if valor is not None:
                _poner(datos, ruta, copy.deepcopy(valor))
            elif ruta in opcionales and valor_en(viejos, ruta[:-1]) is not None:
                _poner(datos, ruta, None)
    _ajustar(datos)
    return configuracion_de_datos({**datos, "version": version}, origen)
