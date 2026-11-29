"""Pruebas independientes de oip-tester para T27 (oportunidad abierta y reevaluación: orden y
disparo; DEC-291; TAB-12, CMP-18, CMP-21, RNF-4; REQ §3.1 punto 10, §3.2.5, B2 b, B9 b).

Escritas desde el REQ-2026-0001 v2.9 (B1, B9, B9 b, B28 a, §3.1 punto 10, §3.2.5), DEC-284 y
DEC-291. Todo entra por el **camino real**: las observaciones y las fichas se cargan por
archivo JSON Lines con ``cargar`` (CMP-08) o con ``oip cargar`` (CLI) sobre
``RepositorioMemoria`` (y, con ``integracion``, sobre ``RepositorioPostgres`` y la vista
``open_opportunity``). La falla a mitad de carga de DEC-284 se provoca con un
``motor.evaluar`` que falla en una llamada (el mismo recurso de ``test_t22_tester``). Los
valores esperados se copian del REQ.

- **DEC-291 (1):** una observación **vieja** de la publicación de B1, evaluada después (por
  DEC-284 en la carga siguiente o en un archivo posterior), no cierra B1; una **más nueva**
  sí la reemplaza (control); "a un instante" anterior sigue dando B1.
- **DEC-291 (2):** dos cargas con el mismo ``--instante`` (B1 y la ficha de B9 b) dejan
  siempre la reevaluación como la más reciente: 30 veces por ``oip cargar`` con ids
  ``uuid4``, con ids decrecientes (la reevaluación con el id menor) y en una cadena de dos
  reevaluaciones (B9 y después B9 b) al mismo instante.
- **DEC-291 (3):** una pendiente de DEC-284 que cambia el precio de mercado hoy dispara la
  reevaluación: B28 (a) pierde el nivel con aviso → "ya no recomendado"; B1 → B9 no lo pierde
  (control); una pendiente sin referencia cambiada no reevalúa; la pendiente dispara antes que
  la ficha nueva de la misma carga (cadena B9 → B9 b).
- **Migración 0005:** la reversión deja el texto de ``0001`` (copia literal aquí) y, contra
  PostgreSQL, la definición de la vista vuelve a ser la de antes de ``0005``.

Fixtures sintéticos (comercios ``tienda-prueba``, ``tienda-prueba-2`` y ``tienda-prueba-3`` en
example.com; el dominio de la ficha sale de PAR-02). Ninguna prueba abre una URL; el instante
es explícito (zona de PAR-01).
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest

import test_t22_tester as t
from oip import cli
from oip.catalogos import Canal, EstadoCanal, Nivel, ReferenciaPrecio, Resultado
from oip.evaluacion import motor
from oip.persistencia import tablas
from test_t22_tester import repo_postgres  # noqa: F401 - fixture de integración

D = Decimal
RAIZ = Path(__file__).resolve().parent.parent
T0, T1 = t.T0, t.T1
#: Instante de la carga que falla a la mitad (entre T0 y T1).
T_FALLA = T0 + dt.timedelta(minutes=5)

#: TAB-12 como la deja ``0001_esquema`` (copia literal del texto de ``main`` 582a5ef).
_TAB12_0001 = (
    "SELECT latest.* FROM ("
    "SELECT DISTINCT ON (listing_id) * FROM evaluation"
    " WHERE listing_id IS NOT NULL"
    " ORDER BY listing_id, evaluated_at DESC, id DESC"
    ") AS latest WHERE latest.result = 'NIVEL_ASIGNADO'"
)


# --- Auxiliares ------------------------------------------------------------------------------


class IdsDecrecientes(t.Ids):
    """``nuevo_id`` determinista y **decreciente**: cada id es menor que los anteriores y que
    todos los de ``t.Ids`` (para que la reevaluación tenga el id menor)."""

    def __init__(self, base: int = 0x10_0000) -> None:
        super().__init__(base)

    def __call__(self) -> UUID:
        self.n -= 1
        nuevo = UUID(int=self.n)
        self.dados.append(nuevo)
        return nuevo


def _vieja_b1(dias: int = -1, precio: str = "119.00", horas: float = 0):
    """Observación de la **misma publicación** que la oferta de B1 (misma sucursal y enlace),
    de hace ``dias`` días, sin liquidación, a ``precio``."""
    return t._oferta_b1(
        extractedAt=t._en(dias, horas=horas),
        price={"current": precio, "currency": "USD"},
        isClearance=False,
    )


def _target(precio: str, horas: float, base: dt.datetime = T0):
    """La tercera cadena (Target en B9), en línea, disponible confirmada, hace ``horas``."""
    return t._tercera(precio, t._en(horas=horas, base=base))


def _ficha_b9_b_antes_de_t0():
    """La ficha de B9 (b) (botón y mínimo de 60 días en $60), observada 15 min **antes** de
    T0, para cargarla con el mismo instante T0 que B1."""
    return t._ficha("60.00", t._en(horas=0.25), rankMain=6000, sellersNew=5, boughtLastMonth=200)


def _abiertas(c: t.Carga, instante: dt.datetime) -> list[UUID]:
    return [a.id for a in c.repo.oportunidades_abiertas(instante=instante)]


def _de_la_publicacion(c: t.Carga, instante: dt.datetime, id_publicacion: UUID) -> list[UUID]:
    return [
        a.id
        for a in c.repo.oportunidades_abiertas(instante=instante)
        if a.id_publicacion == id_publicacion
    ]


def _cargar_con_falla(c: t.Carga, monkeypatch, nombre: str, *renglones, en: dt.datetime):
    """DEC-284: la carga guarda los renglones y su primera evaluación falla, así que quedan
    guardados sin evaluación y la reevaluación de esa carga no corre."""
    original = motor.evaluar
    monkeypatch.setattr(motor, "evaluar", t._FallaEn(1, original))
    with pytest.raises(RuntimeError):
        c.cargar(nombre, *renglones, en=en)
    monkeypatch.setattr(motor, "evaluar", original)


def _recargar_b1(c: t.Carga, en: dt.datetime):
    """Una carga que no trae nada nuevo (el archivo de B1 otra vez: todo es duplicado); solo
    corre la reevaluación de DEC-284."""
    reporte = c.cargar("b1.jsonl", *t._historial_b1(), t._oferta_b1(), en=en)
    assert (reporte.cargados, reporte.evaluaciones) == (0, ())
    return reporte


def _cli(repo, ruta: Path, instante: dt.datetime) -> None:
    errores = io.StringIO()

    def sin_reloj():
        raise AssertionError("con --instante la CLI no lee el reloj")

    codigo = cli.main(
        ["cargar", str(ruta), "--instante", instante.isoformat()],
        repositorio=lambda: repo,
        reloj=sin_reloj,
        salida=io.StringIO(),
        errores=errores,
    )
    assert codigo == 0, errores.getvalue()


def _vista(motor_db) -> set[UUID]:
    from sqlalchemy import text

    with motor_db.connect() as conexion:
        return set(conexion.execute(text("SELECT id FROM open_opportunity")).scalars())


# =========================================================================================
# DEC-291 (1): una observación vieja evaluada después no cierra la oportunidad
# =========================================================================================


def _caso_vieja_por_dec_284(c: t.Carga, monkeypatch):
    anterior, _ = t._abrir_b1(c)
    t._afirmar_b1(anterior)
    vieja = _vieja_b1()
    _cargar_con_falla(c, monkeypatch, "vieja.jsonl", vieja, en=T_FALLA)
    (pendiente,) = c.repo.observaciones_sin_evaluacion(instante=T1)
    assert pendiente.id == c.id_obs(vieja)
    assert pendiente.id_publicacion == anterior.id_publicacion

    reporte = _recargar_b1(c, T1)

    (de_la_vieja,) = [c.repo.leer_evaluacion(i) for i in reporte.reevaluaciones]
    assert de_la_vieja.id_observacion_oferta == pendiente.id
    assert de_la_vieja.id_publicacion == anterior.id_publicacion
    assert de_la_vieja.evaluado_en == T1 > anterior.evaluado_en
    # Precondición: la vieja ($119 contra el habitual de $119) no es una oportunidad.
    assert de_la_vieja.resultado is not Resultado.NIVEL_ASIGNADO
    return anterior, de_la_vieja


def test_dec_291_1_vieja_de_la_publicacion_evaluada_por_dec_284_no_cierra_b1(monkeypatch):
    """B1 abierta (Muy recomendable, Amazon). Una observación de **ayer** de la misma
    publicación entra en una carga cuya evaluación falla (DEC-284): queda guardada sin
    evaluación. La carga siguiente la evalúa al instante T1 (después de B1) y no da
    ``NIVEL_ASIGNADO``, pero su oferta es más vieja que la de B1 → B1 sigue abierta (DEC-291
    1), también a un instante anterior."""
    c = t.Carga()
    anterior, _ = _caso_vieja_por_dec_284(c, monkeypatch)
    assert _abiertas(c, T1) == [anterior.id]
    assert _abiertas(c, T_FALLA) == [anterior.id]
    assert _abiertas(c, T0) == [anterior.id]
    assert c.repo.observaciones_sin_evaluacion(instante=T1) == ()


def test_dec_291_1_vieja_en_un_archivo_posterior_no_cierra_b1_por_la_cli(tmp_path):
    """La misma observación de ayer, cargada en un archivo posterior por ``oip cargar`` (con
    ``--instante`` T1): se evalúa al instante T1, no da nivel y B1 sigue abierta."""
    c = t.Carga()
    anterior, _ = t._abrir_b1(c)
    vieja = _vieja_b1()
    ruta = tmp_path / "vieja.jsonl"
    ruta.write_bytes(t.jsonl(vieja))

    _cli(c.repo, ruta, T1)

    id_vieja = c.id_obs(vieja)
    filas = [
        f
        for f in c.repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["offer_observation_id"] == id_vieja
    ]
    assert len(filas) == 1
    assert filas[0]["listing_id"] == anterior.id_publicacion
    assert filas[0]["evaluated_at"] > anterior.evaluado_en
    assert filas[0]["result"] != Resultado.NIVEL_ASIGNADO.value
    assert _abiertas(c, T1) == [anterior.id]


def test_dec_291_1_control_una_observacion_mas_nueva_si_cierra_b1():
    """Control: la misma publicación observada **después** que la oferta de B1 (hace 5 min, a
    $119, sin nivel) sí es la más reciente y B1 deja de estar abierta; a T0 sigue abierta."""
    c = t.Carga()
    anterior, _ = t._abrir_b1(c)
    nueva = _vieja_b1(dias=0, horas=-35 / 60)  # T0 + 35 min = T1 - 5 min
    reporte = c.cargar("nueva.jsonl", nueva, en=T1)
    registro = c.evaluacion_de(reporte, nueva)
    assert registro.id_publicacion == anterior.id_publicacion
    assert registro.resultado is not Resultado.NIVEL_ASIGNADO
    assert _abiertas(c, T1) == []
    assert _abiertas(c, T0) == [anterior.id]


def test_dec_291_1_vieja_al_mismo_instante_que_b1_no_la_cierra():
    """La vieja cargada en otro archivo con el **mismo** instante T0 que B1 (misma
    ``evaluated_at``): gana la oferta observada más reciente, sin depender del id. Se repite
    con ids crecientes y decrecientes."""
    for ids in (t.Ids(0x7270_0000), IdsDecrecientes()):
        c = t.Carga()
        anterior, _ = t._abrir_b1(c)
        c.ids = ids
        reporte = c.cargar("vieja.jsonl", _vieja_b1(), en=T0)
        registro = c.evaluacion_de(reporte, _vieja_b1())
        assert registro.evaluado_en == anterior.evaluado_en
        assert _abiertas(c, T0) == [anterior.id]


# =========================================================================================
# DEC-291 (2): la reevaluación gana siempre a su anterior, con el mismo instante
# =========================================================================================


def _reevaluaciones_de(repo, id_anterior: UUID):
    return [
        repo.leer_evaluacion(f["id"])
        for f in repo._t(tablas.evaluation).filas  # noqa: SLF001 - lectura de prueba
        if f["previous_evaluation_id"] == id_anterior
    ]


@pytest.mark.scenario("B9 (b)")
def test_dec_291_2_b9_b_con_el_mismo_instante_30_veces_por_oip_cargar(tmp_path):
    """REQ B9 (b) con dos ``oip cargar`` con el **mismo** ``--instante`` (T0): B1 y después la
    ficha de Amazon con el botón y el mínimo de 60 días en $60 (observada antes de T0). La
    reevaluación (``SIN_NIVEL``, "ya no recomendado") tiene la misma ``evaluated_at`` que B1 y
    gana siempre: ninguna oportunidad abierta, en las 30 corridas con ids ``uuid4`` (antes de
    DEC-291, 13 de 30 dejaban B1 abierta)."""
    b1 = tmp_path / "b1.jsonl"
    b1.write_bytes(t.jsonl(*t._historial_b1(), t._oferta_b1()))
    ficha = tmp_path / "b9b.jsonl"
    ficha.write_bytes(t.jsonl(_ficha_b9_b_antes_de_t0()))
    abiertas_al_final = []
    for _ in range(30):
        c = t.Carga()
        _cli(c.repo, b1, T0)
        (anterior,) = c.repo.oportunidades_abiertas(instante=T0)
        t._afirmar_b1(anterior)
        _cli(c.repo, ficha, T0)
        (nueva,) = _reevaluaciones_de(c.repo, anterior.id)
        assert nueva.evaluado_en == anterior.evaluado_en == T0
        assert nueva.resultado is Resultado.SIN_NIVEL
        assert nueva.ya_no_recomendado is True
        assert t._canal(nueva, Canal.AMAZON).margen_ajustado == D("1.65")
        assert t._canal(nueva, Canal.LOCAL).margen_ajustado == D("5.15")
        abiertas_al_final.append(len(c.repo.oportunidades_abiertas(instante=T0)))
    assert abiertas_al_final == [0] * 30


@pytest.mark.scenario("B9 (b)")
def test_dec_291_2_b9_b_mismo_instante_con_el_id_de_la_reevaluacion_menor():
    """B9 (b) al mismo instante con ids decrecientes en la segunda carga: el id de la
    reevaluación es **menor** que el de B1 y la reevaluación gana igual (no hay desempate por
    id)."""
    c = t.Carga()
    anterior, _ = t._abrir_b1(c)
    c.ids = IdsDecrecientes()
    reporte = c.cargar("b9b.jsonl", _ficha_b9_b_antes_de_t0(), en=T0)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.id < anterior.id
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.evaluado_en == anterior.evaluado_en
    assert nueva.ya_no_recomendado is True
    assert _abiertas(c, T0) == []


def _cadena_al_mismo_instante(c: t.Carga, ids_por_carga):
    """B1, después Target a $99 (B9: reevaluación R1, sigue abierta) y después la ficha de B9
    (b) (R2 sobre R1: pierde el nivel), las tres cargas con el instante T0."""
    c.ids = ids_por_carga[0]
    anterior, _ = t._abrir_b1(c)
    c.ids = ids_por_carga[1]
    r1_reporte = c.cargar("b9.jsonl", _target("99.00", 10), en=T0)
    (r1,) = c.reevaluaciones(r1_reporte)
    assert r1.id_evaluacion_anterior == anterior.id
    assert (r1.resultado, r1.canal_elegido) == (Resultado.NIVEL_ASIGNADO, Canal.AMAZON)
    assert (t._canal(r1, Canal.AMAZON).nivel, r1.nivel_aviso) == (
        Nivel.RECOMENDABLE,
        Nivel.MUY_RECOMENDABLE,
    )
    assert _abiertas(c, T0) == [r1.id]
    c.ids = ids_por_carga[2]
    r2_reporte = c.cargar("b9b.jsonl", _ficha_b9_b_antes_de_t0(), en=T0)
    (r2,) = c.reevaluaciones(r2_reporte)
    return anterior, r1, r2


@pytest.mark.parametrize(
    "ids",
    [
        pytest.param(lambda: [t.Ids(0x7271_0000), t.Ids(0x7272_0000), t.Ids(0x7273_0000)],
                     id="crecientes"),
        pytest.param(lambda: [t.Ids(0x7273_0000), IdsDecrecientes(0x7272_0000),
                              IdsDecrecientes(0x7271_0000)], id="decrecientes"),
        pytest.param(lambda: [uuid4, uuid4, uuid4], id="uuid4"),
    ],
)  # fmt: skip
def test_dec_291_2_cadena_de_reevaluaciones_al_mismo_instante(ids):
    """Cadena al mismo instante T0: B1 → R1 (B9, Recomendable en Amazon, aviso Muy
    recomendable) → R2 (B9 b). R2 cita a R1 (la abierta de TAB-12, no B1), pierde el nivel
    con aviso ("ya no recomendado") y no queda ninguna oportunidad abierta."""
    for _ in range(10 if ids().count(uuid4) else 1):
        c = t.Carga()
        anterior, r1, r2 = _cadena_al_mismo_instante(c, ids())
        assert r2.id_evaluacion_anterior == r1.id
        assert r2.evaluado_en == r1.evaluado_en == anterior.evaluado_en == T0
        assert r2.resultado is Resultado.SIN_NIVEL
        assert r2.ya_no_recomendado is True
        assert _abiertas(c, T0) == []


def test_dec_291_2_a_un_instante_anterior_a_la_reevaluacion_sigue_la_anterior():
    """Lectura (2), "a un instante": B1 a T0 y B9 (b) a T1. A un instante entre T0 y T1 la
    reevaluación aún no existe, así que B1 cuenta (no la oculta una reevaluación posterior);
    a T1 no queda nada abierto."""
    c = t.Carga()
    anterior, _ = t._abrir_b1(c)
    reporte = c.cargar("b9b.jsonl", t._ficha_b9_b(), en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.evaluado_en == T1
    assert _abiertas(c, T0 + dt.timedelta(minutes=1)) == [anterior.id]
    assert _abiertas(c, T1 - dt.timedelta(microseconds=1)) == [anterior.id]
    assert _abiertas(c, T1) == []


# =========================================================================================
# DEC-291 (3): las pendientes de DEC-284 disparan su reevaluación
# =========================================================================================


def _historial_b28_a():
    """B28 (a): el "Dado" de B1 sin la ficha de Amazon (el producto no está en Amazon): el
    precio habitual $119 sale de las observaciones de Walmart (mediana de 109, 110, 112, 114,
    124, 124, 124 y 124 = $119; el $109 de hace 20 días, que en B1 es del botón de compra,
    aquí es de Walmart); hoy Walmart $124 (hace 8 h)."""
    sin_fichas = [r for r in t._historial_b1() if "amazonListing" not in r]
    return [t._segunda("109.00", t._en(-20)), *sin_fichas]


def _afirmar_b28_a(registro) -> None:
    """REQ B28 (a): Amazon cerrado (``SIN PRECIO DE VENTA EN AMAZON``); mercado hoy $124; real
    75.6%; compra $31.25; local $94.86, neto $54.11 (173.2%), castigo $9.49, ajustado $44.62
    (142.8%), 2 unidades, Muy recomendable, total $89.24 → Muy recomendable, venta local."""
    assert registro.referencias.precio_mercado_hoy == D("124")
    assert t._pct(registro.descuento_real) == "75.6 %"
    assert registro.costo_compra == D("31.25")
    amazon, local = t._canal(registro, Canal.AMAZON), t._canal(registro, Canal.LOCAL)
    assert amazon.estado is EstadoCanal.CERRADO
    assert amazon.margen_neto is None
    assert (local.precio_venta, local.margen_neto) == (D("94.86"), D("54.11"))
    assert t._pct(local.margen_neto_pct) == "173.2 %"
    assert (local.castigo, local.margen_ajustado) == (D("9.49"), D("44.62"))
    assert t._pct(local.margen_ajustado_pct) == "142.8 %"
    assert (local.unidades, local.nivel, local.ganancia_total) == (
        2,
        Nivel.MUY_RECOMENDABLE,
        D("89.24"),
    )
    assert (registro.resultado, registro.canal_elegido) == (Resultado.NIVEL_ASIGNADO, Canal.LOCAL)
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE


@pytest.mark.scenario("B28 (a)")
def test_dec_291_3_pendiente_que_baja_el_mercado_reevalua_b28_y_es_ya_no_recomendado(
    monkeypatch,
):
    """B28 (a) abierta (Muy recomendable, venta local). Target a $60 (hace 1 h) entra en una
    carga cuya evaluación falla (DEC-284): queda sin evaluación y no dispara nada. La carga
    siguiente la evalúa y, por DEC-291 (3), dispara la reevaluación de B28: mercado hoy $60;
    local 60 × 85% × 90% = $45.90; neto 45.90 − 31.25 − 9.50 = $5.15; sin mínimo de 60 días →
    castigo 10% × 45.90 = $4.59; ajustado $0.56 < $10 → sin nivel; Amazon sigue cerrado; sin
    ``MARGEN NEGATIVO`` → ``SIN_NIVEL`` y "ya no recomendado" (tenía Muy recomendable)."""
    c = t.Carga()
    oferta = t._oferta_b1()
    reporte = c.cargar("b28a.jsonl", *_historial_b28_a(), oferta, en=T0)
    anterior = c.evaluacion_de(reporte, oferta)
    _afirmar_b28_a(anterior)
    target = _target("60.00", 1)
    _cargar_con_falla(c, monkeypatch, "target.jsonl", target, en=T_FALLA)
    assert _reevaluaciones_de(c.repo, anterior.id) == []
    assert _abiertas(c, T_FALLA) == [anterior.id]

    reporte = c.cargar("b28a.jsonl", *_historial_b28_a(), oferta, en=T1)

    assert (reporte.cargados, reporte.evaluaciones) == (0, ())
    registros = [c.repo.leer_evaluacion(i) for i in reporte.reevaluaciones]
    assert registros[0].id_observacion_oferta == c.id_obs(target)  # primero la pendiente
    assert registros[0].id_evaluacion_anterior is None
    (nueva,) = [r for r in registros if r.id_evaluacion_anterior is not None]
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.id_observacion_oferta == anterior.id_observacion_oferta
    assert ReferenciaPrecio.PRECIO_MERCADO_HOY in nueva.referencias_cambiadas
    assert nueva.referencias.precio_mercado_hoy == D("60")
    assert t._pct(nueva.descuento_real) == "75.6 %"
    local = t._canal(nueva, Canal.LOCAL)
    assert (local.precio_venta, local.margen_neto) == (D("45.90"), D("5.15"))
    assert (local.castigo, local.margen_ajustado) == (D("4.59"), D("0.56"))
    assert local.nivel is None
    assert t._canal(nueva, Canal.AMAZON).estado is EstadoCanal.CERRADO
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert _de_la_publicacion(c, T1, anterior.id_publicacion) == []
    assert t.recalcular(c.repo, nueva.id).coincide is True


@pytest.mark.scenario("B9 (base)")
def test_dec_291_3_control_pendiente_target_a_99_reevalua_b1_sin_ya_no_recomendado(monkeypatch):
    """Control: B1 abierta; Target a $99 (hace 10 h) queda pendiente (DEC-284) y la carga
    siguiente la evalúa y reevalúa B1 con el resultado de B9: Amazon Recomendable ($134.19),
    local $75.74, neto $34.99 (112.0%), Muy recomendable ($69.98); el aviso sigue en Muy
    recomendable → no es "ya no recomendado" y la reevaluación queda abierta."""
    c = t.Carga()
    anterior, _ = t._abrir_b1(c)
    _cargar_con_falla(c, monkeypatch, "b9.jsonl", _target("99.00", 10), en=T_FALLA)

    reporte = _recargar_b1(c, T1)

    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.referencias_cambiadas == (ReferenciaPrecio.PRECIO_MERCADO_HOY,)
    amazon, local = t._canal(nueva, Canal.AMAZON), t._canal(nueva, Canal.LOCAL)
    assert (amazon.nivel, amazon.ganancia_total) == (Nivel.RECOMENDABLE, D("134.19"))
    assert (local.precio_venta, local.margen_neto) == (D("75.74"), D("34.99"))
    assert t._pct(local.margen_neto_pct) == "112.0 %"
    assert (local.nivel, local.ganancia_total) == (Nivel.MUY_RECOMENDABLE, D("69.98"))
    assert (nueva.resultado, nueva.canal_elegido) == (Resultado.NIVEL_ASIGNADO, Canal.AMAZON)
    assert nueva.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert nueva.ya_no_recomendado is False
    assert _de_la_publicacion(c, T1, anterior.id_publicacion) == [nueva.id]


def test_dec_291_3_pendiente_sin_referencia_cambiada_no_reevalua(monkeypatch):
    """Una pendiente que no cambia ninguna referencia (Walmart otra vez a $124, hace 7 h: el
    mercado hoy sigue en $119 y el habitual no cuenta el día evaluado) se evalúa, pero no
    reevalúa B1."""
    c = t.Carga()
    anterior, _ = t._abrir_b1(c)
    _cargar_con_falla(c, monkeypatch, "w.jsonl", t._segunda("124.00", t._en(horas=7)), en=T_FALLA)

    reporte = _recargar_b1(c, T1)

    (evaluada,) = [c.repo.leer_evaluacion(i) for i in reporte.reevaluaciones]
    assert evaluada.id_evaluacion_anterior is None
    assert _reevaluaciones_de(c.repo, anterior.id) == []
    assert _abiertas(c, T1) == [anterior.id]


@pytest.mark.scenario("B9 (b)")
def test_dec_291_3_pendiente_y_ficha_nueva_en_la_misma_carga(monkeypatch):
    """Target a $99 queda pendiente; la carga siguiente trae la ficha de B9 (b). Al instante
    de esa carga la ficha ya está guardada, así que la pendiente no cambia el mercado hoy
    ($60 con y sin Target) y no reevalúa; la ficha sí: una sola reevaluación de B1, con las
    tres referencias de B9 (b), ``SIN_NIVEL`` y "ya no recomendado"; nada queda abierto."""
    c = t.Carga()
    anterior, _ = t._abrir_b1(c)
    _cargar_con_falla(c, monkeypatch, "b9.jsonl", _target("99.00", 10), en=T_FALLA)

    reporte = c.cargar("b9b.jsonl", t._ficha_b9_b(), en=T1)

    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.id_evaluacion_anterior == anterior.id
    assert set(nueva.referencias_cambiadas) == {
        ReferenciaPrecio.PRECIO_MERCADO_HOY,
        ReferenciaPrecio.MINIMO_60_DIAS_AMAZON,
        ReferenciaPrecio.PRECIO_VENTA_AMAZON,
    }
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert _abiertas(c, T1) == []


# =========================================================================================
# Migración 0005: la reversión deja el texto de 0001
# =========================================================================================


def _modulo(nombre: str):
    (ruta,) = (RAIZ / "migrations" / "versions").glob(f"{nombre}.py")
    spec = importlib.util.spec_from_file_location(f"_t27_tester_{nombre}", ruta)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_0005_revierte_al_texto_literal_de_0001_y_0003():
    """La copia de la reversión de ``0005`` es, letra por letra, la vista de ``0001`` y de
    ``0003`` (texto de ``main`` copiado aquí, no importado); ``0005`` sube al texto vigente
    de ``tablas`` y ese texto ya no es el de 0001."""
    m0001 = _modulo("0001_esquema")
    m0003 = _modulo("0003_registro_de_rechazo")
    m0005 = _modulo("0005_tab12_por_observacion")
    assert m0001.SQL_OPEN_OPPORTUNITY == _TAB12_0001
    assert m0003.SQL_OPEN_OPPORTUNITY == _TAB12_0001
    assert m0005.SQL_OPEN_OPPORTUNITY_ANTERIOR == _TAB12_0001
    assert tablas.SQL_OPEN_OPPORTUNITY_0001 == _TAB12_0001
    assert m0005.SQL_OPEN_OPPORTUNITY == tablas.SQL_OPEN_OPPORTUNITY != _TAB12_0001


# =========================================================================================
# Integración (PostgreSQL): el repositorio y la vista dan lo mismo que la memoria
# =========================================================================================


def _motor(repo) -> object:
    return repo._motor  # noqa: SLF001 - lectura de prueba


@pytest.mark.integracion
def test_dec_291_1_vieja_por_dec_284_contra_postgres(repo_postgres, monkeypatch):  # noqa: F811
    """Contra PostgreSQL: el mismo caso que en memoria; el repositorio a un instante y la
    vista ``open_opportunity`` dan B1."""
    memoria = t.Carga()
    anterior_m, _ = _caso_vieja_por_dec_284(memoria, monkeypatch)
    c = t.Carga(repo=repo_postgres)
    anterior, _ = _caso_vieja_por_dec_284(c, monkeypatch)
    assert _abiertas(c, T1) == [anterior.id] == _abiertas(memoria, T1)
    assert _abiertas(c, T0) == [anterior.id]
    assert _vista(_motor(repo_postgres)) == {anterior.id}
    assert anterior.id == anterior_m.id  # ids deterministas: mismo resultado en las dos


@pytest.mark.integracion
def test_dec_291_2_cadena_al_mismo_instante_con_ids_decrecientes_contra_postgres(
    repo_postgres,  # noqa: F811
):
    """Contra PostgreSQL: la cadena B1 → R1 → R2 al mismo instante, con el id de cada
    reevaluación menor que el de su anterior; R2 cita a R1 y nada queda abierto ni en el
    repositorio ni en la vista (y, a mitad de la cadena, la vista mostraba R1)."""
    c = t.Carga(repo=repo_postgres)
    ids = [t.Ids(0x7273_0000), IdsDecrecientes(0x7272_0000), IdsDecrecientes(0x7271_0000)]
    anterior, r1, r2 = _cadena_al_mismo_instante(c, ids)
    assert r1.id < anterior.id and r2.id < r1.id
    assert r2.id_evaluacion_anterior == r1.id
    assert r2.ya_no_recomendado is True
    assert _abiertas(c, T0) == []
    assert _vista(_motor(repo_postgres)) == set()


@pytest.mark.integracion
@pytest.mark.scenario("B28 (a)")
def test_dec_291_3_pendiente_reevalua_b28_contra_postgres(repo_postgres, monkeypatch):  # noqa: F811
    """Contra PostgreSQL: la pendiente Target a $60 reevalúa B28 (a) → ``SIN_NIVEL``, "ya no
    recomendado", ajustado local $0.56; la vista ya no muestra la publicación de B28."""
    c = t.Carga(repo=repo_postgres)
    oferta = t._oferta_b1()
    reporte = c.cargar("b28a.jsonl", *_historial_b28_a(), oferta, en=T0)
    anterior = c.evaluacion_de(reporte, oferta)
    _afirmar_b28_a(anterior)
    _cargar_con_falla(c, monkeypatch, "target.jsonl", _target("60.00", 1), en=T_FALLA)
    reporte = c.cargar("b28a.jsonl", *_historial_b28_a(), oferta, en=T1)
    (nueva,) = c.reevaluaciones(reporte)
    assert nueva.id_evaluacion_anterior == anterior.id
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert t._canal(nueva, Canal.LOCAL).margen_ajustado == D("0.56")
    assert _de_la_publicacion(c, T1, anterior.id_publicacion) == []
    vista = _vista(_motor(repo_postgres))
    assert anterior.id not in vista and nueva.id not in vista


@pytest.mark.integracion
def test_0005_baja_y_la_vista_vuelve_a_la_definicion_de_antes(repo_postgres):  # noqa: F811
    """Contra PostgreSQL: la definición de la vista (``pg_get_viewdef``) en ``0004`` es la
    misma después de subir a ``0005`` y bajar a ``0004``; en ``0005`` es otra."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    motor_db = _motor(repo_postgres)

    def alembic(accion, destino):
        with motor_db.begin() as conexion:
            config = Config(str(RAIZ / "alembic.ini"))
            config.attributes["connection"] = conexion
            accion(config, destino)

    def definicion(vista: str = "open_opportunity") -> str:
        with motor_db.connect() as conexion:
            consulta = text("SELECT pg_get_viewdef(CAST(:v AS regclass))")
            return conexion.execute(consulta, {"v": vista}).scalar_one()

    en_0005 = definicion()
    alembic(command.downgrade, "0004_price_usd_sin_escala")
    en_0004 = definicion()
    alembic(command.upgrade, "0005_tab12_por_observacion")
    assert definicion() == en_0005 != en_0004
    alembic(command.downgrade, "0004_price_usd_sin_escala")
    assert definicion() == en_0004
    assert "price_observation" not in en_0004 and "previous_evaluation_id" in en_0005
    # La de 0004 es exactamente la del texto de 0001 (copia literal de esta prueba).
    with motor_db.begin() as conexion:
        conexion.execute(text(f"CREATE VIEW t27_tester_ref AS {_TAB12_0001}"))
    try:
        assert definicion("t27_tester_ref") == en_0004
    finally:
        with motor_db.begin() as conexion:
            conexion.execute(text("DROP VIEW t27_tester_ref"))
    alembic(command.upgrade, "head")
