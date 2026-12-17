"""Pruebas de T46 de req-2026-0001-c-tablero: desglose de costos en el Detalle (CMP-40; DEC-340).

B1 y B2 entran por el cargador real (``Carga`` de ``test_t22_tester``) y se leen con
``ConsultasLectura``; el desglose se recalcula de su ``input_snapshot`` y debe cuadrar con lo
guardado. Las cifras se copian del REQ (B1, B2) y de la tabla del prompt de T46, verificada con
el motor. Datos sintéticos; nada consulta comercios. La prueba ``integracion`` corre contra
PostgreSQL y se salta sin ``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import copy
import html
import re
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

import lectura_datos as datos
from oip.catalogos import Resultado
from oip.lectura.desglose import desglose
from oip.lectura.formato import Codigo
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.web.acceso import generar_token, linea_usuario
from test_t22_tester import CONFIG, T0, Carga, _abrir_b1, _b2
from test_t42_api import CLAVE, app_de_prueba

ZONA = "America/Tijuana"


# --- Apoyo ------------------------------------------------------------------------------------


def _b1(repo=None):
    c = Carga(repo=repo)
    registro, _ = _abrir_b1(c)
    return c, registro.id


def _b2_cargada(repo=None):
    c = Carga(repo=repo)
    renglones = _b2()
    reporte = c.cargar("b2.jsonl", *renglones, en=T0)
    assert reporte.rechazados == 0
    return c, c.evaluacion_de(reporte, renglones[-1]).id


def _memoria(c: Carga) -> ConsultasLecturaMemoria:
    return ConsultasLecturaMemoria(c.repo, CONFIG, ZONA)


def _plano(d):
    """El desglose en valores: (compra, {canal: (costo de venta, margen)})."""

    def costo(x):
        if x is None:
            return None
        return (tuple((p.concepto, p.monto.valor) for p in x.partes), x.total.valor)

    def margen(m):
        if m is None:
            return None
        return (
            m.precio_venta.valor,
            m.costo_venta.valor,
            m.costo_compra.valor,
            m.margen_neto.valor,
            m.devoluciones.valor,
            m.castigo.valor,
            m.margen_ajustado.valor,
        )

    return (
        costo(d.compra),
        {c.canal.codigo: (costo(c.costo_venta), margen(c.margen)) for c in d.canales},
    )


ESPERADO_B1 = (
    ((("Precio", D("29.00")), ("Impuesto", D("2.25"))), D("31.25")),
    {
        "amazon": (
            (
                (("Comisión", D("17.85")), ("Envío", D("14.00")), ("Empaque", D("2.00"))),
                D("33.85"),
            ),
            (D("119"), D("33.85"), D("31.25"), D("53.90"), D("4.17"), D("5.00"), D("44.73")),
        ),
        "local": (
            ((("Entrega", D("9.50")),), D("9.50")),
            (D("91.04"), D("9.50"), D("31.25"), D("50.29"), D("0"), D("0"), D("50.29")),
        ),
    },
)

ESPERADO_B2 = (
    ((("Precio", D("79.00")), ("Impuesto", D("6.12"))), D("85.12")),
    {
        "amazon": (
            (
                (("Comisión", D("22.35")), ("Envío", D("12.00")), ("Empaque", D("2.00"))),
                D("36.35"),
            ),
            (D("149"), D("36.35"), D("85.12"), D("27.53"), D("5.22"), D("5.00"), D("17.31")),
        ),
        "local": (
            ((("Entrega", D("9.50")),), D("9.50")),
            (D("116.10"), D("9.50"), D("85.12"), D("21.48"), D("0"), D("0"), D("21.48")),
        ),
    },
)


def _con_impuesto_alterado(entrada):
    alterada = copy.deepcopy(dict(entrada))
    ubicacion = alterada["oferta"]["observacion"]["taxLocation"]
    alterada["configuracion"]["contenido"]["taxes"]["locations"][ubicacion]["rate_pct"] = "9.00"
    return alterada


def _con_envio_alterado(entrada):
    alterada = copy.deepcopy(dict(entrada))
    for rango in alterada["configuracion"]["contenido"]["shipping"]["weight_bands"]:
        rango["shipping"] = "15.00"
    return alterada


# --- 46.1 desglose.py ---------------------------------------------------------------------------


@pytest.mark.scenario("B1")
def test_b1_desglose_desde_el_registro_guardado():
    c, id_ = _b1()
    consultas = _memoria(c)
    d = desglose(consultas.entrada(id_), consultas.evaluacion(id_))
    assert _plano(d) == ESPERADO_B1
    assert [p.monto.texto for p in d.compra.partes] == ["$29.00", "$2.25"]
    assert d.compra.total.texto == "$31.25"


@pytest.mark.scenario("B2")
def test_b2_desglose_con_venta_local_y_entrega():
    c, id_ = _b2_cargada()
    consultas = _memoria(c)
    d = desglose(consultas.entrada(id_), consultas.evaluacion(id_))
    assert _plano(d) == ESPERADO_B2
    (local,) = [x for x in d.canales if x.canal.codigo == "local"]
    assert local.costo_venta.total.texto == "$9.50"


@pytest.mark.scenario("B1")
def test_con_el_impuesto_alterado_la_compra_no_sale_y_el_resto_sigue():
    c, id_ = _b1()
    consultas = _memoria(c)
    d = desglose(_con_impuesto_alterado(consultas.entrada(id_)), consultas.evaluacion(id_))
    compra, canales = _plano(d)
    assert compra is None
    assert canales == ESPERADO_B1[1]


@pytest.mark.scenario("B1")
def test_con_el_envio_alterado_el_costo_de_venta_de_amazon_no_sale():
    c, id_ = _b1()
    consultas = _memoria(c)
    d = desglose(_con_envio_alterado(consultas.entrada(id_)), consultas.evaluacion(id_))
    compra, canales = _plano(d)
    assert compra == ESPERADO_B1[0]
    assert canales["amazon"] == (None, ESPERADO_B1[1]["amazon"][1])
    assert canales["local"] == ESPERADO_B1[1]["local"]


@pytest.mark.scenario("B1")
@pytest.mark.parametrize("entrada", [None, {"x": 1}, {}, {"configuracion": None}])
def test_sin_entrada_o_ilegible_no_hay_desglose_ni_error(entrada):
    c, id_ = _b1()
    assert desglose(entrada, _memoria(c).evaluacion(id_)) is None


@pytest.mark.scenario("B1")
def test_un_rechazo_de_validacion_no_lleva_desglose():
    c, id_ = _b1()
    consultas = _memoria(c)
    detalle = consultas.evaluacion(id_)
    rechazo = type(detalle)(
        **{
            **{f: getattr(detalle, f) for f in detalle.__dataclass_fields__},
            "resultado": Codigo.de(Resultado.RECHAZADA_VALIDACION),
        }
    )
    assert desglose(consultas.entrada(id_), rechazo) is None


def test_el_b1_de_lectura_datos_no_cuadra_y_no_trae_desglose_de_compra():
    """Su ``input_snapshot`` trae precio 40.00, pero lo guardado es 31.25 de compra."""
    sembrados = datos.sembrar()
    consultas = ConsultasLecturaMemoria(sembrados.repo, sembrados.config, ZONA)
    d = desglose(consultas.entrada(datos.B1), consultas.evaluacion(datos.B1))
    assert d is None or d.compra is None


def test_el_modulo_no_redondea_ni_usa_float():
    from pathlib import Path

    fuente = (
        Path(__file__).resolve().parent.parent / "src" / "oip" / "lectura" / "desglose.py"
    ).read_text(encoding="utf-8")
    for prohibido in ("quantize", "round(", "float", "canales._"):
        assert prohibido not in fuente


# --- 46.2 Detalle y API ---------------------------------------------------------------------


@pytest.fixture(scope="module")
def credenciales():
    token, linea_token = generar_token("lector")
    return linea_usuario("ana", CLAVE), token, linea_token


class _EntradaAlterada:
    """Doble de ``ConsultasLectura``: delega todo y devuelve la entrada con el impuesto
    alterado."""

    def __init__(self, consultas):
        self._consultas = consultas

    def __getattr__(self, nombre):
        return getattr(self._consultas, nombre)

    def entrada(self, id_):
        return _con_impuesto_alterado(self._consultas.entrada(id_))


@pytest.fixture
def cliente(tmp_path, credenciales):
    def _cliente(consultas):
        app = app_de_prueba(consultas, tmp_path, credenciales)
        return TestClient(app, headers={"Authorization": f"Bearer {credenciales[1]}"})

    return _cliente


def _bloque(texto: str) -> str:
    inicio = texto.index("Desglose del margen")
    return texto[inicio : texto.index("Datos usados", inicio)]


@pytest.mark.scenario("B1")
def test_el_detalle_de_b1_muestra_el_desglose_despues_de_los_canales(cliente):
    c, id_ = _b1()
    r = cliente(_memoria(c)).get(f"/evaluaciones/{id_}")
    assert r.status_code == 200
    texto = html.unescape(r.text)
    assert texto.index("Eje 2 · los canales") < texto.index("Desglose del margen")
    bloque = _bloque(texto)
    for cifra in ("$29.00", "$2.25", "$31.25", "$17.85", "$14.00", "$2.00", "$33.85"):
        assert cifra in bloque
    for concepto in ("− Costo de venta", "= Margen neto", "− Castigo por baja", "$44.73"):
        assert concepto in bloque
    assert 'class="desglose"' in bloque
    assert "<h3>Costo de compra</h3>" in bloque
    assert "style=" not in bloque


@pytest.mark.scenario("B1")
def test_con_la_entrada_alterada_no_sale_la_compra_y_siguen_los_totales(cliente):
    c, id_ = _b1()
    r = cliente(_EntradaAlterada(_memoria(c))).get(f"/evaluaciones/{id_}")
    assert r.status_code == 200
    texto = html.unescape(r.text)
    bloque = _bloque(texto)
    assert "<h3>Costo de compra</h3>" not in bloque
    assert "$29.00" not in bloque and "Impuesto" not in bloque
    assert "$33.85" in bloque  # el costo de venta de Amazon sí cuadra
    # Los totales del eje 1 y de los canales siguen.
    antes = texto[: texto.index("Desglose del margen")]
    assert re.search(r"Costo de compra</dt><dd>\$31\.25", antes)
    assert "$44.73" in antes


def test_un_rechazo_no_lee_la_entrada_ni_muestra_el_bloque(cliente):
    from test_t43_vistas import ID_A, Doble, _detalle

    class _SinEntrada(Doble):
        def entrada(self, id_):
            raise AssertionError("un rechazo no lee la entrada")

    rechazo = _detalle(
        resultado=Codigo.de(Resultado.RECHAZADA_VALIDACION), canales=(), canal_elegido=None
    )
    api = cliente(_SinEntrada([], [rechazo]))
    r = api.get(f"/evaluaciones/{ID_A}")
    assert r.status_code == 200
    assert "Desglose del margen" not in r.text
    assert api.get(f"/api/v1/evaluaciones/{ID_A}").json()["desglose"] is None


@pytest.mark.scenario("B1")
def test_la_api_trae_el_desglose_en_el_detalle(cliente):
    c, id_ = _b1()
    cuerpo = cliente(_memoria(c)).get(f"/api/v1/evaluaciones/{id_}").json()
    assert cuerpo["desglose"]["compra"]["total"]["valor"] == "31.25"
    assert [x["canal"]["codigo"] for x in cuerpo["desglose"]["canales"]] == ["amazon", "local"]
    amazon = cuerpo["desglose"]["canales"][0]["costo_venta"]
    assert [p["monto"]["valor"] for p in amazon["partes"]] == ["17.85", "14.00", "2.00"]


@pytest.mark.scenario("B1")
def test_la_api_con_la_entrada_alterada_da_compra_null(cliente):
    c, id_ = _b1()
    cuerpo = cliente(_EntradaAlterada(_memoria(c))).get(f"/api/v1/evaluaciones/{id_}").json()
    assert cuerpo["desglose"]["compra"] is None
    assert cuerpo["desglose"]["canales"]


@pytest.mark.scenario("B1")
def test_ninguna_lista_lleva_desglose(cliente):
    c, _ = _b1()
    api = cliente(_memoria(c))
    r = api.get("/api/v1/evaluaciones", params={"vista": "historial"})
    assert r.status_code == 200
    assert "desglose" not in r.text
    r = api.get("/api/v1/evaluaciones", params={"vista": "historial", "formato": "csv"})
    assert r.status_code == 200
    assert "desglose" not in r.text.lower()


# --- PostgreSQL -------------------------------------------------------------------------------


@pytest.fixture
def motor_postgres():
    from alembic import command
    from alembic.config import Config

    from oip.persistencia.repositorios import crear_motor
    from test_t22_tester import RAIZ, _limpiar, _url

    motor_db = crear_motor(_url())
    _limpiar(motor_db)
    try:
        with motor_db.begin() as conexion:
            config = Config(str(RAIZ / "alembic.ini"))
            config.attributes["connection"] = conexion
            command.upgrade(config, "head")
        yield motor_db
    finally:
        _limpiar(motor_db)
        motor_db.dispose()


@pytest.mark.integracion
@pytest.mark.scenario("B1")
def test_b1_contra_postgres_da_el_mismo_desglose_que_en_memoria(motor_postgres):
    from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
    from oip.persistencia.repositorios import RepositorioPostgres

    _, id_ = _b1(repo=RepositorioPostgres(motor_postgres))
    consultas = ConsultasLecturaPostgres(motor_postgres, CONFIG, ZONA)
    d = desglose(consultas.entrada(id_), consultas.evaluacion(id_))
    assert _plano(d) == ESPERADO_B1
