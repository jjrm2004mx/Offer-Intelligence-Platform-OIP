"""Pruebas del developer para T26 (DEC-290): la oferta se lee completa en la carga.

Al leer una observación guardada para evaluarla, el ensamblador (CMP-21) completa ``brand``,
``model`` y ``gtin`` desde su producto (TAB-03 y su identificador ``gtin``), así que la
primera evaluación de ``cargar`` / ``oip cargar``, las pendientes de DEC-284 y, por su
``input_snapshot`` (DEC-265), la reevaluación aplican las listas de PAR-05 por marca o
producto (REQ §3.2 pasos 2 y 7, §6 "Listas", S-07, S-09, S-21; RN-006). ``content`` sigue sin
columna. RNF-3: ``recalcular`` coincide.

Todo entra por el camino real (``cargar`` sobre ``RepositorioMemoria``; la CLI en una prueba).
Reusa los fixtures sintéticos de B1 y B9 (b) de ``test_t22_tester`` (comercios de example.com;
el dominio de la ficha de Amazon sale de PAR-02). La publicación de particular sale del
fixture ``tests/fixtures/observaciones/b18_particular.json``. Ninguna prueba abre una URL; el
instante es explícito; los ids son deterministas. Las pruebas ``integracion`` corren contra
PostgreSQL y se saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import json
from typing import Any
from uuid import UUID

import pytest

from oip import cli
from oip.catalogos import Canal, CausaCanalCerrado, EstadoCanal, Motivo, Nivel, Resultado
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import motor
from oip.evaluacion.contexto import ContextoEvaluacion, ErrorSerializacion
from oip.persistencia.ensamblador import recalcular
from oip.persistencia.repositorios import IdentificadorProducto, RepositorioMemoria
from test_t22_tester import (
    GTIN_SIERRA,
    RAIZ,
    SIERRA,
    T0,
    T1,
    TIJUANA,
    Carga,
    _abrir_b1,
    _afirmar_b1,
    _canal,
    _config,
    _config_restringida,
    _FallaEn,
    _ficha_b9_b,
    _historial_b1,
    _oferta_b1,
    _segunda,
    jsonl,
    repo_postgres,  # noqa: F401  (fixture de PostgreSQL)
)

GTIN14 = GTIN_SIERRA.zfill(14)
#: Otro GTIN-12 sintético con dígito verificador válido (para un producto con dos GTIN).
GTIN_OTRO = "036000291452"
GTIN_OTRO14 = GTIN_OTRO.zfill(14)
B18 = json.loads(
    (RAIZ / "tests" / "fixtures" / "observaciones" / "b18_particular.json").read_text("utf-8")
)


def _oferta_de(registro):
    return registro.entrada.oferta.observacion


def _cerrado_por_restriccion(registro) -> None:
    """Amazon cerrado con ``NO VENDIBLE EN AMAZON (POR AHORA)`` y Muy recomendable en venta
    local, como B25/B26 (a)."""
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in amazon.causas_cerrado
    assert (registro.canal_elegido, registro.nivel_aviso) == (Canal.LOCAL, Nivel.MUY_RECOMENDABLE)


# --- La oferta completa en la primera evaluación -------------------------------------------


@pytest.mark.scenario("B1")
def test_b1_por_archivo_la_oferta_lleva_marca_modelo_y_gtin_del_producto():
    """Sin listas, B1 por archivo da lo mismo que antes (no cambia el resultado) y su
    ``input_snapshot`` lleva la marca, el modelo y el GTIN (como GTIN-14, el identificador
    guardado); ``content`` sigue ausente (sin columna). RNF-3: recalcular coincide."""
    c = Carga()
    registro, _ = _abrir_b1(c)
    _afirmar_b1(registro)
    oferta = _oferta_de(registro)
    assert (oferta.brand, oferta.model, oferta.gtin, oferta.content) == (
        SIERRA["brand"],
        SIERRA["model"],
        GTIN14,
        None,
    )
    snapshot = json.loads(registro.entrada.a_json())["oferta"]["observacion"]
    assert (snapshot["brand"], snapshot["model"], snapshot["gtin"]) == (
        SIERRA["brand"],
        SIERRA["model"],
        GTIN14,
    )
    assert ContextoEvaluacion.desde_json(registro.entrada.a_json()) == registro.entrada
    assert recalcular(c.repo, registro.id).coincide is True
    # El historial se sigue leyendo de las columnas (DEC-265): sin marca ni GTIN.
    assert all(h.observacion.brand is None for h in registro.entrada.historial)


@pytest.mark.parametrize(
    ("clave", "valor"),
    [
        pytest.param("amazon_restricted_brands", SIERRA["brand"], id="marca"),
        pytest.param(
            "amazon_restricted_brands", f"' {SIERRA['brand'].upper()} '", id="marca-mayusculas"
        ),
        pytest.param("amazon_restricted_products", f"{{gtin: '{GTIN_SIERRA}'}}", id="gtin-12"),
        pytest.param(
            "amazon_restricted_products", f"{{gtin: '0{GTIN_SIERRA}'}}", id="gtin-13-equivalente"
        ),
        pytest.param("amazon_restricted_products", f"{{gtin: '{GTIN14}'}}", id="gtin-14"),
        pytest.param(
            "amazon_restricted_products",
            f"{{brand: {SIERRA['brand'].lower()}, model: {SIERRA['model']}}}",
            id="marca-y-modelo",
        ),
    ],
)
@pytest.mark.scenario("B1")
def test_restringido_en_amazon_cierra_amazon_por_archivo(clave, valor):
    """REQ §3.2 paso 7, §6 Listas, S-09: B1 por archivo con la marca o el producto (GTIN en
    cualquiera de sus formas equivalentes, o marca + modelo) en la lista de restringidos de
    Amazon cierra Amazon y queda Muy recomendable en venta local; recalcular coincide."""
    c = Carga(_config_restringida(clave, valor))
    registro, _ = _abrir_b1(c)
    _cerrado_por_restriccion(registro)
    assert _canal(registro, Canal.LOCAL).ganancia_total is not None
    assert recalcular(c.repo, registro.id).coincide is True


@pytest.mark.parametrize(
    ("clave", "valor"),
    [
        pytest.param("amazon_restricted_brands", "OtraMarcaT26", id="otra-marca"),
        pytest.param("amazon_restricted_products", f"{{gtin: '{GTIN_OTRO}'}}", id="otro-gtin"),
        pytest.param(
            "amazon_restricted_products",
            f"{{brand: {SIERRA['brand']}, model: OTRO-T26}}",
            id="otro-modelo",
        ),
    ],
)
def test_lista_de_otro_producto_no_cierra_amazon(clave, valor):
    """Control: la lista con otra marca, otro GTIN u otro modelo no toca B1."""
    c = Carga(_config_restringida(clave, valor))
    registro, _ = _abrir_b1(c)
    _afirmar_b1(registro)


@pytest.mark.parametrize(
    ("clave", "valor"),
    [
        pytest.param("hazmat_brands", SIERRA["brand"], id="marca"),
        pytest.param("hazmat_products", f"{{gtin: '{GTIN_SIERRA}'}}", id="producto-gtin"),
    ],
)
@pytest.mark.scenario("B1")
def test_material_peligroso_por_archivo(clave, valor):
    """REQ §3.2.3 y S-07: la marca o el producto en la lista de material peligroso deja la
    marca ``MATERIAL PELIGROSO`` en Amazon, cargado por archivo; recalcular coincide."""
    c = Carga(_config_restringida(clave, valor))
    registro, _ = _abrir_b1(c)
    assert "MATERIAL PELIGROSO" in _canal(registro, Canal.AMAZON).marcas
    assert recalcular(c.repo, registro.id).coincide is True


def _particular(**cambios: Any) -> dict[str, Any]:
    """B18 (fixture) en una categoría sin ``provenance_risk``: el riesgo solo puede venir de
    la lista por marca o producto."""
    datos = {k: v for k, v in B18.items() if k != "_nota"}
    datos.update(
        recordType="observation",
        category="home_lighting",
        extractedAt=(T0 - dt.timedelta(hours=2)).isoformat(),
    )
    datos.update(cambios)
    return datos


@pytest.mark.parametrize(
    ("clave", "valor", "motivos"),
    [
        pytest.param(None, None, (Motivo.PARTICULAR,), id="sin-lista"),
        pytest.param(
            "provenance_risk_brands",
            B18["brand"],
            (Motivo.PARTICULAR, Motivo.RIESGO_DE_PROCEDENCIA),
            id="marca",
        ),
        pytest.param(
            "provenance_risk_products",
            f"{{brand: {B18['brand']}, model: {B18['model']}}}",
            (Motivo.PARTICULAR, Motivo.RIESGO_DE_PROCEDENCIA),
            id="marca-y-modelo",
        ),
    ],
)
@pytest.mark.scenario("B18")
def test_riesgo_de_procedencia_por_archivo(clave, valor, motivos):
    """RN-015 §4 y S-21: la publicación de un particular con la marca (o marca + modelo) en
    la lista de riesgo de procedencia queda en revisión con ``RIESGO DE PROCEDENCIA``, cargada
    por archivo; sin la lista, solo ``PARTICULAR``. Recalcular coincide."""
    c = Carga() if clave is None else Carga(_config_restringida(clave, valor))
    oferta = _particular()
    reporte = c.cargar("b18.jsonl", oferta, en=T0)
    assert reporte.rechazados == 0
    registro = c.evaluacion_de(reporte, oferta)
    # Sin comparables de usados también lleva SIN REFERENCIA DE USADOS; aquí cuentan los
    # motivos de particular (REQ §3.2.3).
    de_particular = (Motivo.PARTICULAR, Motivo.RIESGO_DE_PROCEDENCIA)
    assert tuple(m for m in registro.motivos if m in de_particular) == motivos
    assert registro.resultado is Resultado.REVISION_MANUAL
    assert (_oferta_de(registro).brand, _oferta_de(registro).gtin) == (B18["brand"], None)
    assert recalcular(c.repo, registro.id).coincide is True


# --- Marca, modelo y GTIN salen del producto -----------------------------------------------


def test_la_marca_sale_del_producto_no_de_la_publicacion():
    """La marca y el modelo de la oferta son los del producto (TAB-03), no los del renglón: la
    oferta de B1 con otra marca escrita, pero el mismo GTIN, es el producto del historial y
    lleva su marca. Con la marca del renglón en la lista, Amazon no se cierra; con la del
    producto, sí."""
    distinta = _oferta_b1(brand="MarcaEscritaT26", model="MOD-ESCRITO")
    c = Carga(_config_restringida("amazon_restricted_brands", "MarcaEscritaT26"))
    registro, _ = _abrir_b1(c, distinta)
    assert (_oferta_de(registro).brand, _oferta_de(registro).model) == (
        SIERRA["brand"],
        SIERRA["model"],
    )
    _afirmar_b1(registro)

    c = Carga(_config_restringida("amazon_restricted_brands", SIERRA["brand"]))
    registro, _ = _abrir_b1(c, distinta)
    _cerrado_por_restriccion(registro)


def test_producto_sin_gtin_deja_el_gtin_ausente():
    """Vacío = ausente: un producto sin identificador ``gtin`` deja ``gtin`` en ``None``; la
    marca y el modelo siguen aplicando la lista por marca + modelo."""
    sin_gtin = [{k: v for k, v in r.items() if k != "gtin"} for r in _historial_b1()]
    oferta = {k: v for k, v in _oferta_b1().items() if k != "gtin"}
    lista = f"{{brand: {SIERRA['brand']}, model: {SIERRA['model']}}}"
    c = Carga(_config_restringida("amazon_restricted_products", lista))
    reporte = c.cargar("b1.jsonl", *sin_gtin, oferta, en=T0)
    registro = c.evaluacion_de(reporte, oferta)
    assert (_oferta_de(registro).brand, _oferta_de(registro).gtin) == (SIERRA["brand"], None)
    _cerrado_por_restriccion(registro)
    assert recalcular(c.repo, registro.id).coincide is True


def test_producto_sin_marca_ni_modelo_deja_esos_campos_ausentes():
    """Un producto identificado solo por GTIN deja ``brand`` y ``model`` en ``None`` y aplica
    la lista por GTIN."""
    sin_marca = [
        {k: v for k, v in r.items() if k not in ("brand", "model")} for r in _historial_b1()
    ]
    oferta = {k: v for k, v in _oferta_b1().items() if k not in ("brand", "model")}
    c = Carga(_config_restringida("amazon_restricted_products", f"{{gtin: '{GTIN_SIERRA}'}}"))
    reporte = c.cargar("b1.jsonl", *sin_marca, oferta, en=T0)
    registro = c.evaluacion_de(reporte, oferta)
    o = _oferta_de(registro)
    assert (o.brand, o.model, o.gtin) == (None, None, GTIN14)
    _cerrado_por_restriccion(registro)


def _otro_gtin():
    """Observación de la segunda cadena con ``GTIN_OTRO`` y la misma marca + modelo: el
    producto de B1 gana un segundo GTIN (design.md §10 punto 7)."""
    return _segunda("124.00", (T0 - dt.timedelta(hours=5)).isoformat(), gtin=GTIN_OTRO)


def _b1_con_dos_gtin(c: Carga, oferta=None):
    oferta = _oferta_b1() if oferta is None else oferta
    reporte = c.cargar("b1.jsonl", *_historial_b1(), _otro_gtin(), oferta, en=T0)
    assert reporte.rechazados == 0
    return c.evaluacion_de(reporte, oferta)


def test_producto_con_dos_gtin_toma_el_menor_y_lleva_todos():
    """Un producto con dos GTIN lleva el menor en ``gtin``, sin depender del orden de lectura
    (RNF-3), y los dos en ``gtins_producto``, en orden (DEC-297), también en el snapshot."""
    menor = min(GTIN14, GTIN_OTRO14)
    c = Carga()
    registro = _b1_con_dos_gtin(c)
    _afirmar_b1(registro)
    assert _oferta_de(registro).gtin == menor
    assert registro.entrada.oferta.gtins_producto == tuple(sorted({GTIN14, GTIN_OTRO14}))
    snapshot = json.loads(registro.entrada.a_json())["oferta"]
    assert snapshot["gtins_producto"] == sorted({GTIN14, GTIN_OTRO14})
    gtins = [i.valor for i in c.repo.identificadores_del_producto(registro.id_producto)]
    assert sorted({GTIN14, GTIN_OTRO14}) == [g for g in gtins if g.isdigit()]
    # El historial y las fichas se leen de las columnas: sin GTIN del producto.
    assert all(h.gtins_producto == () for h in registro.entrada.historial)
    assert all(f.gtins_producto == () for f in registro.entrada.fichas_amazon)
    assert recalcular(c.repo, registro.id).coincide is True


@pytest.mark.parametrize(
    "valor",
    [
        pytest.param(GTIN_OTRO, id="gtin-12"),
        pytest.param(GTIN_OTRO14, id="gtin-14"),
    ],
)
@pytest.mark.scenario("B4")
def test_dos_gtin_caso_inverso_renglon_con_el_menor_y_lista_con_el_otro(valor):
    """DEC-297, caso inverso al del tester: el renglón de la oferta trae ``GTIN_SIERRA`` (el
    menor) y la lista de restringidos trae ``GTIN_OTRO`` (el otro GTIN del mismo producto):
    Amazon cerrado (S-09, RN-013)."""
    assert GTIN14 < GTIN_OTRO14
    c = Carga(_config_restringida("amazon_restricted_products", f"{{gtin: '{valor}'}}"))
    registro = _b1_con_dos_gtin(c)
    assert _oferta_de(registro).gtin == GTIN14
    _cerrado_por_restriccion(registro)
    assert recalcular(c.repo, registro.id).coincide is True


def test_dos_gtin_en_dos_listas_distintas():
    """DEC-297: un GTIN del producto en ``hazmat_products`` y el otro en
    ``amazon_restricted_products``: aplican las dos listas (Amazon cerrado por la restricción
    y la marca ``MATERIAL PELIGROSO``)."""
    config = _config(
        ("  hazmat_products: []\n", f"  hazmat_products: [{{gtin: '{GTIN_SIERRA}'}}]\n"),
        (
            "  amazon_restricted_products: []\n",
            f"  amazon_restricted_products: [{{gtin: '{GTIN_OTRO}'}}]\n",
        ),
    )
    c = Carga(config)
    registro = _b1_con_dos_gtin(c)
    _cerrado_por_restriccion(registro)
    assert "MATERIAL PELIGROSO" in _canal(registro, Canal.AMAZON).marcas
    assert recalcular(c.repo, registro.id).coincide is True

    # Cada lista sola también aplica con el GTIN que no es el de la oferta.
    c = Carga(_config_restringida("hazmat_products", f"{{gtin: '{GTIN_OTRO}'}}"))
    registro = _b1_con_dos_gtin(c)
    assert "MATERIAL PELIGROSO" in _canal(registro, Canal.AMAZON).marcas


# --- DEC-284 y la reevaluación -------------------------------------------------------------


@pytest.mark.scenario("B1")
def test_pendiente_de_dec_284_tambien_cierra_amazon(monkeypatch):
    """DEC-284: la carga de B1 falla en la oferta (la última evaluación); la carga siguiente
    la evalúa como pendiente, también con la oferta completa: Amazon cerrado por la marca."""
    c = Carga(_config_restringida("amazon_restricted_brands", SIERRA["brand"]))
    renglones = [*_historial_b1(), _oferta_b1()]
    n_origen = sum(1 for r in renglones if "amazonListing" not in r)
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEn(n_origen, original))
    with pytest.raises(RuntimeError):
        c.cargar("b1.jsonl", *renglones, en=T0)
    monkeypatch.setattr(motor, "evaluar", original)

    otra = c.cargar("b1.jsonl", *renglones, en=T0)

    (pendiente,) = [
        r
        for r in map(c.repo.leer_evaluacion, otra.reevaluaciones)
        if r.id_observacion_oferta == c.id_obs(_oferta_b1())
    ]
    assert pendiente.id_evaluacion_anterior is None
    assert _oferta_de(pendiente).brand == SIERRA["brand"]
    _cerrado_por_restriccion(pendiente)
    assert recalcular(c.repo, pendiente.id).coincide is True


@pytest.mark.scenario("B9 (b)")
def test_la_reevaluacion_hereda_la_oferta_completa_y_cierra_amazon():
    """DEC-265 + DEC-290: la reevaluación de B9 (b) toma la oferta completa del
    ``input_snapshot`` y Amazon sigue cerrado por la marca; recalcular coincide en las dos."""
    c = Carga(_config_restringida("amazon_restricted_brands", SIERRA["brand"]))
    anterior, _ = _abrir_b1(c)
    _cerrado_por_restriccion(anterior)
    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.entrada.oferta == anterior.entrada.oferta
    amazon = _canal(nueva, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in amazon.causas_cerrado
    assert recalcular(c.repo, nueva.id).coincide is True
    assert recalcular(c.repo, anterior.id).coincide is True


@pytest.mark.scenario("B1")
def test_oip_cargar_por_la_cli_cierra_amazon(tmp_path):
    """``oip cargar`` (CLI, CTR-07) con ``--instante``: B1 con la marca restringida deja la
    oportunidad abierta en venta local con Amazon cerrado."""
    c = Carga(_config_restringida("amazon_restricted_brands", SIERRA["brand"]))
    b1 = tmp_path / "b1.jsonl"
    b1.write_bytes(jsonl(*_historial_b1(), _oferta_b1()))

    def sin_reloj():
        raise AssertionError("con --instante la CLI no lee el reloj")

    codigo = cli.main(
        ["cargar", str(b1), "--instante", T0.isoformat()],
        repositorio=lambda: c.repo,
        reloj=sin_reloj,
        salida=io.StringIO(),
        errores=io.StringIO(),
    )
    assert codigo == 0
    (abierta,) = c.repo.oportunidades_abiertas(instante=T0)
    _cerrado_por_restriccion(abierta)


@pytest.mark.scenario("B4")
def test_pendiente_de_dec_284_con_el_gtin_no_menor_restringido(monkeypatch):
    """DEC-284 + DEC-297: la carga con el producto de dos GTIN falla en la oferta; la
    siguiente la evalúa como pendiente con ``gtins_producto`` completos y la lista con el GTIN
    que no es el menor cierra Amazon."""
    c = Carga(_config_restringida("amazon_restricted_products", f"{{gtin: '{GTIN_OTRO}'}}"))
    renglones = [*_historial_b1(), _otro_gtin(), _oferta_b1()]
    n_origen = sum(1 for r in renglones if "amazonListing" not in r)
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEn(n_origen, original))
    with pytest.raises(RuntimeError):
        c.cargar("b1.jsonl", *renglones, en=T0)
    monkeypatch.setattr(motor, "evaluar", original)

    otra = c.cargar("b1.jsonl", *renglones, en=T0)

    (pendiente,) = [
        r
        for r in map(c.repo.leer_evaluacion, otra.reevaluaciones)
        if r.id_observacion_oferta == c.id_obs(_oferta_b1())
    ]
    assert _oferta_de(pendiente).gtin == GTIN14
    assert GTIN_OTRO14 in pendiente.entrada.oferta.gtins_producto
    _cerrado_por_restriccion(pendiente)
    assert recalcular(c.repo, pendiente.id).coincide is True


@pytest.mark.scenario("B9 (b)")
def test_la_reevaluacion_con_el_gtin_no_menor_restringido_cierra_amazon():
    """DEC-265 + DEC-297: la reevaluación de B9 (b) toma del ``input_snapshot`` la oferta con
    sus ``gtins_producto`` y la lista con el GTIN que no es el menor sigue cerrando Amazon."""
    c = Carga(_config_restringida("amazon_restricted_products", f"{{gtin: '{GTIN_OTRO}'}}"))
    anterior = _b1_con_dos_gtin(c)
    _cerrado_por_restriccion(anterior)
    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.entrada.oferta == anterior.entrada.oferta
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in _canal(nueva, Canal.AMAZON).causas_cerrado
    assert recalcular(c.repo, nueva.id).coincide is True


# --- Snapshot viejo y contrato de gtins_producto (CTR-06, DEC-297) -------------------------


def _sin_gtins_producto(texto: str) -> str:
    """El ``input_snapshot`` como lo guardaba T26 antes de DEC-297: sin ``gtins_producto`` en
    ninguna observación registrada."""
    datos = json.loads(texto)

    def quitar(valor):
        if isinstance(valor, dict):
            valor.pop("gtins_producto", None)
            for v in valor.values():
                quitar(v)
        elif isinstance(valor, list):
            for v in valor:
                quitar(v)

    quitar(datos)
    viejo = json.dumps(datos, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert "gtins_producto" not in viejo
    return viejo


def test_snapshot_viejo_sin_gtins_producto_se_lee_vacio_y_recalcular_coincide():
    """DEC-297: un ``input_snapshot`` guardado sin ``gtins_producto`` se lee con el campo
    vacío y ``recalcular`` no se rompe (coincide)."""
    from oip.persistencia import tablas

    c = Carga()
    registro, _ = _abrir_b1(c)
    (fila,) = [f for f in c.repo._t(tablas.evaluation).filas if f["id"] == registro.id]
    fila["input_snapshot"] = _sin_gtins_producto(fila["input_snapshot"])

    leido = c.repo.leer_evaluacion(registro.id)
    assert leido.entrada.oferta.gtins_producto == ()
    assert all(h.gtins_producto == () for h in leido.entrada.historial)
    assert _oferta_de(leido).gtin == GTIN14
    assert recalcular(c.repo, registro.id).coincide is True


def test_el_campo_agregado_no_afloja_las_demas_claves():
    """DEC-238 sigue: solo ``gtins_producto`` puede faltar; otra clave que falte o una que
    sobre se rechaza."""
    c = Carga()
    registro, _ = _abrir_b1(c)
    datos = json.loads(registro.entrada.a_json())
    del datos["oferta"]["id_producto"]
    with pytest.raises(ErrorSerializacion):
        ContextoEvaluacion.desde_json(json.dumps(datos))
    datos = json.loads(registro.entrada.a_json())
    datos["oferta"]["sobra"] = []
    with pytest.raises(ErrorSerializacion):
        ContextoEvaluacion.desde_json(json.dumps(datos))


@pytest.mark.parametrize(
    ("gtins", "error"),
    [
        pytest.param((GTIN_OTRO14, GTIN14), ValueError, id="desordenados"),
        pytest.param((GTIN14, GTIN14), ValueError, id="repetidos"),
        pytest.param((GTIN_SIERRA,), ValueError, id="no-gtin-14"),
        pytest.param(("",), ValueError, id="vacio"),
        pytest.param([GTIN14], TypeError, id="lista"),
        pytest.param((int(GTIN14),), TypeError, id="entero"),
    ],
)
def test_gtins_producto_se_valida(gtins, error):
    """``gtins_producto``: tupla de GTIN-14, en orden y sin repetidos (tipos estrictos,
    DEC-238). El mensaje no lleva el valor."""
    c = Carga()
    registro, _ = _abrir_b1(c)
    with pytest.raises(error) as excinfo:
        dataclasses.replace(registro.entrada.oferta, gtins_producto=gtins)
    assert GTIN14 not in str(excinfo.value)


def test_es_el_producto_exige_una_tupla_de_textos():
    from oip.configuracion import ProductoRef
    from oip.evaluacion.canales._base import _es_el_producto

    ref = ProductoRef(gtin=GTIN_OTRO)
    oferta = leer_observacion(
        {k: v for k, v in _oferta_b1().items() if k != "recordType"}, zona=TIJUANA
    )
    assert _es_el_producto(ref, oferta, (GTIN_OTRO14,)) is True
    assert _es_el_producto(ref, oferta) is False
    with pytest.raises(TypeError):
        _es_el_producto(ref, oferta, [GTIN_OTRO14])


def test_riesgo_de_procedencia_por_cualquier_gtin_del_producto():
    """DEC-297 en ``riesgo_de_procedencia`` y ``motivos_de_particular``: la lista por producto
    con un GTIN del producto que no es el de la oferta también da ``RIESGO DE PROCEDENCIA``."""
    from oip.evaluacion import identificacion

    config = _config_restringida("provenance_risk_products", f"{{gtin: '{GTIN_OTRO}'}}")
    datos = {k: v for k, v in _particular().items() if k != "recordType"}
    oferta = leer_observacion({**datos, "gtin": GTIN_SIERRA}, zona=TIJUANA)
    contenido = config.contenido
    assert identificacion.riesgo_de_procedencia(oferta, contenido) is False
    gtins = (GTIN14, GTIN_OTRO14)
    assert identificacion.riesgo_de_procedencia(oferta, contenido, gtins=gtins) is True
    assert identificacion.motivos_de_particular(oferta, contenido, gtins=gtins) == (
        Motivo.PARTICULAR,
        Motivo.RIESGO_DE_PROCEDENCIA,
    )


# --- Repositorio: identificadores del producto ---------------------------------------------


def _contrato_identificadores(repo, c: Carga) -> None:
    registro, _ = _abrir_b1(c)
    leidos = repo.identificadores_del_producto(registro.id_producto)
    assert leidos == (
        IdentificadorProducto(
            "brand_model", f"{SIERRA['brand'].lower()}|{SIERRA['model'].lower()}"
        ),
        IdentificadorProducto("gtin", GTIN14),
    )
    assert repo.identificadores_del_producto(UUID(int=1)) == ()
    for malo in (str(registro.id_producto), registro.id_producto.int, None):
        with pytest.raises(TypeError) as error:
            repo.identificadores_del_producto(malo)
        assert str(registro.id_producto) not in str(error.value)


def test_identificadores_del_producto_en_memoria():
    """``identificadores_del_producto`` en orden de clase y valor; vacío para un producto
    desconocido; ``TypeError`` sin el valor si el id no es un ``UUID``."""
    repo = RepositorioMemoria()
    _contrato_identificadores(repo, Carga(repo=repo))


# --- Integración (PostgreSQL) --------------------------------------------------------------


@pytest.mark.integracion
def test_identificadores_del_producto_contra_postgres(repo_postgres):  # noqa: F811
    _contrato_identificadores(repo_postgres, Carga(repo=repo_postgres))


@pytest.mark.integracion
@pytest.mark.scenario("B9 (b)")
def test_dec_290_contra_postgres(repo_postgres, monkeypatch):  # noqa: F811
    """Contra PostgreSQL: B1 por archivo con la marca restringida cierra Amazon con la oferta
    completa en el ``input_snapshot``; la pendiente de DEC-284 y la reevaluación de B9 (b)
    también; recalcular coincide en todas."""
    c = Carga(_config_restringida("amazon_restricted_brands", SIERRA["brand"]), repo=repo_postgres)
    renglones = [*_historial_b1(), _oferta_b1()]
    n_origen = sum(1 for r in renglones if "amazonListing" not in r)
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", _FallaEn(n_origen, original))
    with pytest.raises(RuntimeError):
        c.cargar("b1.jsonl", *renglones, en=T0)
    monkeypatch.setattr(motor, "evaluar", original)
    c.cargar("b1.jsonl", *renglones, en=T0)
    (anterior,) = c.repo.oportunidades_abiertas(instante=T0)
    o = _oferta_de(anterior)
    assert (o.brand, o.model, o.gtin) == (SIERRA["brand"], SIERRA["model"], GTIN14)
    _cerrado_por_restriccion(anterior)

    reporte = c.cargar("b9b.jsonl", _ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.entrada.oferta == anterior.entrada.oferta
    assert CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON in _canal(nueva, Canal.AMAZON).causas_cerrado
    assert recalcular(c.repo, anterior.id).coincide is True
    assert recalcular(c.repo, nueva.id).coincide is True
