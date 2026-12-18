"""T73 (73.1): ``RepositorioBusqueda`` en memoria y en PostgreSQL (CTR-30; TAB-30, TAB-31).

La misma batería corre sobre los dos repositorios (el entorno de ``test_t73_servicio``). Con
base, además: las operaciones del servicio funcionan con los permisos de ``oip_ingesta`` (sin
el alias del cliente) y las de ``oip-avisos`` con los de ``oip_avisos``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt

import pytest
from sqlalchemy import event, text

import test_t06_tester as t06
import test_t73_servicio as s
from oip.busqueda.modelos import EstadoComercio, item_de
from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
from oip.persistencia.busqueda import (
    ALIAS_OCULTO,
    EstadoBusqueda,
    RepositorioBusquedaPostgres,
    TipoAvisoBusqueda,
)
from oip.persistencia.repositorios import RepositorioPostgres, crear_motor

T, MIN = s.T, s.MIN
e = s.e


def _planeada(e) -> int:
    e.solicitud()
    r = e.servicio.tick(T)
    assert r.planeadas == (1,)
    return 1


def test_crear_al_cargar_es_una_sola_vez_y_buscar_crea_otra(e):
    e.solicitud()
    (guardada,) = e.repo.solicitudes_sin_busqueda()
    assert guardada.solicitud.items == (s.GTIN,)
    assert e.repo.crear(guardada, T, solo_si_no_hay=True) == 1
    assert e.repo.crear(guardada, T, solo_si_no_hay=True) is None
    assert e.repo.solicitudes_sin_busqueda() == ()
    assert e.repo.crear(guardada, T + MIN, solo_si_no_hay=False) == 2
    assert [b.numero for b in e.repo.abiertas()] == [1, 2]
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.BUSCANDO and b.planeada_en is None and b.comercios is None
    assert b.items == (s.GTIN,) and b.resultado is None
    assert e.repo.leer(99) is None
    assert e.repo.solicitud(guardada.id) == guardada


def test_la_solicitud_guardada_nunca_trae_el_alias(e):
    e.solicitud()
    (guardada,) = e.repo.solicitudes_sin_busqueda()
    assert s.ALIAS not in repr(guardada)
    assert ALIAS_OCULTO in repr(guardada) or "alias" not in repr(guardada).lower()


def test_productos_de_por_gtin_y_por_modelo_normalizado(e):
    e.cargar(s._obs(s.TP, "49.00", T - 5 * MIN), instante=T - 5 * MIN)
    por_gtin = e.repo.productos_de(item_de(s.GTIN))
    assert len(por_gtin) == 1
    assert e.repo.productos_de(item_de("td t73 1")) == por_gtin
    assert e.repo.productos_de(item_de("td-t73-1")) == por_gtin
    assert e.repo.productos_de(item_de("TD-T73-2")) == ()


def test_guardar_plan_una_sola_vez_con_sus_trabajos(e):
    numero = _planeada(e)
    b = e.repo.leer(numero)
    assert b.planeada_en == T.astimezone(dt.UTC)
    assert b.comercios[s.TP] is EstadoComercio.PENDIENTE
    trabajos = e.repo.trabajos(numero)
    assert len(trabajos) == 2 and all(t.busqueda == numero for t in trabajos)
    assert not e.repo.guardar_plan(numero, b.comercios, (), T + MIN)
    assert len(e.repo.trabajos(numero)) == 2
    # Un trabajo de otra búsqueda no entra.
    ajeno = dataclasses.replace(trabajos[0], busqueda=7)
    with pytest.raises(ValueError, match="search_id"):
        e.repo.guardar_plan(numero, b.comercios, (ajeno,), T + MIN)


def test_guardar_lista_reemplaza_las_opciones_y_no_toca_una_lista(e):
    numero = _planeada(e)
    trabajos = {t.comercio: t for t in e.repo.trabajos(numero)}
    e.entregar(trabajos[s.TP2], [s._obs(s.TP2, "52.00", T + 9 * MIN)], ahora=T + 10 * MIN)
    e.servicio.tick(T + 60 * MIN)
    assert e.repo.leer(numero).estado is EstadoBusqueda.PARCIAL
    assert len(e.repo.opciones(numero)) == 1
    assert [b.numero for b in e.repo.listar(estado=EstadoBusqueda.PARCIAL)] == [numero]
    e.entregar(trabajos[s.TP], [s._obs(s.TP, "49.00", T + 74 * MIN)], ahora=T + 75 * MIN)
    e.servicio.tick(T + 76 * MIN)
    b = e.repo.leer(numero)
    assert b.estado is EstadoBusqueda.LISTA and b.terminada_en == (T + 76 * MIN).astimezone(dt.UTC)
    assert [o.posicion for o in e.repo.opciones(numero)] == [1, 2]
    assert e.repo.abiertas() == ()
    # Una LISTA ya no cambia.
    assert e.servicio.tick(T + 80 * MIN).listas == ()


def test_marcar_aviso_una_sola_vez(e):
    numero = _planeada(e)
    for t in e.repo.trabajos(numero):
        e.entregar(t, ahora=T + 5 * MIN)
    e.servicio.tick(T + 6 * MIN)
    (aviso,) = e.repo.avisos_pendientes()
    assert aviso.tipo is TipoAvisoBusqueda.LISTA and aviso.busqueda.numero == numero
    # El 🛑 de una búsqueda que no está PARCIAL no se marca.
    assert not e.repo.marcar_aviso(numero, TipoAvisoBusqueda.TARDE, T + 7 * MIN)
    assert e.repo.marcar_aviso(numero, TipoAvisoBusqueda.LISTA, T + 7 * MIN)
    assert not e.repo.marcar_aviso(numero, TipoAvisoBusqueda.LISTA, T + 8 * MIN)
    assert e.repo.leer(numero).avisada_lista_en == (T + 7 * MIN).astimezone(dt.UTC)
    assert e.repo.avisos_pendientes() == ()


# --- Con base: permisos de cada rol --------------------------------------------------------


def _como(motor_dueno, rol: str):
    """Un motor sobre la misma base que entra con ``SET ROLE rol`` (los roles son NOLOGIN)."""
    motor = crear_motor(motor_dueno.url)

    @event.listens_for(motor, "connect")
    def _rol(conexion, _registro):  # pragma: no cover - lo llama SQLAlchemy
        with conexion.cursor() as cursor:
            cursor.execute(f"SET ROLE {rol}")

    return motor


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


@pytest.mark.integracion
def test_el_servicio_corre_con_los_permisos_de_oip_ingesta_y_oip_avisos(pg):
    dueno = s.Entorno(motor=pg)
    dueno.solicitud()
    ingesta = _como(pg, "oip_ingesta")
    avisos = _como(pg, "oip_avisos")
    try:
        repo = RepositorioBusquedaPostgres(ingesta)
        # Como en oip-ingesta: las partes B, A y D, todas con el rol oip_ingesta.
        servicio = s.ServicioBusqueda(
            repo,
            RepositorioAdquisicionPostgres(ingesta),
            RepositorioPostgres(ingesta),
            dueno.config,
            nuevo_id=s.Ids(),
        )
        r = servicio.tick(T)
        assert r.creadas == (1,) and r.planeadas == (1,)
        for t in repo.trabajos(1):
            dueno.entregar(t, [s._obs(t.comercio, "49.00", T + 4 * MIN)], ahora=T + 5 * MIN)
        assert servicio.tick(T + 6 * MIN).listas == (1,)
        assert len(repo.opciones(1)) == 2  # leyó observaciones y productos como oip_ingesta
        # oip_ingesta no lee el alias ni borra búsquedas.
        with ingesta.connect() as c, pytest.raises(Exception, match="permission denied"):
            c.execute(text("SELECT client_alias FROM client_request"))
        with ingesta.begin() as c, pytest.raises(Exception, match="permission denied"):
            c.execute(text("DELETE FROM client_search"))
        # oip-avisos lee y marca, pero no cambia el estado.
        repo_avisos = RepositorioBusquedaPostgres(avisos)
        (aviso,) = repo_avisos.avisos_pendientes()
        assert repo_avisos.marcar_aviso(1, TipoAvisoBusqueda.LISTA, T + 7 * MIN)
        with avisos.begin() as c, pytest.raises(Exception, match="permission denied"):
            c.execute(text("UPDATE client_search SET state = 'BUSCANDO'"))
    finally:
        ingesta.dispose()
        avisos.dispose()


@pytest.mark.integracion
def test_postgres_rechaza_una_busqueda_terminada_sin_resultado(pg):
    with pg.begin() as c, pytest.raises(Exception, match="resultado_al_terminar|tasa_al_terminar"):
        c.execute(
            text(
                "INSERT INTO client_search (client_request_id, config_version_id, items, state,"
                " started_at) VALUES (gen_random_uuid(), 1, ARRAY['x'], 'LISTA', now())"
            )
        )
