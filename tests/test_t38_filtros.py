"""Pruebas de T38: filtros, orden, página y cursor de la lectura (CMP-27; design.md CTR-09 y §3).

Cada parámetro se valida contra su catálogo (comparación exacta) o contra PAR-02 más
``particular``; un valor inválido levanta ``FiltroInvalido`` con un mensaje que no repite el valor.
Sin base de datos, sin red.
"""

import base64
import datetime as dt
import json

import pytest

from config_tienda_prueba import TIENDA_PRUEBA, configuracion_con_tienda_prueba
from oip.catalogos import Canal, Nivel, Resultado
from oip.lectura.filtros import (
    CLAVES_EVALUACIONES,
    CLAVES_REVISION,
    ORDEN_EVALUACIONES,
    ORDEN_REVISION,
    FiltroCargas,
    FiltroEvaluaciones,
    FiltroInvalido,
    FiltroRevision,
    Orden,
    Pagina,
    codificar_cursor,
    comercios_validos,
    leer_cursor,
)

AL = dt.datetime(2026, 11, 18, 17, 0, tzinfo=dt.UTC)
CONFIG = configuracion_con_tienda_prueba()
# Un valor reconocible que nunca debe aparecer en un mensaje.
SECRETO = "valor-secreto-123"

PARAMETROS_DE_CATALOGO = [
    "resultados",
    "niveles",
    "canales",
    "categorias",
    "calidades",
    "confianzas",
    "motivos",
]


@pytest.mark.parametrize("parametro", PARAMETROS_DE_CATALOGO)
def test_un_codigo_fuera_del_catalogo_levanta_sin_eco(parametro):
    with pytest.raises(FiltroInvalido) as error:
        FiltroEvaluaciones(**{parametro: {SECRETO}})
    assert error.value.parametro == parametro
    assert SECRETO not in str(error.value)
    assert parametro in str(error.value)


@pytest.mark.parametrize(
    ("parametro", "valor"),
    [
        ("resultados", "nivel_asignado"),  # la comparación es exacta
        ("niveles", " COMPRAR_YA"),
        ("motivos", "COINCIDENCIA_NO_CONFIRMADA"),  # el código lleva espacios, no guiones bajos
        ("canales", "Amazon"),
    ],
)
def test_la_comparacion_es_exacta(parametro, valor):
    with pytest.raises(FiltroInvalido):
        FiltroEvaluaciones(**{parametro: {valor}})


def test_acepta_miembros_de_catalogo_y_codigos_exactos():
    filtro = FiltroEvaluaciones(
        resultados={Resultado.NIVEL_ASIGNADO},
        niveles=["COMPRAR_YA", Nivel.VIGILAR],
        canales=(Canal.AMAZON,),
        motivos={"COINCIDENCIA NO CONFIRMADA"},
    )
    assert filtro.resultados == {"NIVEL_ASIGNADO"}
    assert filtro.niveles == {"COMPRAR_YA", "VIGILAR"}
    assert filtro.canales == {"amazon"}
    assert filtro.motivos == {"COINCIDENCIA NO CONFIRMADA"}


@pytest.mark.parametrize("valor", ["NIVEL_ASIGNADO", b"x", 5, None])
def test_un_texto_solo_o_un_tipo_equivocado_no_es_una_lista(valor):
    with pytest.raises(FiltroInvalido):
        FiltroEvaluaciones(resultados=valor)
    with pytest.raises(FiltroInvalido):
        FiltroEvaluaciones(niveles={valor})


def test_la_vista_y_ya_no_recomendada_se_validan():
    with pytest.raises(FiltroInvalido) as error:
        FiltroEvaluaciones(vista=SECRETO)
    assert SECRETO not in str(error.value)
    with pytest.raises(FiltroInvalido):
        FiltroEvaluaciones(ya_no_recomendada="si")
    assert FiltroEvaluaciones(vista="historial", ya_no_recomendada=False).vista == "historial"


def test_las_fechas_llevan_desfase_y_el_rango_va_en_orden():
    naive = dt.datetime(2026, 11, 1, 9, 0)  # noqa: DTZ001
    with pytest.raises(FiltroInvalido) as error:
        FiltroEvaluaciones(desde=naive)
    assert error.value.parametro == "desde"
    with pytest.raises(FiltroInvalido):
        FiltroEvaluaciones(hasta="2026-11-01")
    with pytest.raises(FiltroInvalido) as error:
        FiltroEvaluaciones(desde=AL, hasta=AL - dt.timedelta(seconds=1))
    assert error.value.parametro == "hasta"
    assert FiltroEvaluaciones(desde=AL, hasta=AL).desde == AL
    with pytest.raises(FiltroInvalido):
        FiltroCargas(desde=naive)


def test_el_comercio_es_de_par_02_o_particular():
    validos = comercios_validos(CONFIG)
    assert TIENDA_PRUEBA in validos
    assert "particular" in validos
    FiltroEvaluaciones(comercios={TIENDA_PRUEBA, "particular"}).validar_comercios(CONFIG)
    FiltroRevision(comercios={"particular"}).validar_comercios(CONFIG)
    for filtro in (
        FiltroEvaluaciones(comercios={SECRETO}),
        FiltroRevision(comercios={TIENDA_PRUEBA, SECRETO}),
    ):
        with pytest.raises(FiltroInvalido) as error:
            filtro.validar_comercios(CONFIG)
        assert error.value.parametro == "comercios"
        assert SECRETO not in str(error.value)


@pytest.mark.parametrize("valor", ["", None, 3])
def test_un_comercio_vacio_o_de_otro_tipo_no_es_valido(valor):
    with pytest.raises(FiltroInvalido):
        FiltroEvaluaciones(comercios={valor})


def test_el_filtro_de_oportunidades_es_vigentes_con_nivel_asignado():
    filtro = FiltroEvaluaciones.oportunidades()
    assert (filtro.vista, filtro.resultados) == ("vigentes", {"NIVEL_ASIGNADO"})
    assert FiltroEvaluaciones().resultados == frozenset()


def test_filtro_de_revision_y_de_cargas():
    with pytest.raises(FiltroInvalido) as error:
        FiltroRevision(canales_por_revisar={"venta local"})
    assert error.value.parametro == "canales_por_revisar"
    with pytest.raises(FiltroInvalido):
        FiltroRevision(motivos={"SIN HISTORIAL"})
    with pytest.raises(FiltroInvalido):
        FiltroCargas(formatos={"xlsx"})
    with pytest.raises(FiltroInvalido):
        FiltroCargas(con_rechazos="si")
    assert FiltroCargas(formatos={"csv"}, con_rechazos=True).formatos == {"csv"}


def test_el_orden_acepta_solo_la_lista_permitida():
    assert Orden.desde_texto("nivel,-rendimiento") == ORDEN_EVALUACIONES
    assert Orden.desde_texto("-evaluada").claves == (("evaluada", True),)
    assert ORDEN_EVALUACIONES.texto == "nivel,-rendimiento"
    assert Orden.desde_texto("nivel_calculado,desde", CLAVES_REVISION) == ORDEN_REVISION
    for clave in CLAVES_EVALUACIONES:
        assert Orden.desde_texto(f"-{clave}").claves == ((clave, True),)


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "  ",
        "nivel,",
        f"nivel,{SECRETO}",
        "id; DROP TABLE evaluation",
        "nivel,nivel",
        "nivel_calculado",  # clave de la revisión, no de las evaluaciones
        "--nivel",
    ],
)
def test_un_orden_fuera_de_la_lista_levanta_sin_eco(texto):
    with pytest.raises(FiltroInvalido) as error:
        Orden.desde_texto(texto)
    assert error.value.parametro == "orden"
    assert SECRETO not in str(error.value)
    assert "DROP" not in str(error.value)


def test_el_orden_de_una_lista_no_sirve_en_la_otra():
    with pytest.raises(FiltroInvalido):
        ORDEN_REVISION.validar(CLAVES_EVALUACIONES)
    with pytest.raises(FiltroInvalido):
        ORDEN_EVALUACIONES.validar(CLAVES_REVISION)
    with pytest.raises(FiltroInvalido):
        Orden((("nivel", "no"),))


@pytest.mark.parametrize("limite", [0, -1, 1.5, "10", True, None])
def test_el_limite_de_la_pagina_es_un_entero_positivo(limite):
    with pytest.raises(FiltroInvalido) as error:
        Pagina(limite)
    assert error.value.parametro == "limite"


@pytest.mark.parametrize("despues_de", ["", 7])
def test_el_cursor_pedido_es_un_texto_no_vacio(despues_de):
    with pytest.raises(FiltroInvalido) as error:
        Pagina(10, despues_de)
    assert error.value.parametro == "despues_de"
    assert Pagina(10).despues_de is None


def test_el_cursor_es_base64_url_de_al_y_desplazamiento():
    cursor = codificar_cursor(AL, 50)
    cuerpo = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    assert cuerpo == {"al": "2026-11-18T17:00:00+00:00", "desplazamiento": 50}
    assert "=" not in cursor
    assert leer_cursor(cursor, AL) == 50
    # El mismo instante con otro desfase es el mismo instante.
    tijuana = AL.astimezone(dt.timezone(dt.timedelta(hours=-8)))
    assert leer_cursor(cursor, tijuana) == 50
    assert leer_cursor(codificar_cursor(tijuana, 0), AL) == 0


def _cursor(**cuerpo):
    return base64.urlsafe_b64encode(json.dumps(cuerpo).encode()).decode()


@pytest.mark.parametrize(
    "cursor",
    [
        "no es base64 %%%",
        "",
        base64.urlsafe_b64encode(b"no es json").decode(),
        base64.urlsafe_b64encode(b"[1, 2]").decode(),
        _cursor(al="2026-11-18T17:00:00+00:00"),
        _cursor(al="2026-11-18T17:00:00+00:00", desplazamiento=-1),
        _cursor(al="2026-11-18T17:00:00+00:00", desplazamiento=1.5),
        _cursor(al="2026-11-18T17:00:00+00:00", desplazamiento=True),
        _cursor(al="ayer", desplazamiento=1),
        _cursor(al="2026-11-18T17:00:00+00:00", desplazamiento=1, extra=SECRETO),
        _cursor(al="2026-11-18T17:00:01+00:00", desplazamiento=1),  # otro instante
        _cursor(al="2026-11-18T17:00:00", desplazamiento=1),  # sin desfase
    ],
)
def test_un_cursor_ilegible_o_de_otro_instante_levanta_sin_eco(cursor):
    with pytest.raises(FiltroInvalido) as error:
        leer_cursor(cursor, AL)
    assert error.value.parametro == "despues_de"
    assert SECRETO not in str(error.value)


def test_codificar_un_cursor_exige_un_instante_con_desfase():
    with pytest.raises(TypeError):
        codificar_cursor(dt.datetime(2026, 11, 18, 17, 0), 1)  # noqa: DTZ001
