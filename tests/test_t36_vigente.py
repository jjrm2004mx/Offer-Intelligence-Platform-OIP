"""Pruebas de T36: la evaluación vigente a un instante, en un solo lugar (CMP-25; DEC-291;
``req-2026-0001-c-tablero``, design.md §4 y §5).

``consulta_vigentes`` (SQLAlchemy) y ``vigentes_en_memoria`` (Python) dan los mismos ids con
las reglas de DEC-291: sin las evaluaciones que ya tienen una reevaluación hasta el instante;
la de la oferta observada más reciente (sin oferta, al final), después ``evaluated_at`` y
después ``id``; solo ``evaluated_at`` ≤ el instante; el filtro de resultado y el de producto
**después** de elegir la vigente. Las pruebas de T27 (``test_t27_*``) no cambian.

Datos sintéticos de ``test_t06_tester`` (tienda-prueba, example.com); ninguna prueba abre una
URL. Instante explícito, sin reloj. Las pruebas con ``integracion`` corren contra PostgreSQL +
TimescaleDB y se saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233); allí, además, los ids de
``consulta_vigentes`` se comparan con los de ``vigentes_en_memoria`` sobre las mismas filas.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from uuid import UUID

import pytest
from sqlalchemy import Select, text

import test_t06_tester as t06
from oip.catalogos import Motivo, Resultado
from oip.evaluacion.contexto import ObservacionRegistrada
from oip.persistencia import tablas
from oip.persistencia.repositorios import (
    IdentificadorProducto,
    ObservacionNueva,
    Producto,
    Publicacion,
    RepositorioMemoria,
)
from oip.persistencia.vigente import consulta_vigentes, vigentes_en_memoria

T0 = t06.T0
HORA = dt.timedelta(hours=1)
DIA = dt.timedelta(days=1)
MICRO = dt.timedelta(microseconds=1)
AHORA = T0 + 30 * DIA
A, B = UUID(int=0x3601), UUID(int=0x3602)  # dos productos
MOTIVO_DE = {
    Resultado.DESCARTADA: Motivo.MARGEN_NEGATIVO,
    Resultado.SOLO_REFERENCIA: Motivo.SOLO_REFERENCIA,
    Resultado.REVISION_MANUAL: Motivo.SIN_HISTORIAL_SUFICIENTE,
}
N, R, S = Resultado.NIVEL_ASIGNADO, Resultado.REVISION_MANUAL, Resultado.SIN_NIVEL


# --- El repositorio y sus datos ---------------------------------------------------------------


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def mundo(request):
    for repo in t06._repo_de(request.param):
        yield Mundo(repo)


class Mundo:
    """Productos, publicaciones, observaciones y evaluaciones sintéticas en un repositorio."""

    def __init__(self, repo) -> None:
        self.repo = repo
        self.config = t06._config(repo)
        self._observaciones = 0x36000
        self._evaluaciones = 0
        self._productos: set[UUID] = set()
        self._publicaciones: set[UUID] = set()

    def observar(self, producto: UUID, publicacion: UUID, momento: dt.datetime) -> UUID:
        """Guarda una observación de ``publicacion`` extraída en ``momento`` (crea el producto
        y la publicación la primera vez) y devuelve su id."""
        self._observaciones += 1
        id_ = UUID(int=self._observaciones)
        url = f"https://tienda.example.com/p/t36-{publicacion.int:x}"
        modelo = f"T-{producto.int:x}"
        crear_producto = producto not in self._productos
        crear_publicacion = publicacion not in self._publicaciones
        observacion = t06._obs(momento.isoformat(), productUrl=url, model=modelo)
        self.repo.guardar_observacion(
            ObservacionNueva(
                registrada=ObservacionRegistrada(observacion, id_, publicacion, producto),
                identificacion=t06.Identificacion.CONFIRMED,
                clave_idempotencia=f"t36|{id_.int}",
                origen="worker",
                recibida_en=T0,
                producto=Producto(producto, T0, "MarcaT", modelo) if crear_producto else None,
                identificadores=(
                    (IdentificadorProducto("brand_model", f"marcat|{modelo.lower()}"),)
                    if crear_producto
                    else ()
                ),
                publicacion=(
                    Publicacion(publicacion, producto, t06.TIENDA_PRUEBA, url, T0, "tp-02")
                    if crear_publicacion
                    else None
                ),
            )
        )
        self._productos.add(producto)
        self._publicaciones.add(publicacion)
        return id_

    def evaluar(
        self,
        publicacion: UUID,
        producto: UUID,
        momento: dt.datetime,
        resultado: Resultado = N,
        *,
        oferta: UUID | None = None,
        anterior: UUID | None = None,
        n: int | None = None,
    ) -> UUID:
        """Guarda una evaluación; ``n`` fija el id (``UUID(int=0x5000 + n)``), por omisión el
        siguiente. Devuelve el id."""
        self._evaluaciones = n if n is not None else self._evaluaciones + 1
        cambios: dict = {
            "id_publicacion": publicacion,
            "id_producto": producto,
            "id_observacion_oferta": oferta,
            "id_evaluacion_anterior": anterior,
            "resultado": resultado,
        }
        if resultado is not N:
            cambios.update(nivel_aviso=None, canal_aviso=None, canal_elegido=None)
        if resultado in MOTIVO_DE:
            cambios.update(motivos=(MOTIVO_DE[resultado],), motivo_principal=MOTIVO_DE[resultado])
        id_ = UUID(int=0x5000 + self._evaluaciones)
        cambios["entrada"] = dataclasses.replace(
            t06._contexto(id_, momento, self.config), id_evaluacion_anterior=anterior
        )
        registro = t06._registro(self._evaluaciones, momento, self.config, **cambios)
        self.repo.guardar_evaluacion(registro)
        return registro.id

    def ids(self, instante: dt.datetime, **filtros) -> list[UUID]:
        """Lo que dice ``consulta_vigentes`` en PostgreSQL y ``vigentes_en_memoria`` en memoria.
        En PostgreSQL comprueba, además, que la función de memoria da lo mismo con las filas
        leídas de la base."""
        evaluaciones = t06._filas_de(self.repo, tablas.evaluation)
        observaciones = t06._filas_de(self.repo, tablas.price_observation)
        en_memoria = list(vigentes_en_memoria(evaluaciones, observaciones, instante, **filtros))
        if isinstance(self.repo, RepositorioMemoria):
            return en_memoria
        with self.repo._motor_tester.connect() as c:
            en_sql = list(c.execute(consulta_vigentes(instante, **filtros)).scalars())
        assert en_sql == en_memoria
        return en_sql


def _id(n: int) -> UUID:
    """El id de la evaluación guardada con ``n=n``."""
    return UUID(int=0x5000 + n)


def _publicaciones(*numeros: int) -> list[UUID]:
    return [UUID(int=0x3610 + n) for n in numeros]


# --- Un resultado vigente por cada publicación ------------------------------------------------


def _un_resultado_de_cada_uno(m: Mundo) -> dict[Resultado, UUID]:
    """Una publicación por resultado, con su vigente de ese resultado. La de
    ``REVISION_MANUAL`` tuvo antes una ``NIVEL_ASIGNADO`` (de una oferta más vieja)."""
    vigentes: dict[Resultado, UUID] = {}
    publicaciones = _publicaciones(1, 2, 3, 4, 5)
    resultados = (N, Resultado.DESCARTADA, Resultado.SOLO_REFERENCIA, R, S)
    for k, (publicacion, resultado) in enumerate(zip(publicaciones, resultados, strict=True)):
        producto = A if k % 2 == 0 else B
        antes = m.observar(producto, publicacion, T0 + k * MICRO)
        if resultado is R:
            m.evaluar(publicacion, producto, T0 + HORA, N, oferta=antes, n=50 + k)
        oferta = m.observar(producto, publicacion, T0 + HORA + k * MICRO)
        vigentes[resultado] = m.evaluar(
            publicacion, producto, T0 + 2 * HORA, resultado, oferta=oferta, n=k + 1
        )
    return vigentes


def test_la_vigente_de_cada_publicacion_con_su_resultado(mundo):
    vigentes = _un_resultado_de_cada_uno(mundo)
    assert mundo.ids(AHORA) == [
        vigentes[r] for r in (N, Resultado.DESCARTADA, Resultado.SOLO_REFERENCIA, R, S)
    ]


@pytest.mark.parametrize("resultado", list(Resultado))
def test_el_filtro_de_resultado_se_aplica_despues_de_elegir_la_vigente(mundo, resultado):
    """La publicación cuya vigente es ``REVISION_MANUAL`` no aparece con ``{NIVEL_ASIGNADO}``,
    aunque una evaluación anterior suya lo fuera; ``RECHAZADA_VALIDACION`` nunca es vigente."""
    vigentes = _un_resultado_de_cada_uno(mundo)
    esperado = [vigentes[resultado]] if resultado in vigentes else []
    assert mundo.ids(AHORA, resultados={resultado}) == esperado


def test_un_conjunto_de_resultados_y_el_conjunto_vacio(mundo):
    vigentes = _un_resultado_de_cada_uno(mundo)
    assert mundo.ids(AHORA, resultados={N, R}) == [vigentes[N], vigentes[R]]
    assert mundo.ids(AHORA, resultados=frozenset()) == []
    assert mundo.ids(AHORA, resultados=None) == mundo.ids(AHORA, resultados=set(Resultado))


def test_el_rechazo_sin_publicacion_no_es_vigente(mundo):
    _un_resultado_de_cada_uno(mundo)
    mundo.repo.guardar_registro_rechazo(t06._rechazo(id_carga=None, renglon=None, n=0x3699))
    assert UUID(int=0x3699) not in mundo.ids(AHORA)


def test_el_filtro_por_producto(mundo):
    vigentes = _un_resultado_de_cada_uno(mundo)
    # Productos: A con la 1, 3 y 5 (NIVEL_ASIGNADO, SOLO_REFERENCIA, SIN_NIVEL); B con 2 y 4.
    assert mundo.ids(AHORA, id_producto=A) == [
        vigentes[N],
        vigentes[Resultado.SOLO_REFERENCIA],
        vigentes[S],
    ]
    assert mundo.ids(AHORA, id_producto=B) == [vigentes[Resultado.DESCARTADA], vigentes[R]]
    assert mundo.ids(AHORA, id_producto=A, resultados={N}) == [vigentes[N]]
    assert mundo.ids(AHORA, id_producto=B, resultados={N}) == []
    assert mundo.ids(AHORA, id_producto=UUID(int=0xDEAD)) == []


# --- El instante ------------------------------------------------------------------------------


def test_una_reevaluacion_posterior_al_instante_no_oculta_la_vigente(mundo):
    (pub,) = _publicaciones(1)
    oferta = mundo.observar(A, pub, T0)
    primera = mundo.evaluar(pub, A, T0, N, oferta=oferta, n=1)
    segunda = mundo.evaluar(pub, A, T0 + DIA, S, oferta=oferta, anterior=primera, n=2)
    assert mundo.ids(T0 - MICRO) == []
    assert mundo.ids(T0) == [primera]
    assert mundo.ids(T0 + DIA - MICRO) == [primera]
    assert mundo.ids(T0 + DIA - MICRO, resultados={N}) == [primera]
    assert mundo.ids(T0 + DIA) == [segunda]
    assert mundo.ids(T0 + DIA, resultados={N}) == []
    assert mundo.ids(AHORA, resultados={S}) == [segunda]


def test_la_reevaluacion_gana_a_su_anterior_aunque_tengan_el_mismo_instante_y_id_menor(mundo):
    (pub,) = _publicaciones(1)
    oferta = mundo.observar(A, pub, T0)
    anterior = mundo.evaluar(pub, A, T0, N, oferta=oferta, n=9)
    nueva = mundo.evaluar(pub, A, T0, S, oferta=oferta, anterior=anterior, n=1)
    assert nueva.int < anterior.int
    assert mundo.ids(T0) == [nueva]
    assert mundo.ids(T0, resultados={N}) == []


def test_una_cadena_de_dos_reevaluaciones_deja_solo_la_ultima(mundo):
    (pub,) = _publicaciones(1)
    oferta = mundo.observar(A, pub, T0)
    uno = mundo.evaluar(pub, A, T0, N, oferta=oferta, n=1)
    dos = mundo.evaluar(pub, A, T0 + HORA, S, oferta=oferta, anterior=uno, n=2)
    tres = mundo.evaluar(pub, A, T0 + 2 * HORA, N, oferta=oferta, anterior=dos, n=3)
    assert [mundo.ids(T0 + k * HORA) for k in range(3)] == [[uno], [dos], [tres]]


def test_las_evaluaciones_del_instante_exacto_cuentan(mundo):
    (pub,) = _publicaciones(1)
    oferta = mundo.observar(A, pub, T0)
    id_ = mundo.evaluar(pub, A, T0 + HORA, N, oferta=oferta)
    assert mundo.ids(T0 + HORA - MICRO) == []
    assert mundo.ids(T0 + HORA) == [id_]
    assert mundo.ids((T0 + HORA).astimezone(t06.TIJUANA)) == [id_]


# --- DEC-291 (1): la oferta observada más reciente --------------------------------------------


def test_una_observacion_vieja_evaluada_tarde_no_cierra_la_oportunidad(mundo):
    (pub,) = _publicaciones(1)
    reciente = mundo.observar(A, pub, T0)
    vieja = mundo.observar(A, pub, T0 - DIA)
    abierta = mundo.evaluar(pub, A, T0, N, oferta=reciente, n=1)
    mundo.evaluar(pub, A, T0 + 5 * DIA, S, oferta=vieja, n=2)  # evaluada tarde, oferta vieja
    assert mundo.ids(AHORA) == [abierta]
    assert mundo.ids(AHORA, resultados={N}) == [abierta]


def test_una_oferta_mas_reciente_gana_aunque_se_evalue_antes(mundo):
    (pub,) = _publicaciones(1)
    vieja = mundo.observar(A, pub, T0 - DIA)
    reciente = mundo.observar(A, pub, T0)
    mundo.evaluar(pub, A, T0 + 5 * DIA, N, oferta=vieja, n=1)
    ganadora = mundo.evaluar(pub, A, T0 + HORA, S, oferta=reciente, n=2)
    assert mundo.ids(AHORA) == [ganadora]


def test_sin_oferta_pierde_ante_cualquier_oferta(mundo):
    (pub,) = _publicaciones(1)
    oferta = mundo.observar(A, pub, T0 - 10 * DIA)
    con_oferta = mundo.evaluar(pub, A, T0, N, oferta=oferta, n=1)
    mundo.evaluar(pub, A, T0 + DIA, S, oferta=None, n=2)
    assert mundo.ids(AHORA) == [con_oferta]


def test_con_la_misma_oferta_gana_el_evaluated_at_y_despues_el_id(mundo):
    uno, dos = _publicaciones(1, 2)
    for pub, tarde in ((uno, True), (dos, False)):
        oferta = mundo.observar(A, pub, T0)
        mayor = 8 if pub == uno else 18
        menor = mayor - 4
        # Otra evaluación de la misma oferta: la más tardía gana; con el mismo instante, el
        # id mayor.
        mundo.evaluar(pub, A, T0 + HORA, N, oferta=oferta, n=mayor)
        mundo.evaluar(pub, A, T0 + (2 * HORA if tarde else HORA), S, oferta=oferta, n=menor)
    assert mundo.ids(AHORA) == [_id(4), _id(18)]


# --- La definición, sin base ------------------------------------------------------------------


def test_consulta_vigentes_es_un_select_de_los_ids():
    consulta = consulta_vigentes(AHORA, resultados={N}, id_producto=A)
    assert isinstance(consulta, Select)
    assert list(consulta.selected_columns.keys()) == ["id"]


def test_los_instantes_y_los_resultados_se_validan():
    with pytest.raises(TypeError):
        consulta_vigentes(dt.datetime(2026, 11, 16, 18, 0))  # noqa: DTZ001
    with pytest.raises(TypeError):
        vigentes_en_memoria([], [], "2026-11-16T18:00Z")  # type: ignore[arg-type]
    for malos in ("NIVEL_ASIGNADO", {"NIVEL_ASIGNADO"}):
        with pytest.raises(TypeError):
            consulta_vigentes(AHORA, resultados=malos)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            vigentes_en_memoria([], [], AHORA, resultados=malos)  # type: ignore[arg-type]


# --- Las oportunidades abiertas de la parte B -------------------------------------------------


def test_oportunidades_abiertas_es_la_vigente_con_nivel_asignado(mundo):
    vigentes = _un_resultado_de_cada_uno(mundo)
    abiertas = mundo.repo.oportunidades_abiertas(instante=AHORA)
    assert [a.id for a in abiertas] == [vigentes[N]] == mundo.ids(AHORA, resultados={N})
    for id_producto in (A, B, UUID(int=0xDEAD)):
        assert [
            a.id for a in mundo.repo.oportunidades_abiertas(instante=AHORA, id_producto=id_producto)
        ] == mundo.ids(AHORA, resultados={N}, id_producto=id_producto)


@pytest.mark.integracion
def test_consulta_vigentes_con_nivel_asignado_es_la_vista_tab_12():
    for repo in t06._repo_de("postgres"):
        m = Mundo(repo)
        _un_resultado_de_cada_uno(m)
        # Y una publicación con reevaluación y una con una observación vieja evaluada tarde.
        reevaluada, vieja = _publicaciones(6, 7)
        oferta = m.observar(A, reevaluada, T0)
        primera = m.evaluar(reevaluada, A, T0, N, oferta=oferta, n=20)
        m.evaluar(reevaluada, A, T0 + HORA, S, oferta=oferta, anterior=primera, n=21)
        reciente = m.observar(B, vieja, T0)
        antigua = m.observar(B, vieja, T0 - DIA)
        m.evaluar(vieja, B, T0, N, oferta=reciente, n=22)
        m.evaluar(vieja, B, T0 + DIA, S, oferta=antigua, n=23)
        with repo._motor_tester.connect() as c:
            vista = set(c.execute(text("SELECT id FROM open_opportunity")).scalars())
        assert vista == set(m.ids(AHORA, resultados={N}))
        assert vista == {_id(1), _id(22)}
