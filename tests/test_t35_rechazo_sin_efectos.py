"""Pruebas de T35: rechazo al evaluar sin efectos y montos sin notación científica (DEC-325 a
DEC-328).

Una prueba (o un grupo parametrizado) por comportamiento esperado de ``tasks.md`` (T35):

- **T34-2 reproducido** (DEC-327): B1 de T22 abierta con el botón de compra a
  $1,000,000,000.00 y un archivo con una oferta de ``tienda-prueba-2`` del mismo producto a
  $20.00 y una ficha de Amazon con ``buyBoxPrice = 9999999999.99``. La reevaluación de B1 no
  cabe: no se guarda, B1 se queda como estaba y **ningún** renglón se rechaza; la oferta se
  evalúa con la ficha, que no está rechazada (antes, T34 rechazaba la ficha y la evaluación
  de la oferta la usaba: ganancia de $3,649,999,962.44).
- **Una oferta ya evaluada que dispara una reevaluación que no cabe sigue cargada con su
  evaluación** (DEC-327).
- **Una oferta rechazada porque su propia evaluación no cabe** (el caso de T34:
  ``price.current = 9195402298.84`` con la ficha de Amazon a $1.00) no sirve de precio de
  mercado hoy ni de habitual a otra oferta del mismo producto, en la misma carga (vaya antes
  o después en el archivo) ni en la siguiente (DEC-326). Cada prueba comprueba además que,
  con la observación rechazada en el contexto, la referencia sí cambiaría.
- **Una observación rechazada al evaluar no aparece en ``unknownTaxLocations`` ni se
  reintenta en la carga siguiente** (DEC-326).
- **Notación científica en CSV** (DEC-328): ``5e1``, ``5E+1``, ``1e0`` y ``-1E-2`` en un monto
  de la observación dan ``PRECIO INVÁLIDO`` en ``validar`` y en ``cargar``; ``50``, ``50.00`` y
  ``0`` se aceptan. JSON Lines no cambia.
- **DEC-325:** la prueba de Target a $99 de T22 lleva ``scenario("B9 (base)")``.
- La limitación del Inc. 1 que queda (design.md): una pendiente de otra carga (DEC-284) que no
  cabe se reintenta en cada carga, sin aviso.

Fixtures sintéticos (URL de example.com); ninguna prueba abre una URL; el instante es
explícito y los ids deterministas. Las pruebas ``integracion`` corren la misma batería contra
PostgreSQL y se saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

import test_t22_reevaluacion as t22
from config_tienda_prueba import DOMINIO_PRUEBA_2, TIENDA_PRUEBA, TIENDA_PRUEBA_2
from oip.catalogos import Resultado
from oip.dinero import TOPE_MONTO
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.entradas.validacion import validar
from oip.evaluacion import motor
from oip.evaluacion.canales import costo_compra
from oip.persistencia import ensamblador, tablas
from oip.persistencia.ensamblador import armar_contexto
from oip.persistencia.repositorios import (
    RepositorioMemoria,
    ValorNoCabe,
    comprobar_evaluacion,
)
from test_t22_tester import repo_postgres  # noqa: F401  (fixture de PostgreSQL)
from test_t28_entradas_y_cadena import (
    CONFIG,
    CONFIG_EN,
    CONTENIDO,
    INSTANTE,
    PRECIO_INVALIDO,
    Ids,
    _ficha,
    _jsonl,
    _observacion,
)
from test_t34_montos_y_envio import _abrir_oportunidad, _ficha_al_tope_t22, _filas

D = Decimal
OBSERVATION = "observation"
#: GTIN sintético con dígito verificador válido (UPC-A).
GTIN = "036000291452"
#: Con ``chula_vista`` (8.75%), el costo de compra queda justo en el tope (caso de T34).
PRECIO_AL_TOPE = "9195402298.84"
#: Con la tasa de respaldo (7.75%, ubicación fuera de PAR-07), el costo queda en el tope.
PRECIO_AL_TOPE_RESPALDO = "9280742459.39"
#: Ganancia total de Amazon de la oferta de $20 con la ficha al tope (la de T34-2).
GANANCIA_T34_2 = D("3649999962.44")


def _repo(request, nombre: str):
    """El repositorio del parámetro: memoria o PostgreSQL (fixture ``repo_postgres``)."""
    if nombre == "memoria":
        return RepositorioMemoria()
    return request.getfixturevalue("repo_postgres")


REPOS = [
    pytest.param("memoria", id="memoria"),
    pytest.param("postgres", id="postgres", marks=pytest.mark.integracion),
]


def _id_de(repo, datos: dict[str, Any]) -> UUID:
    id_ = repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))
    assert id_ is not None
    return id_


def _con_tipo(*renglones: dict[str, Any]) -> bytes:
    return _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))


def _evaluaciones(repo) -> list[Any]:
    """Los registros guardados que no son ``RECHAZADA_VALIDACION``, leídos del repositorio."""
    filas = _filas(repo, tablas.evaluation)
    ids = [f["id"] for f in filas if f["result"] != Resultado.RECHAZADA_VALIDACION.value]
    return [repo.leer_evaluacion(i) for i in ids]


def _rechazadas(repo) -> list[dict[str, Any]]:
    return [
        f
        for f in _filas(repo, tablas.evaluation)
        if f["result"] == Resultado.RECHAZADA_VALIDACION.value
    ]


def _sin_huerfanas(repo) -> None:
    evaluaciones = {f["id"] for f in _filas(repo, tablas.evaluation)}
    assert {f["evaluation_id"] for f in _filas(repo, tablas.evaluation_channel)} <= evaluaciones


def _espiar_desbordes(monkeypatch, repo) -> list[str]:
    """Anota la tabla de cada ``ValorNoCabe`` de ``guardar_evaluacion`` (la reevaluación lo ve
    al guardar) y lo deja subir igual."""
    vistos: list[str] = []
    original = repo.guardar_evaluacion

    def guardar(registro):
        try:
            return original(registro)
        except ValorNoCabe as error:
            vistos.append(error.tabla)
            raise

    monkeypatch.setattr(repo, "guardar_evaluacion", guardar)
    return vistos


# =========================================================================================
# DEC-327: un desborde al reevaluar otra oportunidad no rechaza el renglón que la disparó
# =========================================================================================


def _oferta_20() -> dict[str, Any]:
    """La oferta de T34-2: ``tienda-prueba-2``, el mismo producto que B1 (la sierra), $20.00,
    hace 10 min respecto de T1, una unidad disponible en línea."""
    datos = {k: v for k, v in _ficha_al_tope_t22().items() if k != "amazonListing"}
    return {
        **datos,
        "retailerCode": TIENDA_PRUEBA_2,
        "productUrl": f"https://{DOMINIO_PRUEBA_2}/p/t35-20",
        "price": {"current": "20.00", "currency": "USD"},
        "availability": {"state": "in_stock_confirmed", "quantity": 1},
    }


def _afirmar_b1_como_estaba(repo, anterior) -> None:
    abiertas = repo.oportunidades_abiertas(instante=t22.T1, id_producto=t22.PRODUCTO)
    assert anterior.id in {a.id for a in abiertas}
    assert all(f["previous_evaluation_id"] is None for f in _filas(repo, tablas.evaluation))
    assert repo.leer_evaluacion(anterior.id) == anterior


@pytest.mark.parametrize("nombre_repo", REPOS)
@pytest.mark.parametrize("ficha_primero", [False, True], ids=["oferta-ficha", "ficha-oferta"])
def test_t34_2_reproducido_la_reevaluacion_no_se_guarda_y_nada_se_rechaza(
    request, monkeypatch, nombre_repo, ficha_primero
):
    """Reproducción de T34-2 (tasks.md T35): la reevaluación de B1 no cabe (su ganancia total
    con el botón al tope), no se guarda y B1 se queda como estaba; ningún renglón se rechaza
    (DEC-327). La oferta se evalúa con la ficha, que no está rechazada: ya no hay una
    evaluación guardada que use una ficha rechazada."""
    repo = _repo(request, nombre_repo)
    esc = t22.Escenario(repo=repo)
    anterior = _abrir_oportunidad(esc)
    desbordes = _espiar_desbordes(monkeypatch, repo)
    renglones = [_oferta_20(), _ficha_al_tope_t22()]
    if ficha_primero:
        renglones.reverse()

    reporte = cargar("t35.jsonl", _jsonl(*renglones), repo, esc.version, t22.T1, nuevo_id=esc.ids)

    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"], salida["duplicates"]) == (2, 0, 0)
    assert salida["rejections"] == [] and salida["rejectedByReason"] == {}
    guardada = repo.leer_carga(reporte.id_carga)
    assert (guardada.reporte.cargados, guardada.reporte.rechazados) == (2, 0)
    assert guardada.rechazos == ()
    assert _rechazadas(repo) == []
    # La reevaluación de B1 se intentó, no cupo y no se guardó (DEC-317, DEC-327).
    assert desbordes and set(desbordes) == {"evaluation_channel"}
    assert reporte.reevaluaciones == ()
    _afirmar_b1_como_estaba(repo, anterior)
    _sin_huerfanas(repo)
    # La oferta se evaluó con la ficha (no rechazada): la ganancia de T34-2.
    (id_eval,) = reporte.evaluaciones
    evaluacion = repo.leer_evaluacion(id_eval)
    assert evaluacion.id_observacion_oferta == _id_de(repo, _oferta_20())
    assert evaluacion.resultado is Resultado.NIVEL_ASIGNADO
    assert evaluacion.referencias.precio_venta_amazon == D("9999999999.99")
    (amazon,) = [c for c in evaluacion.canales if c.canal.value == "amazon"]
    assert amazon.ganancia_total == GANANCIA_T34_2
    id_ficha = _id_de(repo, _ficha_al_tope_t22())
    assert id_ficha in {u.id for u in evaluacion.observaciones_usadas}
    assert id_ficha in {
        o.id for o in repo.observaciones_del_producto(t22.PRODUCTO, instante=t22.T1)
    }


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_327_oferta_evaluada_que_dispara_una_reevaluacion_que_no_cabe_sigue_cargada(
    request, monkeypatch, nombre_repo
):
    """Una oferta del archivo se evalúa bien y dispara la reevaluación de B1 (cambia su precio
    de mercado hoy), que no cabe porque la ficha al tope ya está guardada (una carga antes).
    El renglón de la oferta sigue cargado, con su evaluación; B1 se queda como estaba (DEC-327;
    T34-4 era el hueco: el renglón quedaba rechazado con su evaluación guardada)."""
    repo = _repo(request, nombre_repo)
    esc = t22.Escenario(repo=repo)
    anterior = _abrir_oportunidad(esc)
    primera = cargar(
        "ficha.jsonl", _jsonl(_ficha_al_tope_t22()), repo, esc.version, t22.T1, nuevo_id=esc.ids
    )
    assert (primera.cargados, primera.rechazados, primera.reevaluaciones) == (1, 0, ())
    desbordes = _espiar_desbordes(monkeypatch, repo)
    llamadas: list[UUID] = []
    original = ensamblador.reevaluar_por_observacion

    def espia(repositorio, id_observacion, *args, **kwargs):
        llamadas.append(id_observacion)
        return original(repositorio, id_observacion, *args, **kwargs)

    monkeypatch.setattr(ensamblador, "reevaluar_por_observacion", espia)

    segunda = cargar("o.jsonl", _jsonl(_oferta_20()), repo, esc.version, t22.T1, nuevo_id=esc.ids)

    id_oferta = _id_de(repo, _oferta_20())
    assert llamadas == [id_oferta]  # la oferta disparó la reevaluación de B1…
    assert desbordes == ["evaluation_channel"]  # …que no cupo
    salida = segunda.a_json()
    assert (salida["loaded"], salida["rejected"], salida["rejections"]) == (1, 0, [])
    assert _rechazadas(repo) == []
    (id_eval,) = segunda.evaluaciones
    evaluacion = repo.leer_evaluacion(id_eval)
    assert evaluacion.id_observacion_oferta == id_oferta
    assert evaluacion.resultado is Resultado.NIVEL_ASIGNADO
    assert segunda.reevaluaciones == ()
    _afirmar_b1_como_estaba(repo, anterior)
    _sin_huerfanas(repo)


# =========================================================================================
# DEC-326: un renglón rechazado al evaluar no deja efectos
# =========================================================================================

#: El día de la carga (PAR-01): 2026-11-18 en Tijuana; ``INSTANTE`` es ese día a las 10:00.
_DIA = dt.date(2026, 11, 18)


def _extraida(dias_antes: int) -> str:
    """``extractedAt`` a las 08:00 de Tijuana, ``dias_antes`` días antes del día de la carga."""
    dia = _DIA - dt.timedelta(days=dias_antes)
    return f"{dia.isoformat()}T08:00:00-08:00"


def _rechazada(**cambios: Any) -> dict[str, Any]:
    """La oferta del caso de T34, en ``tienda-prueba-2``: su costo de compra cabe (en el tope),
    pero su margen neto en Amazon, con la venta de $1.00, no cabe: se rechaza al evaluar."""
    datos = {
        "retailerCode": TIENDA_PRUEBA_2,
        "productUrl": f"https://{DOMINIO_PRUEBA_2}/p/t35-tope",
        "price": {"current": PRECIO_AL_TOPE, "currency": "USD"},
        "taxLocation": "chula_vista",
        "gtin": GTIN,
    }
    return _observacion(**{**datos, **cambios})


def _ficha_un_dolar() -> dict[str, Any]:
    """La ficha de Amazon a $1.00 (``tienda-prueba``, la misma cadena que las otras ofertas)."""
    return _ficha("1.00", gtin=GTIN, productUrl="https://example.com/dp/t35")


def _otra(url: str, precio: str, dias_antes: int = 0, **cambios: Any) -> dict[str, Any]:
    """Otra oferta del mismo producto en ``tienda-prueba``: para ella, la única publicación de
    otra cadena es la rechazada (la ficha es de su misma cadena, DEC-216)."""
    datos = {
        "productUrl": f"https://example.com/p/{url}",
        "price": {"current": precio, "currency": "USD"},
        "gtin": GTIN,
        "extractedAt": _extraida(dias_antes),
    }
    return _observacion(**{**datos, **cambios})


def test_la_premisa_la_rechazada_cabe_al_leer_y_no_al_evaluar():
    """El costo de compra de la rechazada cabe (no la rechaza DEC-304 al leer), con
    ``chula_vista`` y con la tasa de respaldo de una ubicación fuera de PAR-07."""
    for datos in (
        _rechazada(),
        _rechazada(price={"current": PRECIO_AL_TOPE_RESPALDO}, taxLocation="t35_sin_tasa"),
    ):
        assert costo_compra(leer_observacion(datos), CONTENIDO).total == TOPE_MONTO


def _con_la_rechazada(repo, version, id_oferta: UUID, id_rechazada: UUID, instante):
    """El registro que daría el motor si la observación rechazada siguiera en el contexto de
    la oferta (como en T34): para comprobar que la prueba distingue los dos casos."""
    contexto = armar_contexto(repo, id_oferta, instante, version, id_evaluacion=UUID(int=0x35))
    rechazada = repo.leer_observacion(id_rechazada)
    assert rechazada.id not in {o.id for o in contexto.historial}
    contexto = dataclasses.replace(contexto, historial=(*contexto.historial, rechazada))
    return motor.evaluar(contexto)


def _afirmar_sin_efectos(repo, id_rechazada: UUID, instante) -> None:
    """La rechazada está guardada, sin evaluación, marcada: ninguna evaluación guardada la
    usa, no es pendiente de DEC-284 y el repositorio no la da como observación del producto."""
    assert repo.leer_observacion(id_rechazada) is not None
    for registro in _evaluaciones(repo):
        assert registro.id_observacion_oferta != id_rechazada
        assert id_rechazada not in {u.id for u in registro.observaciones_usadas}
    pendientes = repo.observaciones_sin_evaluacion(instante=instante)
    assert id_rechazada not in {p.id for p in pendientes}
    producto = repo.leer_observacion(id_rechazada).id_producto
    assert id_rechazada not in {
        o.id for o in repo.observaciones_del_producto(producto, instante=instante)
    }
    # Su registro RECHAZADA_VALIDACION lleva su id (DEC-326) y el renglón de su carga.
    rechazo = repo.leer_evaluacion(id_rechazada)
    assert rechazo is not None and rechazo.motivo_rechazo == PRECIO_INVALIDO
    _sin_huerfanas(repo)


@pytest.mark.parametrize("nombre_repo", REPOS)
@pytest.mark.parametrize("otra_primero", [True, False], ids=["otra-antes", "otra-despues"])
def test_dec_326_la_rechazada_no_es_precio_de_mercado_hoy_en_la_misma_carga(
    request, nombre_repo, otra_primero
):
    """La oferta del caso de T34 se rechaza porque su propia evaluación no cabe; otra oferta
    del mismo producto en el mismo archivo, vaya antes o después, no la usa: su precio de
    mercado hoy queda vacío (sin ella no hay otra cadena con precio hoy). Con la rechazada en
    el contexto, sería su precio."""
    repo = _repo(request, nombre_repo)
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    otra = _otra("t35-otra", "50.00")
    renglones = [_rechazada(), _ficha_un_dolar()]
    renglones.insert(0 if otra_primero else 2, otra)
    linea = renglones.index(renglones[1 if otra_primero else 0]) + 1  # la rechazada

    reporte = cargar("t35.jsonl", _con_tipo(*renglones), repo, version, INSTANTE, nuevo_id=Ids())

    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (2, 1)
    assert salida["rejections"] == [
        {"line": linea, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    assert [(f["line_number"], f["id"]) for f in _rechazadas(repo)] == [
        (linea, _id_de(repo, _rechazada()))
    ]
    id_rechazada, id_otra = _id_de(repo, _rechazada()), _id_de(repo, otra)
    _afirmar_sin_efectos(repo, id_rechazada, INSTANTE)
    (id_eval,) = reporte.evaluaciones
    evaluacion = repo.leer_evaluacion(id_eval)
    assert evaluacion.id_observacion_oferta == id_otra
    assert evaluacion.referencias.precio_mercado_hoy is None
    assert reporte.reevaluaciones == ()
    # Sensibilidad: con la rechazada en su contexto, el mercado hoy sería su precio.
    con = _con_la_rechazada(repo, version, id_otra, id_rechazada, INSTANTE)
    assert con.referencias.precio_mercado_hoy == D(PRECIO_AL_TOPE)


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_326_la_rechazada_no_es_habitual_ni_mercado_hoy_en_la_carga_siguiente(
    request, nombre_repo
):
    """La carga siguiente (al día siguiente) evalúa otra oferta del mismo producto: su precio
    habitual es la mediana de los días anteriores **sin** la rechazada (1, 50, 50, 60, 60 →
    50; con ella sería 55) y su mercado hoy queda vacío (con ella, su precio). La rechazada no
    se vuelve a evaluar."""
    repo = _repo(request, nombre_repo)
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    ids = Ids()
    historial = [
        _otra("t35-b", precio, dias)
        for precio, dias in (("60.00", 3), ("60.00", 2), ("50.00", 1), ("50.00", 0))
    ]
    primera = cargar(
        "t35.jsonl",
        _con_tipo(_rechazada(), _ficha_un_dolar(), *historial),
        repo,
        version,
        INSTANTE,
        nuevo_id=ids,
    )
    assert (primera.cargados, primera.rechazados) == (5, 1)
    id_rechazada = _id_de(repo, _rechazada())

    manana = INSTANTE + dt.timedelta(days=1)
    nueva = _otra("t35-c", "40.00", -1)
    segunda = cargar("t35-c.jsonl", _con_tipo(nueva), repo, version, manana, nuevo_id=ids)

    salida = segunda.a_json()
    assert (salida["loaded"], salida["rejected"], salida["rejections"]) == (1, 0, [])
    (id_eval,) = segunda.evaluaciones
    evaluacion = repo.leer_evaluacion(id_eval)
    assert evaluacion.id_observacion_oferta == _id_de(repo, nueva)
    assert evaluacion.referencias.precio_habitual == D("50")
    assert evaluacion.referencias.precio_mercado_hoy is None
    # No se reintenta: ni evaluación ni reevaluación de la rechazada en la carga siguiente.
    assert segunda.reevaluaciones == ()
    _afirmar_sin_efectos(repo, id_rechazada, manana)
    # Sensibilidad: con la rechazada en su contexto, el habitual y el mercado hoy cambian.
    con = _con_la_rechazada(repo, version, _id_de(repo, nueva), id_rechazada, manana)
    assert con.referencias.precio_habitual == D("55")
    assert con.referencias.precio_mercado_hoy == D(PRECIO_AL_TOPE)


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_326_la_rechazada_no_aparece_en_unknown_tax_locations_ni_se_reintenta(
    request, nombre_repo
):
    """Una observación rechazada al evaluar con un ``taxLocation`` fuera de PAR-07 no queda en
    ``unknownTaxLocations``; el aviso de otra observación guardada sí. Volver a cargar el
    archivo no la reporta ni la evalúa (es un duplicado y no es pendiente)."""
    repo = _repo(request, nombre_repo)
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    ids = Ids()
    rechazada = _rechazada(price={"current": PRECIO_AL_TOPE_RESPALDO}, taxLocation="t35_sin_tasa")
    otra = _otra("t35-ubicacion", "50.00", taxLocation="t35_otra_sin_tasa")
    contenido = _con_tipo(rechazada, _ficha_un_dolar(), otra)

    reporte = cargar("t35.jsonl", contenido, repo, version, INSTANTE, nuevo_id=ids)

    salida = reporte.a_json()
    assert salida["rejections"] == [
        {"line": 1, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    assert salida["unknownTaxLocations"] == [{"line": 3, "taxLocation": "t35_otra_sin_tasa"}]
    id_rechazada = _id_de(repo, rechazada)
    _afirmar_sin_efectos(repo, id_rechazada, INSTANTE)

    otra_vez = cargar("t35.jsonl", contenido, repo, version, INSTANTE, nuevo_id=ids)
    assert (otra_vez.cargados, otra_vez.rechazados, otra_vez.duplicados) == (0, 0, 3)
    assert otra_vez.a_json()["unknownTaxLocations"] == []
    assert (otra_vez.evaluaciones, otra_vez.reevaluaciones) == ((), ())
    _afirmar_sin_efectos(repo, id_rechazada, INSTANTE)


def test_dec_326_quitar_una_rechazada_que_hace_no_caber_a_otra_es_estable():
    """Dos ofertas al tope del mismo producto y la ficha de $1.00: las dos se rechazan por su
    propia evaluación, una vez cada una, y el reporte es el mismo en cualquier orden."""
    salidas = []
    for orden in ((0, 1, 2), (2, 1, 0), (1, 2, 0)):
        repo = RepositorioMemoria()
        version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
        base = [
            _rechazada(),
            _rechazada(productUrl="https://example.com/p/t35-tope-2", retailerCode=TIENDA_PRUEBA),
            _ficha_un_dolar(),
        ]
        renglones = [base[i] for i in orden]
        reporte = cargar("t.jsonl", _con_tipo(*renglones), repo, version, INSTANTE, nuevo_id=Ids())
        lineas = sorted(orden.index(i) + 1 for i in (0, 1))
        salida = reporte.a_json()
        assert [r["line"] for r in salida["rejections"]] == lineas
        assert (salida["loaded"], salida["rejected"]) == (1, 2)
        assert reporte.evaluaciones == () and _evaluaciones(repo) == []
        for datos in base[:2]:
            _afirmar_sin_efectos(repo, _id_de(repo, datos), INSTANTE)
        salidas.append(salida["rejectedByReason"])
    assert salidas == [{PRECIO_INVALIDO: 2}] * 3


def test_dec_326_las_ofertas_que_caben_se_evaluan_una_vez_cada_una():
    """Sin rechazos, la carga corre el motor una vez por oferta (como antes de T35); con un
    rechazo, las demás se vuelven a evaluar sin la rechazada y se guarda una evaluación por
    oferta."""
    llamadas: list[UUID] = []
    original = motor.evaluar

    def contar(contexto):
        llamadas.append(contexto.oferta.id)
        return original(contexto)

    with pytest.MonkeyPatch.context() as parche:
        parche.setattr(motor, "evaluar", contar)
        repo = RepositorioMemoria()
        version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
        sin = cargar(
            "a.jsonl",
            _con_tipo(_otra("t35-u1", "50.00"), _otra("t35-u2", "55.00")),
            repo,
            version,
            INSTANTE,
            nuevo_id=Ids(),
        )
        assert len(llamadas) == 2 and len(sin.evaluaciones) == 2

        llamadas.clear()
        repo = RepositorioMemoria()
        version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
        otra = _otra("t35-u3", "50.00")
        con = cargar(
            "b.jsonl",
            _con_tipo(otra, _rechazada(), _ficha_un_dolar()),
            repo,
            version,
            INSTANTE,
            nuevo_id=Ids(),
        )
    id_otra = _id_de(repo, otra)
    # Vuelta 1: la otra y la rechazada; vuelta 2 (sin la rechazada): la otra.
    assert llamadas == [id_otra, _id_de(repo, _rechazada()), id_otra]
    (id_eval,) = con.evaluaciones
    assert [r.id for r in _evaluaciones(repo)] == [id_eval]


def test_la_limitacion_del_inc_1_una_pendiente_de_otra_carga_que_no_cabe(monkeypatch):
    """Limitación del Inc. 1 (design.md; DEC-326, T34-3): una pendiente de DEC-284 de **otra**
    carga cuyo registro no cabe no es un renglón del archivo en curso: no se rechaza ni se
    avisa, sigue pendiente y se reintenta en cada carga."""
    import oip.entradas.cargador as cargador

    repo = RepositorioMemoria()
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    ids = Ids()
    with monkeypatch.context() as parche:  # una carga cuya evaluación falló (DEC-284)
        parche.setattr(cargador, "evaluar_carga", lambda *a, **k: ())
        parche.setattr(cargador, "reevaluar_carga", lambda *a, **k: ())
        cargar(
            "p.jsonl",
            _con_tipo(_rechazada(), _ficha_un_dolar()),
            repo,
            version,
            INSTANTE,
            nuevo_id=ids,
        )
    id_pendiente = _id_de(repo, _rechazada())
    for minutos in (5, 10):
        reporte = cargar(
            f"o{minutos}.jsonl",
            _con_tipo(_observacion(productUrl=f"https://example.com/p/t35-l{minutos}")),
            repo,
            version,
            INSTANTE + dt.timedelta(minutes=minutos),
            nuevo_id=ids,
        )
        assert (reporte.cargados, reporte.rechazados, reporte.a_json()["rejections"]) == (
            1,
            0,
            [],
        )
        pendientes = repo.observaciones_sin_evaluacion(instante=INSTANTE)
        assert id_pendiente in {p.id for p in pendientes}
    assert _rechazadas(repo) == []


def test_comprobar_evaluacion_no_escribe_nada():
    """``comprobar_evaluacion`` levanta ``ValorNoCabe`` como ``guardar_evaluacion``, sin
    escribir: es lo que usa la carga para saber qué ofertas no caben antes de guardar."""
    import oip.entradas.cargador as cargador

    repo = RepositorioMemoria()
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    with pytest.MonkeyPatch.context() as parche:
        parche.setattr(cargador, "evaluar_carga", lambda *a, **k: ())
        parche.setattr(cargador, "reevaluar_carga", lambda *a, **k: ())
        cargar(
            "p.jsonl",
            _con_tipo(_rechazada(), _ficha_un_dolar()),
            repo,
            version,
            INSTANTE,
            nuevo_id=Ids(),
        )
    id_rechazada = _id_de(repo, _rechazada())
    registro = motor.evaluar(
        armar_contexto(repo, id_rechazada, INSTANTE, version, id_evaluacion=UUID(int=0x35))
    )
    with pytest.raises(ValorNoCabe) as error:
        comprobar_evaluacion(registro)
    assert (error.value.tabla, error.value.columna) == ("evaluation_channel", "net_margin")
    assert PRECIO_AL_TOPE not in str(error.value)
    assert _filas(repo, tablas.evaluation) == []
    with pytest.raises(TypeError):
        comprobar_evaluacion(object())  # type: ignore[arg-type]


# =========================================================================================
# DEC-328: en CSV, un monto en notación científica es PRECIO INVÁLIDO
# =========================================================================================

CIENTIFICOS = ["5e1", "5E+1", "1e0", "-1E-2", " 5e1 ", "5.0e1", ".5e2", "٥e1"]
#: Campo → (ruta en el registro, valores normales que se aceptan en ese campo).
CAMPOS = {
    "price.current": (("price", "current"), ["50", "50.00"]),
    "price.was": (("price", "was"), ["50", "50.00", "0"]),
    "shipping.toMeCost": (("shipping", "toMeCost"), ["50", "50.00", "0"]),
    "msrp.value": (("msrp", "value"), ["50", "50.00", "0"]),
    "amazonListing.buyBoxPrice": (("amazonListing", "buyBoxPrice"), ["50", "50.00"]),
}


def _con_monto(campo: str, texto: str) -> dict[str, Any]:
    """Un registro válido (como lo deja el CSV: montos en texto) con ``texto`` en ``campo``."""
    (grupo, hoja), _ = CAMPOS[campo]
    datos = _ficha("40.00") if grupo == "amazonListing" else _observacion()
    datos = {**datos, grupo: {**datos.get(grupo, {}), hoja: texto}}
    if grupo == "price":
        datos[grupo].setdefault("currency", "USD")
    return datos


@pytest.mark.parametrize("campo", list(CAMPOS))
@pytest.mark.parametrize("texto", CIENTIFICOS)
def test_dec_328_notacion_cientifica_en_csv_da_precio_invalido_en_validar(campo, texto):
    validacion = validar(_con_monto(campo, texto), CONTENIDO, desde_csv=True)
    assert (validacion.motivo_rechazo, validacion.campo) == (PRECIO_INVALIDO, None)
    assert texto.strip() not in repr(validacion)  # R-20: el motivo no lleva el valor


@pytest.mark.parametrize(
    ("campo", "texto"), [(c, t) for c, (_, normales) in CAMPOS.items() for t in normales]
)
def test_dec_328_montos_normales_se_aceptan_en_csv(campo, texto):
    validacion = validar(_con_monto(campo, texto), CONTENIDO, desde_csv=True)
    assert validacion.motivo_rechazo is None


@pytest.mark.parametrize("campo", list(CAMPOS))
@pytest.mark.parametrize("texto", ["5e1", "5E+1", "1e0"])
def test_dec_328_json_lines_no_cambia(campo, texto):
    """Sin ``desde_csv`` (JSON Lines), el mismo texto se lee como antes: $50.00 o $1.00."""
    assert validar(_con_monto(campo, texto), CONTENIDO).motivo_rechazo is None
    assert validar(_con_monto(campo, texto), CONTENIDO, desde_csv=False).motivo_rechazo is None


def test_dec_328_el_orden_de_los_motivos_no_cambia():
    """El precio va en su lugar del orden de design.md §6: después de los obligatorios (y de
    un monto con más de 2 decimales, DEC-257) y antes del dominio."""
    sin_titulo = {k: v for k, v in _con_monto("price.was", "5e1").items() if k != "title"}
    assert validar(sin_titulo, CONTENIDO, desde_csv=True).campo == "title"
    decimales = _con_monto("price.was", "1e-3")
    assert validar(decimales, CONTENIDO, desde_csv=True).campo == "price.was"
    otro_dominio = {**_con_monto("price.was", "5e1"), "productUrl": "https://example.org/p/1"}
    assert validar(otro_dominio, CONTENIDO, desde_csv=True).motivo_rechazo == PRECIO_INVALIDO
    texto_no_numero = _con_monto("price.was", "e")
    assert validar(texto_no_numero, CONTENIDO, desde_csv=True).campo == "price.was"


@pytest.mark.parametrize("valor", [1, 0, "true", None])
def test_dec_328_desde_csv_es_un_bool_estricto(valor):
    with pytest.raises(TypeError, match="desde_csv"):
        validar(_observacion(), CONTENIDO, desde_csv=valor)  # type: ignore[arg-type]


_ENCABEZADO = (
    "retailerCode,productUrl,title,brand,model,category,price.current,price.was,seller,"
    "availability.state,purchaseMode,extractedAt,blocked,shipping.toMeCost,msrp.value,"
    "amazonListing.buyBoxPrice\n"
)


def _renglon_csv(n: int, actual="50.00", antes="", envio="", msrp="", boton="") -> str:
    return (
        f"{TIENDA_PRUEBA},https://example.com/p/t35-csv-{n},Taladro de prueba,MarcaT,T-{n},"
        f"tools,{actual},{antes},comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,"
        f"false,{envio},{msrp},{boton}\n"
    )


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_328_cargar_csv_rechaza_la_notacion_cientifica_y_acepta_lo_demas(request, nombre_repo):
    repo = _repo(request, nombre_repo)
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    renglones = [
        _renglon_csv(1, actual="5e1"),
        _renglon_csv(2, antes="5E+1"),
        _renglon_csv(3, envio="1e0"),
        _renglon_csv(4, msrp="-1E-2"),
        _renglon_csv(5, boton="5e1"),
        _renglon_csv(6, actual="50"),
        _renglon_csv(7, actual="50.00", antes="0", envio="0", msrp="0"),
        _renglon_csv(8, boton="50.00"),
    ]
    contenido = (_ENCABEZADO + "".join(renglones)).encode()

    reporte = cargar("observation__t35.csv", contenido, repo, version, INSTANTE, nuevo_id=Ids())

    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (3, 5)
    assert salida["rejections"] == [
        {"line": n, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO} for n in range(2, 7)
    ]
    assert salida["rejectedByReason"] == {PRECIO_INVALIDO: 5}
    assert "5e1" not in json.dumps(salida) and "5E+1" not in json.dumps(salida)
    guardada = repo.leer_carga(reporte.id_carga)
    assert [(r.renglon, r.motivo, r.campo) for r in guardada.rechazos] == [
        (n, PRECIO_INVALIDO, None) for n in range(2, 7)
    ]
    assert len(reporte.evaluaciones) == 2  # la del renglón 9 es una ficha (DEC-203)


@pytest.mark.parametrize("nombre_repo", REPOS)
def test_dec_328_cargar_json_lines_no_cambia(request, nombre_repo):
    repo = _repo(request, nombre_repo)
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    texto = _con_tipo(
        _observacion(price={"current": "5e1", "currency": "USD"}),
        _observacion(productUrl="https://example.com/p/t35-j2", shipping={"toMeCost": "1e0"}),
    )
    numero = (
        b'{"recordType": "observation", "retailerCode": "tienda-prueba", '
        b'"productUrl": "https://example.com/p/t35-j3", "title": "Taladro de prueba", '
        b'"brand": "MarcaT", "model": "T-3", "category": "tools", '
        b'"price": {"current": 5E+1, "currency": "USD"}, "seller": "comercio", '
        b'"condition": "new", "availability": {"state": "in_stock_confirmed"}, '
        b'"purchaseMode": "envio", "extractedAt": "2026-11-18T08:00:00-08:00", '
        b'"blocked": false}\n'
    )
    reporte = cargar("t35.jsonl", texto + numero, repo, version, INSTANTE, nuevo_id=Ids())
    assert (reporte.cargados, reporte.rechazados) == (3, 0)
    leida = repo.leer_observacion(_id_de(repo, _observacion(price={"current": "5e1"})))
    assert leida.observacion.price.current == D("50")


# =========================================================================================
# DEC-325: el marcador de la prueba de Target a $99
# =========================================================================================


def _marcadores(funcion) -> list[str]:
    return [m.args[0] for m in getattr(funcion, "pytestmark", []) if m.name == "scenario"]


def test_dec_325_target_a_99_lleva_b9_base_y_la_ficha_a_60_sigue_en_b9_b():
    objetivo = t22.test_b9_otra_cadena_a_99_reevalua_b1_y_el_aviso_sigue_en_muy_recomendable
    assert _marcadores(objetivo) == ["B9 (base)"]
    assert _marcadores(t22.test_b9_b_pierde_el_nivel_y_sale_ya_no_recomendado) == ["B9 (b)"]


@pytest.mark.scenario("B9 (base)")
def test_b9_base_target_a_99_sigue_en_verde():
    """REQ B9 (base), último punto: con B1 abierta, Target a $99 → B1 se reevalúa y el aviso
    sigue en Muy recomendable. Corre la prueba de T22, sin cambiar su aserción (DEC-325)."""
    t22.test_b9_otra_cadena_a_99_reevalua_b1_y_el_aviso_sigue_en_muy_recomendable()


def test_dec_328_un_texto_con_e_que_no_es_numero_sigue_su_regla():
    """``price.current`` = ``1e`` no es un número: ``PRECIO INVÁLIDO`` por su regla (no por
    notación científica), en CSV y en JSON Lines igual."""
    datos = _con_monto("price.current", "1e")
    for desde_csv in (False, True):
        assert validar(datos, CONTENIDO, desde_csv=desde_csv).motivo_rechazo == PRECIO_INVALIDO


def test_reevaluar_por_observacion_omitir_si_no_cabe_es_un_bool_estricto():
    esc = t22.Escenario()
    anterior = _abrir_oportunidad(esc)
    with pytest.raises(TypeError, match="omitir_si_no_cabe"):
        ensamblador.reevaluar_por_observacion(
            esc.repo,
            anterior.id_observacion_oferta,
            t22.T1,
            esc.version,
            omitir_si_no_cabe=1,  # type: ignore[arg-type]
        )


def test_dec_327_sin_omitir_el_desborde_de_la_reevaluacion_sigue_subiendo():
    """Quien reevalúa sin ``omitir_si_no_cabe`` (fuera de una carga) ve el error, como antes
    (T22); con él, la oportunidad se queda como estaba y no se guarda nada."""
    esc = t22.Escenario()
    anterior = _abrir_oportunidad(esc)
    ficha = _ficha_al_tope_t22()
    import oip.entradas.cargador as cargador

    with pytest.MonkeyPatch.context() as parche:
        parche.setattr(cargador, "reevaluar_carga", lambda *a, **k: ())
        cargar("f.jsonl", _jsonl(ficha), esc.repo, esc.version, t22.T1, nuevo_id=esc.ids)
    id_ficha = _id_de(esc.repo, ficha)
    with pytest.raises(ValorNoCabe) as error:
        ensamblador.reevaluar_por_observacion(
            esc.repo, id_ficha, t22.T1, esc.version, nuevo_id=esc.ids
        )
    assert error.value.tabla == "evaluation_channel"
    assert (
        ensamblador.reevaluar_por_observacion(
            esc.repo, id_ficha, t22.T1, esc.version, nuevo_id=esc.ids, omitir_si_no_cabe=True
        )
        == ()
    )
    _afirmar_b1_como_estaba(esc.repo, anterior)
