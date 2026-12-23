"""T37: textos de la parte C (CMP-29; design.md §9)."""

import pytest

from oip.catalogos import (
    CalidadPrecio,
    Canal,
    Categoria,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    Confianza,
    EstadoCanal,
    EstadoDisponibilidad,
    Marca,
    Motivo,
    MotivoRechazo,
    Nivel,
    Resultado,
    TipoRegistro,
    marca_estimado,
    motivo_campo_faltante,
)
from oip.lectura import textos

ENUMS = (
    Resultado,
    Motivo,
    MotivoRechazo,
    Marca,
    Canal,
    EstadoCanal,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    Nivel,
    CalidadPrecio,
    Confianza,
    EstadoDisponibilidad,
    Categoria,
    TipoRegistro,
)
MIEMBROS = [m for enum in ENUMS for m in enum]


@pytest.mark.parametrize("miembro", MIEMBROS, ids=lambda m: f"{type(m).__name__}.{m.name}")
def test_cada_miembro_tiene_etiqueta_distinta_del_codigo(miembro):
    texto = textos.etiqueta(miembro)
    assert texto and texto != miembro.value
    # Lo mismo cuando el código llega como texto desde la base.
    assert textos.etiqueta(miembro.value) == texto


def test_un_codigo_repetido_en_dos_catalogos_tiene_la_misma_etiqueta():
    por_codigo: dict[str, set[str]] = {}
    for miembro in MIEMBROS:
        por_codigo.setdefault(miembro.value, set()).add(textos.etiqueta(miembro))
    assert {c: e for c, e in por_codigo.items() if len(e) > 1} == {}


@pytest.mark.parametrize(
    ("miembro", "esperado"),
    [
        (CalidadPrecio.PRECIO_NORMAL, "Precio normal"),
        (CalidadPrecio.NO_APLICA, "No aplica (usado)"),
        (EstadoDisponibilidad.IN_STOCK, "En existencia"),
        (EstadoDisponibilidad.LISTED, "Publicado (particular)"),
        (Resultado.SIN_NIVEL, "Sin nivel"),
        (EstadoCanal.POR_REVISAR, "Por revisar"),
        (Nivel.MUY_RECOMENDABLE, "Muy recomendable"),
        (Canal.LOCAL, "Venta local"),
        (Marca.PRECIO_ANTES_INFLADO, "Precio antes inflado"),
    ],
)
def test_etiquetas_de_partida(miembro, esperado):
    assert textos.etiqueta(miembro) == esperado


def test_las_marcas_con_dato_se_etiquetan_con_su_dato():
    assert textos.etiqueta(marca_estimado("peso")) == "Estimado (peso)"
    assert textos.etiqueta(marca_estimado("devolución")) == "Estimado (devolución)"
    assert (
        textos.etiqueta(motivo_campo_faltante("exchangeRate"))
        == "Campo obligatorio faltante (exchangeRate)"
    )


@pytest.mark.parametrize("codigo", ["NO EXISTE", "algo (raro)", "ESTIMADO (", ""])
def test_un_codigo_desconocido_se_devuelve_tal_cual(codigo):
    assert textos.etiqueta(codigo) == codigo
    assert textos.que_significa(codigo) == codigo
    assert textos.que_la_resolveria(codigo) == codigo
    assert textos.por_que_no(codigo) == codigo
    assert textos.comercio(codigo) == codigo


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        ("homedepot", "Home Depot"),
        ("walmart", "Walmart"),
        ("target", "Target"),
        ("bestbuy", "Best Buy"),
        ("gamestop", "GameStop"),
        ("nintendo", "Nintendo Store"),
        ("amazon", "Amazon"),
        ("particular", "Particular"),
    ],
)
def test_comercios_por_su_codigo(codigo, esperado):
    assert textos.comercio(codigo) == esperado


def test_que_significa_cada_motivo_de_rechazo():
    for motivo in MotivoRechazo:
        assert textos.que_significa(motivo) not in ("", motivo.value)
    assert textos.que_significa(MotivoRechazo.PRECIO_INVALIDO) == (
        "El precio es cero, negativo o no es un número"
    )
    # Con su campo, como lo guarda load_rejection.reason.
    assert textos.que_significa(motivo_campo_faltante("exchangeRate")) == (
        "Falta un dato obligatorio o su valor no es válido"
    )


@pytest.mark.parametrize(
    "motivo", [m for m in Motivo if m.lleva_a is Resultado.REVISION_MANUAL], ids=lambda m: m.name
)
def test_que_la_resolveria_cada_motivo_de_revision_manual(motivo):
    assert textos.que_la_resolveria(motivo) not in ("", motivo.value)


@pytest.mark.parametrize("motivo", [*Motivo, Resultado.SIN_NIVEL], ids=lambda m: m.name)
def test_por_que_no_conviene_con_cada_motivo(motivo):
    """Una frase que no repite la etiqueta, sin punto final: la pantalla lo pone (DEC-360)."""
    texto = textos.por_que_no(motivo)
    assert texto not in ("", motivo.value, textos.etiqueta(motivo))
    assert texto[0].isupper() and texto[-1] not in ".:,;" and len(texto) <= 80
    assert textos.por_que_no(motivo.value) == texto


def test_que_la_resolveria_textos_del_mapa():
    assert textos.que_la_resolveria(Motivo.PARTICULAR) == "Inspección física"
    assert textos.que_la_resolveria(Motivo.VENDEDOR_EXTERNO) == "Revisar al vendedor"


def test_en_una_frase_usa_las_cifras_dadas():
    cifras = {
        "habitual": "$119.00",
        "hoy": "$22.00",
        "descuento": "81.5 %",
        "canal": "Amazon",
        "venta": "$119.00",
        "ganancia": "$55.49",
    }
    antes = "Precio habitual $119.00 y hoy $22.00: 81.5 % abajo de verdad. "
    assert textos.en_una_frase(**cifras) == f"{antes}En Amazon a $119.00 ganas $55.49 por unidad"
    assert (
        textos.en_una_frase(**cifras, pierde=True)
        == f"{antes}En Amazon a $119.00 pierdes $55.49 por unidad"
    )
