"""El único archivo de textos de la parte C (CMP-29; guía de estilo §11; DEC-199).

Etiqueta en español de cada código de ``oip.catalogos`` y de cada comercio, "qué significa"
de cada motivo de rechazo, "por qué no conviene" de cada motivo de una evaluación, "qué la
resolvería" de cada motivo de revisión manual y los textos de pantalla. Un código desconocido se
devuelve tal cual: una pantalla nunca falla por una etiqueta que falta. No contiene lógica de
negocio.
"""

from enum import StrEnum
from types import MappingProxyType

from oip.catalogos import (
    CalidadPrecio,
    Canal,
    Categoria,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    Confianza,
    EstadoCanal,
    EstadoDisponibilidad,
    Identificacion,
    Marca,
    Motivo,
    MotivoRechazo,
    Nivel,
    Resultado,
    TipoRegistro,
    Zona,
)

__all__ = [
    "VENDEDOR",
    "SIN_SOLICITUDES",
    "RESULTADO_BUSQUEDA",
    "MODO_COMPRA",
    "MODALIDAD",
    "ESTADO_BUSQUEDA",
    "EN_LINEA",
    "CONDICION",
    "AUSENTE",
    "AVISO_DESARROLLO",
    "AVISO_MUESTRA",
    "EN_UNA_FRASE",
    "ESTADO_VACIO_OPORTUNIDADES",
    "NO_SE_PUDO_CONFIRMAR",
    "QUE_HACER_TIENDA",
    "SEGUIMIENTO_DESCUBIERTO",
    "SIN_AVISOS_DE_TIENDA",
    "SIN_DESCUBIERTOS",
    "SIN_ESPERAS",
    "SIN_TIENDAS",
    "SIN_VIAJES",
    "TITULOS",
    "clase_de_identificador",
    "comercio",
    "en_una_frase",
    "etiqueta",
    "fuente_de_precio",
    "por_que_no",
    "que_la_resolveria",
    "que_significa",
]

#: Ausencia de dato: raya larga, nunca ``0`` ni vacío (guía §11).
AUSENTE = "\u2014"

# Un mismo código puede estar en varios catálogos (``PARTICULAR``, ``DEMANDA DESCONOCIDA``);
# en ese caso la etiqueta es la misma (lo exige tests/test_t37_textos.py).
_ETIQUETAS: dict[type[StrEnum], dict[StrEnum, str]] = {
    Resultado: {
        Resultado.NIVEL_ASIGNADO: "Oportunidad",
        Resultado.SIN_NIVEL: "Sin nivel",
        Resultado.REVISION_MANUAL: "Revisión manual",
        Resultado.SOLO_REFERENCIA: "Solo referencia",
        Resultado.DESCARTADA: "Descartada",
        Resultado.RECHAZADA_VALIDACION: "Rechazada (datos inválidos)",
    },
    Nivel: {
        Nivel.COMPRAR_YA: "Comprar ya",
        Nivel.MUY_RECOMENDABLE: "Muy recomendable",
        Nivel.RECOMENDABLE: "Recomendable",
        Nivel.VIGILAR: "Vigilar",
    },
    CalidadPrecio: {
        CalidadPrecio.DESCUENTO_CUESTIONABLE: "Descuento cuestionable",
        CalidadPrecio.OFERTA_EXCEPCIONAL: "Oferta excepcional",
        CalidadPrecio.BUENA_OFERTA: "Buena oferta",
        CalidadPrecio.PRECIO_COMPETITIVO: "Precio competitivo",
        CalidadPrecio.PRECIO_NORMAL: "Precio normal",
        CalidadPrecio.NO_APLICA: "No aplica (usado)",
    },
    Confianza: {Confianza.ALTA: "Alta", Confianza.MEDIA: "Media", Confianza.BAJA: "Baja"},
    Canal: {Canal.AMAZON: "Amazon", Canal.LOCAL: "Venta local"},
    EstadoCanal: {
        EstadoCanal.DISPONIBLE: "Disponible",
        EstadoCanal.CERRADO: "Cerrado",
        EstadoCanal.POR_REVISAR: "Por revisar",
    },
    EstadoDisponibilidad: {
        EstadoDisponibilidad.IN_STOCK_CONFIRMED: "Disponible confirmada",
        EstadoDisponibilidad.IN_STOCK: "En existencia",
        EstadoDisponibilidad.LIMITED_STOCK: "Existencia limitada",
        EstadoDisponibilidad.UNCONFIRMED: "No confirmada",
        EstadoDisponibilidad.OUT_OF_STOCK: "Agotado",
        EstadoDisponibilidad.LISTED: "Publicado (particular)",
    },
    # DEC-357: la identificación del producto (RN-013) en la ficha del artículo.
    Identificacion: {
        Identificacion.CONFIRMED: "Confirmada",
        Identificacion.UNCONFIRMED: "No confirmada",
    },
    Categoria: {
        Categoria.TOOLS: "Herramientas",
        Categoria.HOME_LIGHTING: "Iluminación del hogar",
        Categoria.HOME_KITCHEN: "Hogar y cocina",
        Categoria.ELECTRONICS: "Electrónica",
        Categoria.VIDEO_GAME_CONSOLES: "Consolas de videojuegos",
        Categoria.VIDEO_GAMES: "Videojuegos",
        Categoria.TOYS: "Juguetes",
        Categoria.WATCHES: "Relojes",
        Categoria.JEWELRY: "Joyería",
        Categoria.BEAUTY: "Belleza",
    },
    Zona: {Zona.ZONA_1: "Zona 1", Zona.ZONA_2: "Zona 2", Zona.LEJOS: "Lejos"},
    TipoRegistro: {
        TipoRegistro.OBSERVATION: "Observación de precio",
        TipoRegistro.LOCAL_COMPARABLE: "Comparable local",
        TipoRegistro.LOCAL_ESTIMATE: "Estimado local",
        TipoRegistro.MSRP: "Precio de lista (MSRP)",
        TipoRegistro.LOCAL_DEMAND: "Demanda local",
        TipoRegistro.STORE_VISIT: "Visita a tienda",
        TipoRegistro.ACTUAL_RESULT: "Resultado real",
        TipoRegistro.CLIENT_REQUEST: "Solicitud de cliente",
    },
    MotivoRechazo: {
        MotivoRechazo.TIPO_DE_REGISTRO_DESCONOCIDO: "Tipo de registro desconocido",
        MotivoRechazo.CAMPO_OBLIGATORIO_FALTANTE: "Campo obligatorio faltante",
        MotivoRechazo.PRECIO_INVALIDO: "Precio inválido",
        MotivoRechazo.DOMINIO_NO_AUTORIZADO: "Dominio no autorizado",
        MotivoRechazo.CIUDAD_NO_CONFIGURADA: "Ciudad no configurada",
    },
    Motivo: {
        Motivo.EVITAR: "Evitar",
        Motivo.MERCADO_YA_BARATO: "Mercado ya barato",
        Motivo.SIN_CANAL_DISPONIBLE: "Sin canal disponible",
        Motivo.MARGEN_NEGATIVO: "Margen negativo",
        Motivo.SOLO_REFERENCIA: "Solo referencia",
        Motivo.SIN_HISTORIAL_SUFICIENTE: "Sin historial suficiente",
        Motivo.SIN_REFERENCIA_DE_USADOS: "Sin referencia de usados",
        Motivo.COINCIDENCIA_NO_CONFIRMADA: "Coincidencia no confirmada",
        Motivo.VENDEDOR_EXTERNO: "Vendedor externo",
        Motivo.PARTICULAR: "Particular",
        Motivo.RIESGO_DE_PROCEDENCIA: "Riesgo de procedencia",
        Motivo.DEMANDA_DESCONOCIDA: "Demanda desconocida",
    },
    Marca: {
        Marca.PRECIO_ANTES_INFLADO: "Precio antes inflado",
        Marca.DESCUENTO_ANUNCIADO_NO_COMPROBADO: "Descuento anunciado no comprobado",
        Marca.DEMANDA_A_LA_BAJA: "Demanda a la baja",
        Marca.COMPETENCIA_MAS_BARATA: "Competencia más barata",
        Marca.SIN_OFERTA_HOY: "Sin oferta hoy",
        Marca.MATERIAL_PELIGROSO: "Material peligroso",
        Marca.REVISAR_RETIROS: "Revisar retiros",
        Marca.SIN_COMPARABLES_LOCALES: "Sin comparables locales",
        Marca.CONFIANZA_BAJA: "Confianza baja",
        Marca.ESTIMADO: "Estimado",
        Marca.MARGEN_ESTIMADO: "Margen estimado",
        Marca.EMPAQUE_POR_CONFIRMAR: "Empaque por confirmar",
    },
    CausaCanalCerrado: {
        CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON: "Sin precio de venta en Amazon",
        CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON: "Demanda insuficiente en Amazon",
        CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON: "No vendible en Amazon (por ahora)",
        CausaCanalCerrado.COMISION_DESCONOCIDA: "Comisión desconocida",
        CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA: "Tasa de devolución desconocida",
        CausaCanalCerrado.ENVIO_POR_COTIZAR: "Envío por cotizar",
        CausaCanalCerrado.PRODUCTO_NO_NUEVO: "Producto no nuevo",
        CausaCanalCerrado.SIN_ROTACION: "Sin rotación",
        CausaCanalCerrado.DEMANDA_LOCAL_BAJA: "Demanda local baja",
        CausaCanalCerrado.SIN_PRECIO_LOCAL: "Sin precio local",
    },
    CausaCanalPorRevisar: {
        CausaCanalPorRevisar.DEMANDA_DESCONOCIDA: "Demanda desconocida",
        CausaCanalPorRevisar.SIN_REFERENCIA_DE_USADOS: "Sin referencia de usados",
    },
}

#: Códigos de la parte C que viven fuera de ``oip.catalogos`` (T60): recomendación y motivo
#: del viaje (``oip.viajes.rutas``), decisión del aviso (``oip.avisos.decision``), clase del
#: mensaje y tipo de aviso de tienda (TAB-13 y TAB-19) y estado del aviso en el tablero. Van por
#: texto del código para que ``oip.lectura`` no dependa de esos módulos; un mismo código lleva
#: la misma etiqueta en todos (``EN_ESPERA``, ``NO_IR``, ``INMEDIATO``, ``RESUMEN``,
#: ``SIN_DISTANCIA``).
_ETIQUETAS_AVISOS_Y_VIAJES: dict[str, str] = {
    # Recomendación del viaje y motivo de "no ir".
    "IR": "Ir",
    "EN_ESPERA": "En espera",
    "NO_IR": "No ir",
    "SIN_DISTANCIA": "Sin distancia",
    "CONFIANZA_BAJA": "Confianza baja",
    "ESPERA_VENCIDA": "Espera vencida",
    # Decisión del aviso (design.md §6).
    "YA_NO_RECOMENDADO": "Ya no recomendado",
    "SOLO_TABLERO": "Solo en el tablero",
    "NO_AVISA_DISPONIBILIDAD": "Sin aviso: disponibilidad sin confirmar",
    "REPETIDO": "Repetido (no se avisa)",
    "INMEDIATO": "Inmediato",
    "RESUMEN": "Resumen",
    # Clase del mensaje y aviso de tienda.
    "AGRUPADO": "Agrupado",
    "TIENDA": "Aviso de tienda",
    "OPERATIVO": "Aviso operativo",
    "PRECIOS_DISTINTOS": "Precios distintos",
    # Estado del aviso en el tablero.
    "ENTREGADO": "Entregado",
    "NO_ENTREGADO": "Aviso no entregado",
    "PENDIENTE": "Por entregar",
    "ACUMULADO": "Acumulado",
}

#: La misma tabla por texto del código, para los códigos que llegan de la base.
_POR_CODIGO: dict[str, str] = {
    **_ETIQUETAS_AVISOS_Y_VIAJES,
    **{miembro.value: texto for tabla in _ETIQUETAS.values() for miembro, texto in tabla.items()},
}

#: Códigos base que llevan un dato entre paréntesis: ``ESTIMADO (peso)``.
_BASES_CON_DATO = (Marca.ESTIMADO, MotivoRechazo.CAMPO_OBLIGATORIO_FALTANTE)

#: Clases de identificador de un producto (``product_identifier.kind``), por su código.
_CLASES_DE_IDENTIFICADOR = MappingProxyType(
    {
        "gtin": "Código de barras",
        "brand_model": "Marca y modelo",
        "retailer_sku": "SKU del comercio",
        "asin": "ASIN",
    }
)

#: Comercios de PAR-02 y ``particular``, por su código.
_COMERCIOS = MappingProxyType(
    {
        "homedepot": "Home Depot",
        "walmart": "Walmart",
        "target": "Target",
        "bestbuy": "Best Buy",
        "gamestop": "GameStop",
        "nintendo": "Nintendo Store",
        "amazon": "Amazon",
        "particular": "Particular",
    }
)

# "Qué significa" de cada motivo de rechazo (mapa de pantallas §6).
_QUE_SIGNIFICA = {
    MotivoRechazo.TIPO_DE_REGISTRO_DESCONOCIDO.value: (
        "El renglón no es de ningún tipo que OIP conozca"
    ),
    MotivoRechazo.CAMPO_OBLIGATORIO_FALTANTE.value: (
        "Falta un dato obligatorio o su valor no es válido"
    ),
    MotivoRechazo.PRECIO_INVALIDO.value: "El precio es cero, negativo o no es un número",
    MotivoRechazo.DOMINIO_NO_AUTORIZADO.value: (
        "El enlace no es de un sitio autorizado para ese comercio"
    ),
    MotivoRechazo.CIUDAD_NO_CONFIGURADA.value: "La ciudad no está dada de alta",
}

# Por qué no conviene una oferta con ese motivo, dicho para decidir (DEC-360 punto 12). Sirve
# igual para una que para varias.
_POR_QUE_NO = {
    Motivo.EVITAR.value: "Está en tu lista de productos que no se compran nunca",
    Motivo.MERCADO_YA_BARATO.value: "Su descuento real es muy bajo: ya se vende casi a ese precio",
    Motivo.SIN_CANAL_DISPONIBLE.value: (
        "Falta su precio de venta en Amazon o local, o ese canal no lo admite"
    ),
    Motivo.MARGEN_NEGATIVO.value: (
        "Se perdería dinero: comprarlo y venderlo cuesta más de lo que te pagarían"
    ),
    Motivo.SOLO_REFERENCIA.value: "Su descuento real alcanza para comparar, no para comprar",
    Motivo.SIN_HISTORIAL_SUFICIENTE.value: (
        "Faltan lecturas de su precio para saber si el descuento es real"
    ),
    Motivo.SIN_REFERENCIA_DE_USADOS.value: "Falta un precio de usados con qué compararlo",
    Motivo.COINCIDENCIA_NO_CONFIRMADA.value: (
        "No es seguro que sea ese producto: falta su código, o su marca y modelo"
    ),
    Motivo.VENDEDOR_EXTERNO.value: "Lo vende un tercero, no el comercio",
    Motivo.PARTICULAR.value: "Lo vende un particular: hay que verlo en persona",
    Motivo.RIESGO_DE_PROCEDENCIA.value: "Es de lo que más se roba o se falsifica",
    Motivo.DEMANDA_DESCONOCIDA.value: "No se sabe qué tan rápido se vende en Amazon",
    Resultado.SIN_NIVEL.value: "No llega al mínimo de ningún nivel",
}

# "Qué la resolvería" de cada motivo de revisión manual (mapa de pantallas §5).
_QUE_LA_RESOLVERIA = {
    Motivo.SIN_HISTORIAL_SUFICIENTE.value: "Más días de precios: llegan solos con el seguimiento",
    Motivo.SIN_REFERENCIA_DE_USADOS.value: "Poner anuncios locales del mismo estado",
    Motivo.COINCIDENCIA_NO_CONFIRMADA.value: "Confirmar el código de barras o el modelo y la marca",
    Motivo.VENDEDOR_EXTERNO.value: "Revisar al vendedor",
    Motivo.PARTICULAR.value: "Inspección física",
    Motivo.RIESGO_DE_PROCEDENCIA.value: "Comprobante de origen",
    Motivo.DEMANDA_DESCONOCIDA.value: "Ficha de Amazon con ranking, o demanda local capturada",
}

_FUENTES_DE_PRECIO = {"historial_propio": "Historial propio"}

# --- Textos de pantalla ------------------------------------------------------------------

TITULOS = MappingProxyType(
    {
        "inicio": "Inicio",
        "oportunidades": "Oportunidades",
        "articulos": "Artículos",
        "revision_manual": "Revisión manual",
        "cargas": "Cargas",
        "detalle": "Cómo se evaluó",
        "viajes": "Viajes",
        "tiendas": "Tiendas",
        "descubiertos": "Descubiertos",
        "solicitudes": "Solicitudes",
        "compras": "Compras",
        "configuracion": "Configuración",
    }
)

#: Seguimiento de un producto descubierto (TAB-29; DEC-355, T77), en el orden de la lista.
SEGUIMIENTO_DESCUBIERTO = MappingProxyType(
    {
        "HISTORICO": "Ya no aparece en las ofertas",
        "CON_OBSERVACION": "Con observación",
        "EN_SEGUIMIENTO": "En seguimiento",
        "PASA_FILTRO": "Espera que SerpApi confirme su precio",
        "NO_PASA": "No llega al descuento mínimo",
        "FUERA_DE_PRECIO": "Fuera de tu rango de precio",
        "SIN_CATEGORIA": "Sin categoría de OIP: no se evalúa",
    }
)
SIN_DESCUBIERTOS = "Sin productos descubiertos todavía"

# --- Solicitudes (T74; parte D) --------------------------------------------------------------
# Textos de la búsqueda por artículo que el tablero muestra (RN-011 v2; DEC-351 19). Van aparte
# de ``_ETIQUETAS``: sus códigos (``new``, ``tienda``, ``LISTA``) son de la parte D y no deben
# cambiar la etiqueta de un código igual de otro catálogo.

#: Estado de una búsqueda (TAB-30).
ESTADO_BUSQUEDA = MappingProxyType(
    {"BUSCANDO": "Buscando", "PARCIAL": "Parcial (pasó la hora)", "LISTA": "Lista"}
)
#: Resultado de la lista (``oip.busqueda.modelos.Resultado``).
RESULTADO_BUSQUEDA = MappingProxyType(
    {
        "CON_OPCIONES": "Con opciones disponibles",
        "POR_ELEGIR": "Elige el artículo",
        "SIN_DISPONIBLES": "Sin opciones disponibles",
        "SIN_RESULTADOS": "Sin resultados, revisar el modelo",
    }
)
#: Modalidad de la solicitud (RN-011 v2 §4.5).
MODALIDAD = MappingProxyType(
    {"link_only": "Solo enlace", "buy_and_deliver": "Jesús compra y entrega"}
)
#: Estado del artículo (RN-014).
CONDICION = MappingProxyType(
    {
        "new": "Nuevo",
        "open_box": "Caja abierta",
        "refurbished": "Reacondicionado",
        "used": "Usado",
        "for_parts": "Para piezas",
    }
)
#: Cómo se compra la opción.
MODO_COMPRA = MappingProxyType(
    {
        "envio": "En línea",
        "recoleccion": "Recoger en tienda",
        "tienda": "Tienda física",
        "particular": "Particular",
    }
)
#: Quién vende.
VENDEDOR = MappingProxyType(
    {
        "comercio": "El comercio",
        "externo": "Vendedor externo",
        "particular": "Particular",
        "desconocido": "Desconocido",
    }
)
#: Demanda local capturada (RN-017) y a qué se refiere una disponibilidad; en la ficha del
#: artículo (DEC-360).
DEMANDA_LOCAL = MappingProxyType({"high": "Alta", "medium": "Media", "low": "Baja"})
ALCANCE = MappingProxyType(
    {"store": "En esa tienda", "online": "En línea", "zip": "Para el código postal"}
)
EN_LINEA = "en línea"
SIN_SOLICITUDES = "Sin búsquedas de clientes todavía"

#: Qué hacer con un aviso de tienda (TAB-19; design.md §8; C14).
QUE_HACER_TIENDA = MappingProxyType(
    {
        "SIN_DISTANCIA": "Registra la distancia de {tienda}",
        "PRECIOS_DISTINTOS": "{tienda}: visitas recientes con precio distinto al de la página",
    }
)
SIN_COMPRAS = "Sin compras registradas todavía"
SIN_VIAJES = "Sin viajes por hacer"
SIN_ESPERAS = "Nada en espera"
SIN_AVISOS_DE_TIENDA = "Sin avisos de tienda"
SIN_TIENDAS = "Sin tiendas registradas"
NO_SE_PUDO_CONFIRMAR = "No se pudo confirmar"

ESTADO_VACIO_OPORTUNIDADES = "Sin oportunidades hoy"
AVISO_MUESTRA = "DATOS DE MUESTRA: base oip_demo. No son ofertas reales."
AVISO_DESARROLLO = "MODO DESARROLLO: datos de prueba."

#: Plantilla de "En una frase" (mapa de pantallas §3); se llena con cifras ya formateadas. La
#: ganancia es el margen ajustado: la misma cifra que la pantalla llama "Ganas por unidad"
#: (DEC-360).
EN_UNA_FRASE = (
    "Precio habitual {habitual} y hoy {hoy}: {descuento} abajo de verdad. "
    "En {canal} a {venta} {verbo} {ganancia} por unidad"
)


def en_una_frase(
    *,
    habitual: str,
    hoy: str,
    descuento: str,
    canal: str,
    venta: str,
    ganancia: str,
    pierde: bool = False,
) -> str:
    """Arma "En una frase" con textos ya formateados; no calcula nada. Con ``pierde``, ``ganancia``
    es lo que se pierde, sin signo."""
    return EN_UNA_FRASE.format(
        habitual=habitual,
        hoy=hoy,
        descuento=descuento,
        canal=canal,
        venta=venta,
        verbo="pierdes" if pierde else "ganas",
        ganancia=ganancia,
    )


# --- Búsqueda ----------------------------------------------------------------------------


def _codigo(valor: str | StrEnum) -> str:
    return valor.value if isinstance(valor, StrEnum) else str(valor)


def etiqueta(codigo: StrEnum | str) -> str:
    """Etiqueta en español de un código de ``oip.catalogos`` (miembro o texto del código).

    Un código con dato (``ESTIMADO (peso)``, ``CAMPO OBLIGATORIO FALTANTE (exchangeRate)``)
    se etiqueta con su dato (``Estimado (peso)``). Un código desconocido se devuelve tal cual.
    """
    if isinstance(codigo, StrEnum):
        tabla = _ETIQUETAS.get(type(codigo))
        if tabla is not None and codigo in tabla:
            return tabla[codigo]
    texto = _codigo(codigo)
    if texto in _POR_CODIGO:
        return _POR_CODIGO[texto]
    base, separador, dato = texto.partition(" (")
    if separador and dato.endswith(")"):
        for miembro in _BASES_CON_DATO:
            if base == miembro.value:
                return f"{_ETIQUETAS[type(miembro)][miembro]} ({dato}"
    return texto


def fuente_de_precio(codigo: str) -> str:
    """De dónde sale el precio habitual (``historial_propio``); otra fuente se devuelve tal
    cual."""
    return _FUENTES_DE_PRECIO.get(codigo, codigo)


def comercio(codigo: str) -> str:
    """Nombre del comercio por su código (``homedepot`` → ``Home Depot``); otro código se
    devuelve tal cual."""
    return _COMERCIOS.get(codigo, codigo)


def clase_de_identificador(codigo: str) -> str:
    """Nombre de la clase de un identificador (``gtin`` → ``Código de barras``); otra clase se
    devuelve tal cual."""
    return _CLASES_DE_IDENTIFICADOR.get(codigo, codigo)


def que_significa(motivo_rechazo: StrEnum | str) -> str:
    """Texto de "qué significa" de un motivo de rechazo, con o sin su campo
    (``CAMPO OBLIGATORIO FALTANTE (exchangeRate)``); un código desconocido se devuelve tal
    cual."""
    texto = _codigo(motivo_rechazo)
    return _QUE_SIGNIFICA.get(texto.partition(" (")[0], texto)


def por_que_no(motivo: StrEnum | str) -> str:
    """Por qué no conviene una oferta con ese motivo, o sin nivel, en una frase sin punto final;
    un código sin texto se devuelve tal cual."""
    texto = _codigo(motivo)
    return _POR_QUE_NO.get(texto, texto)


def que_la_resolveria(motivo: StrEnum | str) -> str:
    """Texto de "qué la resolvería" de un motivo de revisión manual; un código sin texto se
    devuelve tal cual."""
    texto = _codigo(motivo)
    return _QUE_LA_RESOLVERIA.get(texto, texto)
