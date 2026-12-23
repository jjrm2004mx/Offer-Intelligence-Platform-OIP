"""T79: ``RepositorioCambios`` en memoria y en PostgreSQL (CMP-93; CTR-36; TAB-32).

La misma batería corre sobre los dos. En PostgreSQL entra como en Rocky: ``oip-web`` lee como
``oip_lector`` y guarda como ``oip_config``; ``oip-ingesta`` anota el avance con su rol.
"""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

import test_t06_tester as t06
from config_v4 import configuracion_v4
from configurable_datos import AL, CARGADA, NIVELES, Tablero, con_rol
from configuracion_guardada import como_ese_dia, esquema
from oip.catalogos import Nivel, Resultado
from oip.persistencia.configurable import (
    MAX_NOTA,
    ORIGEN_TABLERO,
    Avance,
    BaseCambiada,
    CambioNuevo,
    NoSePuedeGuardar,
    RepositorioCambios,
    RepositorioCambiosMemoria,
    RepositorioCambiosPostgres,
    TipoCambio,
    nombre_de_version,
)
from oip.persistencia.repositorios import ErrorRepositorio, RepositorioPostgres, crear_motor

MIN = dt.timedelta(minutes=1)
DESCUENTO = "levels__thresholds__COMPRAR_YA__min_real_discount_pct"


@pytest.fixture
def pg():
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        yield motor
    finally:
        t06._limpiar(motor)
        motor.dispose()


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def t(request):
    """El ``Tablero`` de ``configurable_datos``; ``avance`` es el repositorio de oip-ingesta."""
    if request.param == "memoria":
        tablero = Tablero()
        tablero.avance = tablero.cambios
        yield tablero
        return
    pg = request.getfixturevalue("pg")
    lector, config, ingesta = (
        con_rol(pg, rol) for rol in ("oip_lector", "oip_config", "oip_ingesta")
    )
    try:
        tablero = Tablero(
            repo=RepositorioPostgres(pg), cambios=RepositorioCambiosPostgres(lector, config)
        )
        tablero.avance = RepositorioCambiosPostgres(ingesta, ingesta)
        yield tablero
    finally:
        for motor in (lector, config, ingesta):
            motor.dispose()


def _nueva(base: int, valor: int = 85):
    return configuracion_v4(version=nombre_de_version(AL.date(), base), **{DESCUENTO: valor})


def _cambio(base: int, **datos) -> CambioNuevo:
    return CambioNuevo(base=base, autor="jesus", **datos)


# --- Guardar ---------------------------------------------------------------------------------


def test_guardar_deja_una_version_nueva_con_su_cambio(t):
    assert isinstance(t.cambios, RepositorioCambios) and t.cambios.puede_guardar
    assert t.cambios.activa(AL) == t.version and t.cambios.cambio(t.version.id) is None
    nueva = _nueva(t.version.id)
    guardada = t.cambios.guardar(nueva, _cambio(t.version.id, nota="  Subí Comprar ya "), AL)
    assert guardada.id > t.version.id and guardada.cargada_en == AL
    assert guardada.configuracion.contenido == nueva.contenido
    # Queda activa y es la misma si se vuelve a leer.
    assert t.cambios.activa(AL) == guardada == t.cambios.version(guardada.id)
    assert t.cambios.activa(AL - MIN) == t.version
    cambio = t.cambios.cambio(guardada.id)
    assert (cambio.base, cambio.version) == (t.version.id, guardada.id)
    assert (cambio.autor, cambio.nota) == ("jesus", "Subí Comprar ya")
    assert cambio.tipo is TipoCambio.CAMBIO and cambio.restaurada is None
    assert cambio.guardado_en == AL
    assert cambio.recalcula and cambio.recalculando and cambio.avance is None
    # Es la que usan las cargas: la misma regla de TAB-01.
    assert t.repo.version_configuracion_activa(AL).id == guardada.id


def test_si_alguien_guardo_antes_no_se_pisa(t):
    primera = t.cambios.guardar(_nueva(t.version.id), _cambio(t.version.id), AL)
    with pytest.raises(BaseCambiada):
        t.cambios.guardar(_nueva(t.version.id, 90), _cambio(t.version.id), AL + MIN)
    assert t.cambios.activa(AL + MIN) == primera
    assert len(t.cambios.historial(AL + MIN, 10)) == 2


def test_con_el_reloj_atrasado_la_nueva_tambien_queda_despues(t):
    """El reloj del equipo retrocede: la versión guardada sigue siendo la que sigue a su base."""
    primera = t.cambios.guardar(_nueva(t.version.id), _cambio(t.version.id), AL)
    segunda = t.cambios.guardar(_nueva(primera.id, 90), _cambio(primera.id), AL - 60 * MIN)
    assert segunda.cargada_en == AL + dt.timedelta(microseconds=1)
    assert t.cambios.activa(AL + MIN) == segunda
    # Y quien quedó con la primera como activa recibe el aviso, aunque su reloj no vea la nueva.
    with pytest.raises(BaseCambiada):
        t.cambios.guardar(_nueva(primera.id, 95), _cambio(primera.id), AL - 60 * MIN)


def test_volver_a_una_version_anterior_queda_como_regreso(t):
    primera = t.cambios.guardar(_nueva(t.version.id), _cambio(t.version.id), AL)
    vuelta = configuracion_v4(version=nombre_de_version(AL.date(), primera.id))
    segunda = t.cambios.guardar(
        vuelta, _cambio(primera.id, restaurada=t.version.id, recalcula=False), AL + MIN
    )
    cambio = t.cambios.cambio(segunda.id)
    assert cambio.tipo is TipoCambio.REGRESO and cambio.restaurada == t.version.id
    assert not cambio.recalcula and not cambio.recalculando
    # Los mismos valores que la primera versión, con su propio número y su propia huella.
    assert segunda.configuracion.sha256 != t.version.configuracion.sha256


@pytest.mark.parametrize("malo", ["", "   ", "x" * (MAX_NOTA + 1)])
def test_una_nota_vacia_o_muy_larga_no_se_guarda(malo):
    with pytest.raises(ValueError, match="nota"):
        _cambio(1, nota=malo)


def test_un_cambio_siempre_tiene_autor():
    with pytest.raises(ValueError, match="autor"):
        CambioNuevo(base=1, autor="  ")


def test_sin_permiso_de_escribir_se_lee_y_no_se_guarda():
    tablero = Tablero(ofertas=())
    repo = RepositorioCambiosMemoria(tablero.repo, puede_guardar=False)
    assert not repo.puede_guardar and repo.activa(AL) == tablero.version
    with pytest.raises(NoSePuedeGuardar):
        repo.guardar(_nueva(1), _cambio(1), AL)
    assert len(repo.historial(AL, 10)) == 1


# --- Historial -------------------------------------------------------------------------------


def test_el_historial_va_de_la_mas_nueva_a_la_mas_vieja(t):
    base = t.version.id
    ids = [base]
    for i in range(3):
        guardada = t.cambios.guardar(_nueva(base, 81 + i), _cambio(base), AL + i * MIN)
        base = guardada.id
        ids.insert(0, base)
    historial = t.cambios.historial(AL + 10 * MIN, 10)
    assert [v.id for v in historial] == ids
    assert [v.cambio is None for v in historial] == [False, False, False, True]
    assert historial[0].archivo == t.cambios.version(ids[0]).configuracion.origen
    assert historial[-1].cargada_en == CARGADA
    assert historial[0].sha256 == t.cambios.version(ids[0]).configuracion.sha256
    # Con tope y a un instante anterior.
    assert [v.id for v in t.cambios.historial(AL + 10 * MIN, 2)] == ids[:2]
    assert [v.id for v in t.cambios.historial(AL + MIN, 10)] == ids[1:]


def test_un_cambio_de_verdad_dice_que_vino_del_tablero(t):
    guardada = t.guardar("compra", AL, levels__min_per_unit__amount="12")
    (nueva, _) = t.cambios.historial(AL, 10)
    assert nueva.archivo == ORIGEN_TABLERO and nueva.version == guardada.configuracion.version
    assert nueva.version == f"2026-12-18.T{t.version.id + 1}"


# --- Avance ----------------------------------------------------------------------------------


def test_el_avance_del_recalculo(t):
    guardada = t.cambios.guardar(_nueva(t.version.id), _cambio(t.version.id), AL)
    a_medias = Avance(total=5, hechas=2, cambiaron=1)
    t.avance.anotar_avance(guardada.id, a_medias)
    assert t.cambios.cambio(guardada.id).avance == a_medias
    assert t.cambios.cambio(guardada.id).recalculando
    completo = Avance(total=5, hechas=5, cambiaron=2, terminado_en=AL + MIN)
    t.avance.anotar_avance(guardada.id, completo)
    cambio = t.cambios.cambio(guardada.id)
    assert cambio.avance == completo and not cambio.recalculando


def test_no_se_anota_avance_de_un_cambio_que_no_recalcula(t):
    guardada = t.cambios.guardar(_nueva(t.version.id), _cambio(t.version.id, recalcula=False), AL)
    with pytest.raises(ErrorRepositorio):
        t.avance.anotar_avance(guardada.id, Avance(total=1, hechas=0, cambiaron=0))


@pytest.mark.parametrize(
    "datos",
    [
        {"total": 1, "hechas": 2, "cambiaron": 0},
        {"total": 2, "hechas": 1, "cambiaron": 2},
        {"total": 2, "hechas": -1, "cambiaron": -1},
        {"total": 2, "hechas": 1, "cambiaron": 0, "terminado_en": AL},
    ],
)
def test_un_avance_imposible_no_se_construye(datos):
    with pytest.raises(ValueError, match="avance"):
        Avance(**datos)


# --- Ofertas ---------------------------------------------------------------------------------


def test_las_ofertas_vigentes_con_su_nombre_su_nivel_y_su_ganancia(t):
    ofertas = t.cambios.ofertas(AL)
    assert all(o.producto.startswith("MarcaT ") for o in ofertas)
    assert t.niveles() == NIVELES
    # Primero las que tienen nivel y al final las descartadas.
    assert [o.resultado for o in ofertas] == [Resultado.NIVEL_ASIGNADO] * 3 + [
        Resultado.SIN_NIVEL,
        Resultado.DESCARTADA,
    ]
    ganancias = {(o.nivel or o.resultado): o.ganancia for o in ofertas}
    assert str(ganancias[Nivel.MUY_RECOMENDABLE]) == "248.65"
    assert ganancias[Resultado.DESCARTADA] is None
    # Antes de la carga no había nada.
    assert t.cambios.ofertas(AL - dt.timedelta(days=9)) == ()


def test_los_datos_con_que_se_evaluo_cada_una(t):
    ofertas = t.cambios.ofertas(AL)
    ids = [o.id for o in ofertas]
    contextos = t.cambios.contextos(ids)
    assert set(contextos) == set(ids)
    for id_, contexto in contextos.items():
        assert contexto == t.repo.leer_evaluacion(id_).entrada
    assert t.cambios.contextos([]) == {}
    assert t.cambios.contextos([t.ids()]) == {}


@pytest.mark.parametrize("muestra", ["2026-12-04.1", "2026-12-17.1", "2026-12-22.2"])
def test_lo_guardado_con_una_configuracion_de_antes_se_lee(t, muestra):
    """DEC-363: ni la evaluación ni la versión traen los parámetros que se agregaron después."""
    ids = [o.id for o in t.cambios.ofertas(AL)]
    t.reescribir(
        "evaluation",
        "input_snapshot",
        lambda entrada: como_ese_dia(entrada["configuracion"]["contenido"], muestra),
    )
    contextos = t.cambios.contextos(ids)
    assert contextos.keys() == set(ids)
    for id_, contexto in contextos.items():
        assert contexto.configuracion.contenido.schema_version == esquema(muestra)
        assert contexto == t.repo.leer_evaluacion(id_).entrada
    t.reescribir("config_version", "content", lambda contenido: como_ese_dia(contenido, muestra))
    version = t.cambios.version(t.version.id)
    assert version.configuracion.contenido.schema_version == esquema(muestra)


def test_una_evaluacion_ilegible_no_viene_y_no_detiene_a_las_demas(t):
    mala, *otras = [o.id for o in t.cambios.ofertas(AL)]

    def sin_configuracion(entrada):
        if entrada["id_evaluacion"] == str(mala):
            del entrada["configuracion"]

    t.reescribir("evaluation", "input_snapshot", sin_configuracion)
    assert t.cambios.contextos([mala, *otras]).keys() == set(otras)


def test_una_oferta_recalculada_reemplaza_a_la_anterior(t):
    from oip.configurable.recalculo import Recalculador

    t.guardar("compra", AL, levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct="60")
    recalculador = Recalculador(t.repo, t.avance, nuevo_id=t.ids)
    assert not recalculador.tick(AL + MIN)
    assert t.niveles(AL + 2 * MIN) == {**NIVELES, "T-79B": "MUY_RECOMENDABLE"}
    assert t.niveles(AL) == NIVELES  # a ese instante, lo de antes
    cambio = t.cambios.cambio(t.cambios.activa(AL + MIN).id)
    assert cambio.avance == Avance(total=5, hechas=5, cambiaron=1, terminado_en=AL + MIN)


# --- Solo con base ---------------------------------------------------------------------------


@pytest.mark.integracion
def test_dos_que_guardan_al_mismo_tiempo_solo_entra_uno(pg):
    Tablero(repo=RepositorioPostgres(pg), cambios=RepositorioCambiosPostgres(pg, pg), ofertas=())

    def guardar(valor: int) -> str:
        motor = con_rol(pg, "oip_config")
        try:
            repo = RepositorioCambiosPostgres(motor, motor)
            repo.guardar(_nueva(1, valor), _cambio(1), AL)
            return "guardada"
        except BaseCambiada:
            return "alguien guardó antes"
        finally:
            motor.dispose()

    with ThreadPoolExecutor(4) as hilos:
        resultados = sorted(hilos.map(guardar, (81, 82, 83, 84)))
    assert resultados == ["alguien guardó antes"] * 3 + ["guardada"]
    with pg.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM config_version")) == 2
        assert c.scalar(text("SELECT count(*) FROM config_change")) == 1


@pytest.mark.integracion
def test_si_el_cambio_no_cabe_no_queda_la_version_sola(pg):
    """La versión y su fila de TAB-32 van en la misma transacción."""
    repo = RepositorioCambiosPostgres(pg, pg)
    Tablero(repo=RepositorioPostgres(pg), cambios=repo, ofertas=())
    with pg.begin() as c:
        c.execute(text("ALTER TABLE config_change ADD CONSTRAINT prueba CHECK (author <> 'x')"))
    with pytest.raises(ErrorRepositorio):
        repo.guardar(_nueva(1), CambioNuevo(base=1, autor="x"), AL)
    assert repo.activa(AL).id == 1


@pytest.mark.integracion
@pytest.mark.parametrize(
    ("rol", "orden"),
    [
        ("oip_config", "UPDATE config_version SET version = 'x'"),
        ("oip_config", "DELETE FROM config_version"),
        ("oip_config", "UPDATE config_change SET note = 'x'"),
        ("oip_config", "DELETE FROM config_change"),
        ("oip_config", "SELECT count(*) FROM evaluation"),
        ("oip_config", "SELECT client_alias FROM client_request"),
        ("oip_config", "SELECT postal_code FROM client_request"),
        ("oip_config", "UPDATE client_search SET state = 'LISTA'"),
        ("oip_config", "DELETE FROM client_request"),
        ("oip_ingesta", "UPDATE config_change SET note = 'x'"),
        ("oip_ingesta", "DELETE FROM config_change"),
        ("oip_lector", "UPDATE config_change SET recalc_done = 1"),
        ("oip_lector", "DELETE FROM config_change"),
        ("oip_avisos", "SELECT count(*) FROM config_change"),
    ],
)
def test_cada_rol_puede_solo_lo_suyo(pg, rol, orden):
    motor = con_rol(pg, rol)
    try:
        with motor.begin() as c, pytest.raises(Exception, match="permission denied"):
            c.execute(text(orden))
    finally:
        motor.dispose()


@pytest.mark.integracion
def test_el_lector_no_guarda_aunque_se_le_pida(pg):
    lector = con_rol(pg, "oip_lector")
    try:
        repo = RepositorioCambiosPostgres(lector)
        Tablero(repo=RepositorioPostgres(pg), cambios=repo, ofertas=())
        assert not repo.puede_guardar
        with pytest.raises(NoSePuedeGuardar):
            repo.guardar(_nueva(1), _cambio(1), AL)
        # Y con el mismo rol como escritor, la base lo niega.
        with pytest.raises(ErrorRepositorio):
            RepositorioCambiosPostgres(lector, lector).guardar(_nueva(1), _cambio(1), AL)
        assert repo.activa(AL).id == 1
    finally:
        lector.dispose()


def test_los_motores_se_revisan_al_construir():
    with pytest.raises(TypeError, match="lector"):
        RepositorioCambiosPostgres(None)
    assert "oip" not in repr(RepositorioCambiosMemoria(Tablero(ofertas=()).repo)).split("(")[1]
