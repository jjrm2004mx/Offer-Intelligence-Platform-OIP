"""T79: el catálogo de valores configurables (CMP-88; DEC-361).

El catálogo se arma sobre dos configuraciones: la de producción (``config/oip-config.yaml``) y la
"4" de pruebas, que tiene tiendas. Comprueba que cada campo existe, que su valor actual cabe en sus
límites y vuelve igual del formulario, que todo parámetro del archivo está en una pantalla o en la
lista de lo que a propósito no se cambia ahí, y que ningún límite deja pasar un valor que el esquema
rechaza. Nada consulta comercios.
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from config_v4 import configuracion_v4
from configurable_datos import formulario_de
from oip.configurable.cambios import comparar
from oip.configurable.catalogo import (
    TEMAS,
    Campo,
    Tabla,
    Tipo,
    protegidos,
    secciones,
    valor_en,
)
from oip.configurable.edicion import como_texto, editar, es_distinto, leido
from oip.configuracion import (
    cargar_configuracion,
    cargar_configuracion_texto,
    datos_de_configuracion,
)
from oip.lectura.textos import AUSENTE

RAIZ = Path(__file__).resolve().parent.parent
ESTATICOS = RAIZ / "src" / "oip" / "web" / "estaticos"

#: Comercios que se leen por un servicio de terceros (DEC-355, DEC-365).
SERVICIO = ("homedepot", "target", "walmart", "bestbuy")
#: Parámetros que se ven en el archivo y no se cambian desde el tablero, con su porqué.
FUERA = (
    "version",
    "schemaVersion",
    "acquisition.phase",
    "acquisition.authorized_host",
    "acquisition.rate.",
    "acquisition.block.",
    "acquisition.phase1.",
    "acquisition.cache_hours.",
    "acquisition.retry_minutes",
    "acquisition.recheck_timeout_s",
    *(f"acquisition.discovery.{c}.{p}" for c in SERVICIO for p in ("source", "urls")),
    *(f"acquisition.tracking.sources.{c}.via" for c in SERVICIO),
    "acquisition.amazon.source.via",
    "alerts.telegram.",  # DEC-211
    "alerts.retry_minutes",
    "general.timezone",
    "general.currency",
    "general.rn_versions.",
    "shipping.quote_above_kg",  # sigue al último peso
    "shipping.quotes",
    "private_sellers.platforms.",
)
#: De un comercio solo se cambia si está encendido y cuándo se revisaron sus términos (DEC-367); y
#: solo si está preparado. Lo demás es de cómo se consulta (RN-010).
DE_UN_COMERCIO = re.compile(r"retailers\.[\w-]+\.\w+(\..+)?")
SI_SE_CAMBIA = re.compile(r"retailers\.[\w-]+\.(active|terms_reviewed_on)")
#: En cada categoría: cómo cobra Amazon y de dónde salió su tasa de devoluciones.
FUERA_POR_CATEGORIA = re.compile(
    r"categories\.\w+\.(commission\.(type|min_per_unit|tiers\.\d+\.up_to)"
    r"|return_rate\.(source|from_category)|subcategory_rank_required)"
)


def _produccion():
    return cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido


CONFIGURACIONES = {"produccion": _produccion(), "pruebas": configuracion_v4().contenido}
con_cada_una = pytest.mark.parametrize("nombre", CONFIGURACIONES)


def _hojas(valor, ruta=()):
    if isinstance(valor, dict) and valor:
        for clave, dentro in valor.items():
            yield from _hojas(dentro, (*ruta, str(clave)))
    elif isinstance(valor, list) and valor and isinstance(valor[0], dict):
        for i, dentro in enumerate(valor):
            yield from _hojas(dentro, (*ruta, str(i)))
    else:
        yield ".".join(ruta)


# --- Qué trae --------------------------------------------------------------------------------


def test_las_secciones_son_catorce_y_estan_agrupadas_por_tema():
    lista = secciones(CONFIGURACIONES["produccion"])
    assert [s.titulo for s in lista] == [
        "Qué comprar",
        "Descuentos y precios",
        "Costos e impuestos",
        "Por categoría",
        "Amazon",
        "Venta local",
        "Viajes",
        "Tiendas",
        "Avisos",
        "Comercios",
        "Búsqueda automática",
        "Tu PC",
        "Búsquedas de clientes",
        "Marcas y productos",
    ]
    assert {s.tema for s in lista} == set(TEMAS)
    assert len({s.slug for s in lista}) == len(lista)
    assert all(re.fullmatch(r"[a-z]+(-[a-z]+)*", s.slug) for s in lista)
    # "Qué te conviene" lleva lo que Jesús pidió primero: ganancia y descuento.
    claves = {f.clave for f in lista[0].campos()}
    assert "levels.thresholds.COMPRAR_YA.min_real_discount_pct" in claves
    assert "levels.thresholds.COMPRAR_YA.min_adjusted_margin_pct" in claves


@con_cada_una
def test_cada_campo_existe_y_su_valor_vuelve_igual_del_formulario(nombre):
    configuracion = CONFIGURACIONES[nombre]
    datos = datos_de_configuracion(configuracion)
    vistos: Counter[str] = Counter()
    for seccion in secciones(configuracion):
        for campo in seccion.campos():
            vistos[campo.clave] += 1
            valor = valor_en(datos, campo.ruta)
            assert valor is not None or campo.opcional, campo.clave
            assert not es_distinto(campo, como_texto(campo, valor), valor), campo.clave
    assert set(vistos.values()) == {1}, [c for c, n in vistos.items() if n > 1]


@con_cada_una
def test_todo_parametro_esta_en_una_pantalla_o_fuera_a_proposito(nombre):
    """Si la configuración gana un parámetro, esta prueba pide decidir: una pantalla o ``FUERA``."""
    configuracion = CONFIGURACIONES[nombre]
    en_pantalla = set()
    for seccion in secciones(configuracion):
        en_pantalla |= {campo.clave for campo in seccion.campos()}
        en_pantalla |= {".".join(c.ruta) for c in seccion.colecciones()}
    # Con la tarea de Chrome y sin respaldo, nadie busca por categoría (DEC-382).
    de_chrome = {
        f"acquisition.discovery.{c}.categories"
        for c, d in configuracion.acquisition.discovery.items()
        if d.source == "external" and d.backup_from_hour is None
    }
    sueltos = {
        hoja
        for hoja in _hojas(datos_de_configuracion(configuracion))
        if hoja not in en_pantalla
        and not hoja.startswith(FUERA)
        and not FUERA_POR_CATEGORIA.fullmatch(hoja)
        and not DE_UN_COMERCIO.fullmatch(hoja)
        and hoja not in de_chrome
    }
    assert sueltos == set()


def test_ningun_campo_cambia_como_se_consulta_un_comercio():
    for configuracion in CONFIGURACIONES.values():
        for seccion in secciones(configuracion):
            for campo in seccion.campos():
                assert not campo.clave.startswith(FUERA), campo.clave
                if DE_UN_COMERCIO.fullmatch(campo.clave):
                    assert SI_SE_CAMBIA.fullmatch(campo.clave), campo.clave


def test_con_el_esquema_1_solo_salen_las_secciones_que_tiene():
    base = RAIZ / "tests" / "fixtures" / "config" / "base.yaml"
    lista = secciones(cargar_configuracion_texto(base.read_text("utf-8"), origen="base").contenido)
    assert [s.slug for s in lista] == [
        "compra",
        "descuentos",
        "costos",
        "categorias",
        "amazon",
        "venta-local",
        "listas",
    ]
    assert protegidos(cargar_configuracion(base).contenido) == ()


# --- Cómo se lee -----------------------------------------------------------------------------


@con_cada_una
def test_los_nombres_se_entienden_solos_y_no_se_repiten_en_su_seccion(nombre):
    configuracion = CONFIGURACIONES[nombre]
    datos = datos_de_configuracion(configuracion)
    for seccion in secciones(configuracion):
        nombres = Counter(campo.nombre for campo in seccion.campos())
        assert [n for n, veces in nombres.items() if veces > 1] == [], seccion.slug
        for campo in seccion.campos():
            assert campo.etiqueta[0].isupper() or campo.etiqueta[0].isdigit(), campo.clave
            assert not campo.ayuda or campo.ayuda.endswith("."), campo.clave
            assert "—" not in campo.ayuda + campo.etiqueta, campo.clave
            if campo.tipo in (Tipo.PORCENTAJE, Tipo.DECIMAL):
                assert campo.unidad, campo.clave
            # El valor de hoy se puede leer en una frase.
            texto = leido(campo, valor_en(datos, campo.ruta))
            assert texto and AUSENTE not in texto and "None" not in texto, campo.clave


@con_cada_una
def test_cada_seccion_tiene_su_icono_sus_destacados_y_sus_encabezados(nombre):
    configuracion = CONFIGURACIONES[nombre]
    css = (ESTATICOS / "oip.css").read_text("utf-8")
    for seccion in secciones(configuracion):
        assert f".i-{seccion.icono}{{" in css, seccion.slug
        claves = {f.clave for f in seccion.campos()}
        claves |= {".".join(c.ruta) for c in seccion.colecciones()}
        assert 2 <= len(seccion.destacados) <= 3, seccion.slug
        assert {ruta for _, ruta in seccion.destacados} <= claves, seccion.slug
        for grupo in seccion.grupos:
            for pieza in grupo.piezas:
                if isinstance(pieza, Tabla):
                    # Cada renglón llena todas las columnas.
                    assert {len(f.celdas) + 1 for f in pieza.filas} == {len(pieza.encabezados)}


def test_las_reglas_que_cita_cada_grupo_existen():
    reglas = {p.name[:6] for p in (RAIZ / "docs" / "negocio" / "reglas").glob("RN-*.md")}
    for seccion in secciones(CONFIGURACIONES["pruebas"]):
        for grupo in seccion.grupos:
            for regla in filter(None, grupo.regla.split(", ")):
                assert regla in reglas, (seccion.slug, regla)


def test_lo_protegido_se_explica_sin_datos_privados():
    configuracion = CONFIGURACIONES["produccion"]
    vistos = {p.etiqueta: p.valor for p in protegidos(configuracion)}
    assert vistos["Ritmo"] == "6 por minuto, con pausas de 10 a 15 s"
    texto = " ".join((*vistos, *vistos.values()))
    assert str(configuracion.alerts.telegram.chat_id) not in texto
    assert configuracion.acquisition.authorized_host not in texto


# --- Los límites -----------------------------------------------------------------------------


def _numericos():
    configuracion = CONFIGURACIONES["pruebas"]
    for seccion in secciones(configuracion):
        for campo in seccion.campos():
            if campo.minimo is not None and campo.tipo is not Tipo.HORAS:
                yield pytest.param(seccion.slug, campo, id=campo.clave)


def _escribir(slug: str, campo: Campo, valor: Decimal):
    configuracion = CONFIGURACIONES["pruebas"]
    seccion = next(s for s in secciones(configuracion) if s.slug == slug)
    texto = {campo.clave: [format(valor, "f")]}
    return editar(seccion, configuracion, texto, "2026-12-18.T2", "tablero")


@pytest.mark.parametrize(("slug", "campo"), _numericos())
def test_los_limites_caben_en_el_esquema_y_un_paso_afuera_se_explica(slug, campo):
    """En un límite, el valor se acepta o el mensaje dice con qué otro valor no va; nunca sale un
    error del esquema. Afuera, el mensaje dice los dos límites."""
    for limite in (campo.minimo, campo.maximo):
        edicion = _escribir(slug, campo, limite)
        assert edicion.generales == ()
        for mensaje in edicion.errores.values():
            assert mensaje.startswith(("Debe ser", "No puede pedir", "Falta esta hora")), (
                campo.clave,
                mensaje,
            )
    paso = Decimal(1) if campo.tipo is Tipo.ENTERO else Decimal("0.01")
    for afuera in (campo.minimo - paso, campo.maximo + paso):
        mensaje = _escribir(slug, campo, afuera).errores[campo.clave]
        esperado = "No puede ser negativo." if afuera < 0 else "Debe estar entre "
        assert mensaje.startswith(esperado), (campo.clave, mensaje)


@con_cada_una
def test_mandar_la_pagina_sin_tocar_nada_no_cambia_nada(nombre):
    configuracion = CONFIGURACIONES[nombre]
    for seccion in secciones(configuracion):
        escrito = formulario_de(seccion, configuracion)
        edicion = editar(seccion, configuracion, escrito, "2026-12-18.T2", "tablero")
        assert edicion.valida, (seccion.slug, edicion.errores)
        assert comparar(configuracion, edicion.configuracion.contenido) == (), seccion.slug
