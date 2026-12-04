"""Pruebas independientes de oip-tester para T34 (DEC-317, DEC-318).

Datos y resultados esperados tomados del REQ (§3.2.6 punto 1, B34), de DEC-317, DEC-318 y de
``tasks.md`` (T34), no del código:

- DEC-317: un monto de la evaluación o de sus canales que no cabe en ``numeric(12,2)`` rechaza
  su renglón de forma controlada (``PRECIO INVÁLIDO``, código de la lista cerrada de REQ
  §3.2.6 punto 1, sin el valor, R-20) y la carga sigue y deja su reporte CTR-05, con
  ``loaded + rejected + duplicates`` = renglones del archivo, y sin filas a medias en
  ``evaluation`` ni ``evaluation_channel``. También al reevaluar.
- DEC-318: ``shipping.toMeCost`` < 0 da ``PRECIO INVÁLIDO`` en ``validar`` y en ``cargar``
  (JSON Lines y CSV); cero (``0``, ``0.00``, ``-0.00``) es válido.

Casos borde: el límite exacto de ``numeric(12,2)`` (también negativo y con ceros finales),
enteros de ``evaluation_channel.units``, ``-0.00``, formatos raros de ``toMeCost`` en CSV y
JSON Lines, y montos negativos que desbordan. Fixtures sintéticos (example.com), sin red, con
instante fijo e ids deterministas. Las pruebas ``integracion`` corren contra PostgreSQL y se
saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select

import test_t22_reevaluacion as t22
from config_tienda_prueba import TIENDA_PRUEBA
from oip.dinero import TOPE_MONTO
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.entradas.validacion import validar
from oip.persistencia import tablas
from oip.persistencia.repositorios import (
    Carga,
    RechazoCarga,
    ReporteCarga,
    RepositorioMemoria,
    RepositorioPostgres,
    ValorNoCabe,
)
from oip.persistencia.repositorios._columnas import normalizar
from test_t22_tester import repo_postgres  # noqa: F401  (fixture de PostgreSQL)
from test_t28_entradas_y_cadena import (
    CONFIG,
    CONFIG_EN,
    CONTENIDO,
    INSTANTE,
    Ids,
    _ficha,
    _jsonl,
    _observacion,
)

D = Decimal
OBSERVATION = "observation"
PRECIO_INVALIDO = "PRECIO INVÁLIDO"
TIPO_DESCONOCIDO = "TIPO DE REGISTRO DESCONOCIDO"
#: Códigos de motivo de la lista cerrada de REQ §3.2.6 punto 1.
CODIGOS_REQ = (
    "CAMPO OBLIGATORIO FALTANTE (",
    PRECIO_INVALIDO,
    "DOMINIO NO AUTORIZADO",
    "CIUDAD NO CONFIGURADA",
    TIPO_DESCONOCIDO,
)
GTIN = "036000291452"
#: Comportamiento esperado de T34: con ``chula_vista`` el costo de compra queda en el tope.
PRECIO_AL_TOPE = "9195402298.84"


# --- Apoyos ---------------------------------------------------------------------------------


def _repo(request, nombre: str):
    """El repositorio del parámetro: memoria o PostgreSQL (fixture ``repo_postgres``)."""
    if nombre == "memoria":
        return RepositorioMemoria()
    return request.getfixturevalue("repo_postgres")


REPOS = [
    pytest.param("memoria", id="memoria"),
    pytest.param("postgres", id="postgres", marks=pytest.mark.integracion),
]


def _cargar(repo, nombre: str, contenido: bytes, ids: Ids | None = None):
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    return cargar(nombre, contenido, repo, version, INSTANTE, nuevo_id=ids or Ids())


def _filas(repo, tabla) -> list[dict[str, Any]]:
    if isinstance(repo, RepositorioPostgres):
        with repo._motor.connect() as conexion:
            return [dict(f._mapping) for f in conexion.execute(select(*tabla.columns))]
    return [dict(f) for f in repo._t(tabla).filas]


def _id_de(repo, datos: dict[str, Any]) -> UUID | None:
    return repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))


def _oferta_al_tope(**cambios: Any) -> dict[str, Any]:
    datos = {
        "price": {"current": PRECIO_AL_TOPE, "currency": "USD"},
        "taxLocation": "chula_vista",
        "gtin": GTIN,
        "productUrl": "https://example.com/p/t34-tester-tope",
    }
    return _observacion(**{**datos, **cambios})


def _ficha_un_dolar() -> dict[str, Any]:
    return _ficha("1.00", gtin=GTIN, productUrl="https://example.com/dp/t34-tester")


def _con_tipo(*renglones: dict[str, Any]) -> bytes:
    return _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))


def _afirmar_suma_y_reporte_guardado(repo, reporte, renglones: int) -> None:
    """CTR-05: ``loaded + rejected + duplicates`` = renglones; el reporte guardado (TAB-02) y
    sus rechazos (``load_rejection``) dicen lo mismo que el devuelto."""
    salida = reporte.a_json()
    assert salida["loaded"] + salida["rejected"] + salida["duplicates"] == renglones
    assert sum(salida["rejectedByReason"].values()) == salida["rejected"]
    assert len(salida["rejections"]) == salida["rejected"]
    lineas = [r["line"] for r in salida["rejections"]]
    assert lineas == sorted(lineas) and len(set(lineas)) == len(lineas)
    guardada = repo.leer_carga(reporte.id_carga)
    r = guardada.reporte
    assert (r.cargados, r.rechazados, r.duplicados) == (
        salida["loaded"],
        salida["rejected"],
        salida["duplicates"],
    )
    assert dict(r.rechazados_por_motivo) == salida["rejectedByReason"]
    assert sorted((x.renglon, x.motivo) for x in guardada.rechazos) == [
        (x["line"], x["reason"]) for x in salida["rejections"]
    ]
    filas = [f for f in _filas(repo, tablas.load_rejection) if f["load_run_id"] == reporte.id_carga]
    assert len(filas) == salida["rejected"]
    # R-20 y REQ §3.2.6 punto 1: cada motivo es un código de la lista cerrada, sin valores.
    for rechazo in salida["rejections"]:
        assert rechazo["reason"].startswith(CODIGOS_REQ)


def _sin_huerfanas(repo) -> None:
    evaluaciones = {f["id"] for f in _filas(repo, tablas.evaluation)}
    assert {f["evaluation_id"] for f in _filas(repo, tablas.evaluation_channel)} <= evaluaciones


# =========================================================================================
# DEC-317: desborde al evaluar, con todos los tipos de renglón en el mismo archivo
# =========================================================================================


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_317_carga_mixta_suma_y_sin_filas_a_medias(request, nombre_repo):
    """Archivo de 6 renglones: (1) la oferta al tope en ``chula_vista``, (2) la ficha de $1.00
    con el mismo GTIN, (3) la misma oferta repetida (duplicado), (4) una oferta con envío
    ``-1.230`` (DEC-318), (5) un renglón sin ``recordType`` (B34 c) y (6) una oferta válida de
    otro producto. Esperado: 2 cargados (2 y 6), 3 rechazados (1 y 4 con ``PRECIO INVÁLIDO``,
    5 con ``TIPO DE REGISTRO DESCONOCIDO``), 1 duplicado; la carga no se cae."""
    repo = _repo(request, nombre_repo)
    tope, ficha = _oferta_al_tope(), _ficha_un_dolar()
    negativo = _observacion(
        shipping={"toMeCost": "-1.230"}, productUrl="https://example.com/p/t34-tester-neg"
    )
    valida = _observacion(
        productUrl="https://example.com/p/t34-tester-ok", brand="MarcaV", model="V-1"
    )
    contenido = (
        _con_tipo(tope, ficha, tope, negativo)
        + _jsonl(_observacion(productUrl="https://example.com/p/sin-tipo"))
        + _con_tipo(valida)
    )
    reporte = _cargar(repo, "mixta.jsonl", contenido)
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"], salida["duplicates"]) == (2, 3, 1)
    assert salida["rejections"] == [
        {"line": 1, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO},
        {"line": 4, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO},
        {"line": 5, "recordType": None, "reason": TIPO_DESCONOCIDO},
    ]
    assert salida["rejectedByReason"] == {PRECIO_INVALIDO: 2, TIPO_DESCONOCIDO: 1}
    _afirmar_suma_y_reporte_guardado(repo, reporte, 6)
    texto = json.dumps(salida, ensure_ascii=False)
    assert "9195402298" not in texto and "1.23" not in texto  # R-20: sin valores

    # Solo la oferta válida (6) se evaluó; la del tope, ninguna fila; sin canales huérfanos.
    id_tope = _id_de(repo, tope)
    assert id_tope is not None  # la observación se queda guardada (lectura 2 del PR)
    evaluaciones = _filas(repo, tablas.evaluation)
    assert [f for f in evaluaciones if f["offer_observation_id"] == id_tope] == []
    (evaluada,) = [f for f in evaluaciones if f["result"] != "RECHAZADA_VALIDACION"]
    assert evaluada["offer_observation_id"] == _id_de(repo, valida)
    assert list(reporte.evaluaciones) == [evaluada["id"]]
    canales = _filas(repo, tablas.evaluation_channel)
    assert canales and {f["evaluation_id"] for f in canales} == {evaluada["id"]}
    _sin_huerfanas(repo)
    # DEC-250: un RECHAZADA_VALIDACION por renglón de observación rechazado (1 y 4), ninguno
    # para el renglón sin tipo (5) y ninguno repetido.
    rechazadas = sorted(
        (f["line_number"], f["rejection_reason"])
        for f in evaluaciones
        if f["result"] == "RECHAZADA_VALIDACION"
    )
    assert rechazadas == [(1, PRECIO_INVALIDO), (4, PRECIO_INVALIDO)]
    # La publicación del envío negativo no se guardó (se rechaza al leer).
    assert _id_de(repo, negativo) is None


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_317_justo_en_el_limite_cabe_y_un_centavo_mas_no(request, nombre_repo):
    """El límite exacto de DEC-317 de punta a punta: con ``price.current = 9195402284.74``
    (``chula_vista``) y la ficha de $1.00, el margen ajustado de Amazon queda justo en
    -9 999 999 999.99 y cabe: la oferta se evalúa. Un centavo más (``9195402284.75``) y ya no
    cabe: rechazo controlado del renglón 1, sin filas de su evaluación."""
    repo = _repo(request, nombre_repo)
    cabe = _oferta_al_tope(price={"current": "9195402284.74", "currency": "USD"})
    no_cabe = _oferta_al_tope(
        price={"current": "9195402284.75", "currency": "USD"},
        productUrl="https://example.com/p/t34-tester-centavo",
        brand="MarcaK",
        model="K-1",
        gtin="012345678905",
    )
    ficha_k = _ficha("1.00", gtin="012345678905", productUrl="https://example.com/dp/t34-tester-k")
    contenido = _con_tipo(no_cabe, cabe, _ficha_un_dolar(), ficha_k)
    reporte = _cargar(repo, "limite.jsonl", contenido)
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"], salida["duplicates"]) == (3, 1, 0)
    assert salida["rejections"] == [
        {"line": 1, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    _afirmar_suma_y_reporte_guardado(repo, reporte, 4)
    (id_eval,) = reporte.evaluaciones
    registro = repo.leer_evaluacion(id_eval)
    assert registro.id_observacion_oferta == _id_de(repo, cabe)
    (amazon,) = [c for c in registro.canales if c.canal.value == "amazon"]
    assert amazon.margen_ajustado == -TOPE_MONTO
    assert type(amazon.margen_ajustado) is Decimal
    evaluaciones = _filas(repo, tablas.evaluation)
    assert [f for f in evaluaciones if f["offer_observation_id"] == _id_de(repo, no_cabe)] == []
    _sin_huerfanas(repo)
    if isinstance(repo, RepositorioPostgres):
        (fila,) = [
            f
            for f in _filas(repo, tablas.evaluation_channel)
            if f["evaluation_id"] == id_eval and f["channel"] == "amazon"
        ]
        assert fila["adjusted_margin"] == D("-9999999999.99")


def test_dec_317_es_reproducible_con_los_mismos_ids():
    """Misma carga, mismos ids e instante: el mismo reporte y las mismas filas."""

    def una() -> tuple[dict[str, Any], list[Any]]:
        repo = RepositorioMemoria()
        reporte = _cargar(repo, "r.jsonl", _con_tipo(_oferta_al_tope(), _ficha_un_dolar()))
        filas = sorted(
            (str(f["id"]), f["result"], f["line_number"]) for f in _filas(repo, tablas.evaluation)
        )
        return reporte.a_json(), filas

    assert una() == una()


# =========================================================================================
# DEC-317: desborde al reevaluar, contra memoria y PostgreSQL, con otra oferta en el archivo
# =========================================================================================


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_317_desborde_al_reevaluar_suma_y_consistencia(request, nombre_repo):
    """Con B1 (T22) abierta, una ficha cuyo botón de compra está en el tope hace que la
    ganancia total de B1 (3 unidades) no quepa: la reevaluación no se guarda y la carga
    sigue; B1 sigue abierta con su evaluación.

    DEC-327 (T35) cambia lo que fijaba T34: el renglón de la ficha que disparó la
    reevaluación ya no se rechaza (antes: ``rejections`` con el renglón 1 y su
    ``RECHAZADA_VALIDACION``); se carga normalmente."""
    from test_t34_montos_y_envio import _abrir_oportunidad, _ficha_al_tope_t22, _otra_t22

    repo = _repo(request, nombre_repo)
    esc = t22.Escenario(repo=repo)
    anterior = _abrir_oportunidad(esc)
    antes = len(_filas(repo, tablas.evaluation_channel))
    reporte = cargar(
        "fichas.jsonl",
        _jsonl(_ficha_al_tope_t22(), _otra_t22()),
        esc.repo,
        esc.version,
        t22.T1,
        nuevo_id=esc.ids,
    )
    salida = reporte.a_json()
    assert salida["rejections"] == []  # DEC-327; antes, el renglón 1 con PRECIO INVÁLIDO
    assert (salida["loaded"], salida["rejected"]) == (2, 0)
    _afirmar_suma_y_reporte_guardado(repo, reporte, 2)
    assert reporte.reevaluaciones == ()
    abiertas = repo.oportunidades_abiertas(instante=t22.T1, id_producto=t22.PRODUCTO)
    assert [a.id for a in abiertas] == [anterior.id]
    evaluaciones = _filas(repo, tablas.evaluation)
    assert all(f["previous_evaluation_id"] is None for f in evaluaciones)
    rechazadas = [f for f in evaluaciones if f["result"] == "RECHAZADA_VALIDACION"]
    assert rechazadas == []  # DEC-327; antes, el de (carga, renglón 1)
    # Solo se agregaron los canales de la otra oferta evaluada.
    (id_eval,) = reporte.evaluaciones
    nuevos = [f for f in _filas(repo, tablas.evaluation_channel) if f["evaluation_id"] == id_eval]
    assert len(_filas(repo, tablas.evaluation_channel)) == antes + len(nuevos)
    _sin_huerfanas(repo)


# =========================================================================================
# rechazar_al_evaluar contra PostgreSQL: o todo o nada
# =========================================================================================


def _carga_sin_cargados(repo, terminada: bool) -> UUID:
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    id_carga = UUID(int=0x34_7E57)
    repo.iniciar_carga(
        Carga(
            id=id_carga,
            archivo="o.jsonl",
            sha256_archivo="0" * 64,
            formato="jsonl",
            iniciada_en=INSTANTE,
            id_version_configuracion=version.id,
        )
    )
    if terminada:
        repo.terminar_carga(
            id_carga,
            ReporteCarga(
                terminada_en=INSTANTE,
                cargados=0,
                rechazados=0,
                duplicados=0,
                rechazados_por_motivo={},
            ),
        )
    return id_carga


@pytest.mark.parametrize("nombre_repo", REPOS)
@pytest.mark.parametrize("terminada", [False, True], ids=["sin-terminar", "sin-cargados"])
def test_rechazar_al_evaluar_no_escribe_nada_si_falla(request, nombre_repo, terminada):
    repo = _repo(request, nombre_repo)
    id_carga = _carga_sin_cargados(repo, terminada)
    with pytest.raises(ValueError):
        repo.rechazar_al_evaluar(RechazoCarga(id_carga, 1, PRECIO_INVALIDO, None, None))
    assert _filas(repo, tablas.load_rejection) == []
    carga = repo.leer_carga(id_carga)
    assert carga.rechazos == ()
    if terminada:
        assert (carga.reporte.cargados, carga.reporte.rechazados) == (0, 0)
    if isinstance(repo, RepositorioPostgres):
        with repo._motor.connect() as c:
            assert c.execute(select(func.count()).select_from(tablas.evaluation)).scalar() == 0


# =========================================================================================
# ValorNoCabe: el límite exacto de numeric(12,2) y de los enteros, sin el valor
# =========================================================================================


def _fila_canal(**valores: Any) -> dict[str, Any]:
    base = {
        "evaluation_id": UUID(int=1),
        "channel": "amazon",
        "state": "disponible",
        "closed_causes": [],
        "review_causes": [],
        "marks": [],
    }
    return {**base, **valores}


@pytest.mark.parametrize(
    "texto",
    ["9999999999.99", "-9999999999.99", "9999999999.990", "-9999999999.9900", "-0.00", "0"],
)
def test_limite_que_cabe_en_numeric_12_2(texto):
    fila = normalizar(tablas.evaluation_channel, _fila_canal(net_margin=D(texto)))
    assert fila["net_margin"] == D(texto)
    assert type(fila["net_margin"]) is Decimal


@pytest.mark.parametrize(
    ("columna", "valor"),
    [
        ("net_margin", D("10000000000.00")),
        ("net_margin", D("-10000000000.00")),
        ("total_profit", D("-10000000000")),
        ("adjusted_margin", D("99999999999.990")),
        ("units", 2**31),
        ("units", -(2**31) - 1),
    ],
)
def test_lo_que_no_cabe_da_valor_no_cabe_sin_el_valor(columna, valor):
    with pytest.raises(ValorNoCabe) as error:
        normalizar(tablas.evaluation_channel, _fila_canal(**{columna: valor}))
    assert (error.value.tabla, error.value.columna) == ("evaluation_channel", columna)
    assert isinstance(error.value, ValueError)
    texto = f"{error.value} {error.value!r} {error.value.args}"
    digitos = str(abs(valor)).split(".")[0]
    assert digitos not in texto  # R-20 y DEC-317: sin el valor
    assert set(vars(error.value)) == {"tabla", "columna"}  # ningún atributo con el valor


@pytest.mark.parametrize("valor", [2**31 - 1, -(2**31)])
def test_enteros_en_el_limite_caben(valor):
    assert normalizar(tablas.evaluation_channel, _fila_canal(units=valor))["units"] == valor


# =========================================================================================
# DEC-318: envío negativo en formatos raros (JSON Lines y CSV)
# =========================================================================================


@pytest.mark.parametrize(
    "envio",
    [D("-1.230"), -1, "-1.230", D("-0.01"), "-99999999999.99", D("-10000000000.00")],
    ids=["decimal", "entero", "texto", "un-centavo", "negativo-que-desborda", "desborda-dec"],
)
def test_dec_318_negativo_en_validar_da_precio_invalido(envio):
    validacion = validar(_observacion(shipping={"toMeCost": envio}), CONTENIDO)
    assert (validacion.motivo_rechazo, validacion.campo) == (PRECIO_INVALIDO, None)


@pytest.mark.parametrize("envio", [0, D("0"), "0.00", "-0.00", D("-0.000"), "-0"])
def test_dec_318_cero_en_cualquier_forma_es_valido(envio):
    validacion = validar(_observacion(shipping={"toMeCost": envio}), CONTENIDO)
    assert validacion.motivo_rechazo is None
    assert validacion.observacion.shipping.to_me_cost == 0


def test_dec_318_json_lines_con_numero_negativo_sin_comillas():
    """En JSON Lines el número se lee con ``parse_float=Decimal``: ``-1.230`` sin comillas da
    ``PRECIO INVÁLIDO`` y ``-0.00`` se carga."""
    repo = RepositorioMemoria()
    contenido = (
        b'{"recordType":"observation","retailerCode":"' + TIENDA_PRUEBA.encode() + b'",'
        b'"productUrl":"https://example.com/p/n1","title":"T","brand":"MarcaN","model":"N-1",'
        b'"category":"tools","price":{"current":50.00,"currency":"USD"},'
        b'"shipping":{"toMeCost":-1.230},"seller":"comercio","condition":"new",'
        b'"availability":{"state":"in_stock_confirmed"},"purchaseMode":"envio",'
        b'"extractedAt":"2026-11-18T08:00:00-08:00","blocked":false}\n'
        b'{"recordType":"observation","retailerCode":"' + TIENDA_PRUEBA.encode() + b'",'
        b'"productUrl":"https://example.com/p/n2","title":"T","brand":"MarcaN","model":"N-2",'
        b'"category":"tools","price":{"current":50.00,"currency":"USD"},'
        b'"shipping":{"toMeCost":-0.00},"seller":"comercio","condition":"new",'
        b'"availability":{"state":"in_stock_confirmed"},"purchaseMode":"envio",'
        b'"extractedAt":"2026-11-18T08:00:00-08:00","blocked":false}\n'
    )
    reporte = _cargar(repo, "n.jsonl", contenido)
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (1, 1)
    assert salida["rejections"] == [
        {"line": 1, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    _afirmar_suma_y_reporte_guardado(repo, reporte, 2)


_ENCABEZADO = (
    "retailerCode,productUrl,title,brand,model,category,price.current,shipping.toMeCost,"
    "seller,availability.state,purchaseMode,extractedAt,blocked\n"
)


def _renglon_csv(n: int, envio: str) -> str:
    return (
        f"{TIENDA_PRUEBA},https://example.com/p/csv-{n},Taladro,MarcaC,C-{n},tools,50.00,"
        f"{envio},comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false\n"
    )


@pytest.mark.parametrize(
    "envio", ["-1.230", "-1", "-0.01", '"-1.23"', "-99999999999.99", "-1e0", "-1E-2"]
)
def test_dec_318_csv_negativo_nunca_se_acepta(envio):
    """Ningún envío negativo en CSV entra al historial; los formatos normales dan ``PRECIO
    INVÁLIDO`` y uno raro, como mínimo, se rechaza con un código de la lista cerrada."""
    repo = RepositorioMemoria()
    reporte = _cargar(repo, "observation__t34.csv", (_ENCABEZADO + _renglon_csv(1, envio)).encode())
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (0, 1)
    (rechazo,) = salida["rejections"]
    assert rechazo["line"] == 2 and rechazo["reason"].startswith(CODIGOS_REQ)
    if "e" not in envio.lower():
        assert rechazo["reason"] == PRECIO_INVALIDO
    _afirmar_suma_y_reporte_guardado(repo, reporte, 1)


@pytest.mark.parametrize("envio", ["0", "0.00", "-0.00", "-0", "0.000"])
def test_dec_318_csv_cero_se_acepta(envio):
    repo = RepositorioMemoria()
    reporte = _cargar(repo, "observation__t34.csv", (_ENCABEZADO + _renglon_csv(1, envio)).encode())
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (1, 0)
    assert len(reporte.evaluaciones) == 1
    (fila,) = _filas(repo, tablas.price_observation)
    assert fila["shipping_to_me"] == 0
