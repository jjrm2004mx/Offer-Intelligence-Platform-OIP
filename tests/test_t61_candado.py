"""T61: una sola vuelta de ``oip-avisos`` a la vez (el candado de la base).

``RepositorioAvisos.candado()`` en memoria y en PostgreSQL (``pg_try_advisory_lock`` de sesión,
probado con el rol ``oip_avisos``), ``Servicio.correr(comprobar=)`` y la CLI: ``oip avisos tick``
con el servicio activo sale con 1 sin tocar nada, ``oip avisos correr`` sale con 1 si otro lo
tiene o si lo pierde, y ``oip viaje reconsultar`` no lo toma.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, text

import test_t06_tester as t06
import test_t59_servicio as t59
from oip.avisos.telegram import EmisorFalso
from oip.persistencia.avisos import (
    CandadoOcupado,
    CandadoPerdido,
    RepositorioAvisos,
    RepositorioAvisosMemoria,
    RepositorioAvisosPostgres,
)
from oip.persistencia.avisos.postgres import CLAVE_CANDADO
from oip.persistencia.repositorios import ErrorRepositorio, crear_motor

T, MIN = t59.T, t59.MIN


# --- Memoria ------------------------------------------------------------------------------


def test_memoria_una_vuelta_a_la_vez_y_se_suelta_al_salir():
    repo = RepositorioAvisosMemoria()
    assert isinstance(repo, RepositorioAvisos)
    with repo.candado() as candado:
        candado.comprobar()
        with pytest.raises(CandadoOcupado), repo.candado():
            pass
    with repo.candado():  # suelto
        pass


def test_memoria_se_suelta_aunque_la_vuelta_falle():
    repo = RepositorioAvisosMemoria()
    with pytest.raises(RuntimeError), repo.candado():
        raise RuntimeError("falla")
    with repo.candado():
        pass


def test_los_errores_del_candado_son_del_repositorio_y_sin_datos():
    assert issubclass(CandadoOcupado, ErrorRepositorio)
    assert issubclass(CandadoPerdido, ErrorRepositorio)
    assert str(CandadoOcupado()) == "otra vuelta de oip-avisos ya está corriendo"
    assert str(CandadoPerdido()) == "se perdió el candado de oip-avisos"


# --- PostgreSQL ----------------------------------------------------------------------------


@pytest.fixture
def motores():
    """Dos motores sobre la base de pruebas, como dos procesos, con el rol ``oip_avisos``
    (``SET ROLE`` en cada conexión: el rol de MIG-0007 es ``NOLOGIN`` y es de todo el servidor,
    así que la prueba no le pone contraseña). Un tercero, el dueño, para mirar y cortar."""
    url = t06._url()
    dueno = crear_motor(url)
    t06._limpiar(dueno)
    t06._alembic(dueno, "upgrade", "head")
    creados = []

    def como_avisos():
        motor = crear_motor(url)

        @event.listens_for(motor, "connect")
        def _rol(conexion_dbapi, _registro):
            with conexion_dbapi.cursor() as cursor:
                cursor.execute("SET ROLE oip_avisos")
            conexion_dbapi.commit()

        creados.append(motor)
        return motor

    try:
        yield como_avisos, dueno
    finally:
        for motor in creados:
            motor.dispose()
        t06._limpiar(dueno)
        dueno.dispose()


def _quien_lo_tiene(dueno) -> list[int]:
    with dueno.connect() as c:
        return list(
            c.execute(
                text(
                    "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND granted"
                    " AND objsubid = 1 AND ((classid::bigint << 32) | objid::bigint) = :clave"
                    " AND database = (SELECT oid FROM pg_database"
                    " WHERE datname = current_database())"
                ),
                {"clave": CLAVE_CANDADO},
            ).scalars()
        )


@pytest.mark.integracion
def test_postgres_dos_procesos_no_dan_vueltas_a_la_vez(motores):
    como_avisos, dueno = motores
    uno, otro = RepositorioAvisosPostgres(como_avisos()), RepositorioAvisosPostgres(como_avisos())
    with uno.candado() as candado:
        candado.comprobar()
        assert len(_quien_lo_tiene(dueno)) == 1
        with pytest.raises(CandadoOcupado), otro.candado():
            pass
        candado.comprobar()  # el intento del otro no lo movió
    assert _quien_lo_tiene(dueno) == []
    with otro.candado():  # suelto: el otro ya puede
        assert len(_quien_lo_tiene(dueno)) == 1
    assert _quien_lo_tiene(dueno) == []


@pytest.mark.integracion
def test_postgres_la_conexion_del_candado_no_deja_una_transaccion_abierta(motores):
    como_avisos, dueno = motores
    repo = RepositorioAvisosPostgres(como_avisos())
    with repo.candado(), dueno.connect() as c:
        (pid,) = _quien_lo_tiene(dueno)
        estado = c.execute(
            text("SELECT state FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
        ).scalar()
        assert estado == "idle"  # no "idle in transaction"


@pytest.mark.integracion
def test_postgres_si_se_cae_la_conexion_el_candado_se_pierde_y_se_puede_volver_a_tomar(motores):
    como_avisos, dueno = motores
    repo = RepositorioAvisosPostgres(como_avisos())
    with repo.candado() as candado:
        (pid,) = _quien_lo_tiene(dueno)
        with dueno.connect() as c:
            assert c.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid}).scalar()
        with pytest.raises(CandadoPerdido):
            candado.comprobar()
    # PostgreSQL lo soltó al cortarse la conexión; la conexión rota no volvió al pool.
    assert _quien_lo_tiene(dueno) == []
    with repo.candado() as candado:
        candado.comprobar()


@pytest.mark.integracion
def test_postgres_se_suelta_aunque_la_vuelta_falle(motores):
    como_avisos, dueno = motores
    repo = RepositorioAvisosPostgres(como_avisos())
    with pytest.raises(RuntimeError), repo.candado():
        raise RuntimeError("falla")
    assert _quien_lo_tiene(dueno) == []


# --- Servicio.correr ---------------------------------------------------------------------


def test_correr_comprueba_antes_de_cada_vuelta_y_se_detiene_si_lo_pierde():
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = t59.Reloj(T)
    servicio = t59._servicio(d, avisos, EmisorFalso([], reloj=reloj))
    llamadas = []

    def comprobar():
        llamadas.append(reloj.ahora)
        if len(llamadas) == 3:
            raise CandadoPerdido

    def dormir(segundos):
        reloj.ahora += t59.dt.timedelta(seconds=segundos)

    with pytest.raises(CandadoPerdido):
        servicio.correr(reloj, 30.0, dormir=dormir, vueltas=5, comprobar=comprobar)
    assert len(llamadas) == 3  # dos vueltas y la tercera no empezó


# --- CLI ----------------------------------------------------------------------------------


@pytest.fixture
def entorno(tmp_path):
    ruta = tmp_path / "oip-config.yaml"
    ruta.write_text(t59._texto_config(), encoding="utf-8")
    return {
        "OIP_CONFIG": str(ruta),
        "OIP_AVISOS_URL_TABLERO": t59.URL,
        "OIP_AVISOS_DESDE": (T - t59.HORA).isoformat(),
    }


@pytest.mark.parametrize("accion", [["avisos", "tick"], ["avisos", "correr"]])
def test_cli_con_otra_vuelta_activa_sale_con_1_sin_tocar_nada(entorno, capsys, accion):
    d = t59.Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    emisor = EmisorFalso([True], reloj=t59.Reloj(T))
    with avisos.candado():
        codigo = t59._oip(accion, entorno, d, avisos, emisor, t59.Reloj(T), vueltas=1)
    assert codigo == 1
    err = capsys.readouterr().err
    assert "ya está corriendo" in err and "systemctl --user stop oip-avisos" in err
    assert avisos.decisiones_pendientes() == () and avisos.estados_de_viaje() == ()
    assert emisor.enviados == []
    # Suelto, la misma vuelta sí corre.
    assert t59._oip(["avisos", "tick"], entorno, d, avisos, emisor, t59.Reloj(T)) == 0
    assert len(emisor.enviados) == 1


def test_cli_correr_suelta_el_candado_al_salir(entorno):
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    emisor = EmisorFalso([], reloj=t59.Reloj(T))
    assert (
        t59._oip(
            ["avisos", "correr"],
            entorno,
            d,
            avisos,
            emisor,
            t59.Reloj(T),
            dormir=lambda _: None,
            vueltas=2,
        )
        == 0
    )
    with avisos.candado():
        pass


def test_cli_correr_sale_con_1_si_pierde_el_candado(entorno, capsys, monkeypatch):
    d = t59.Datos()
    avisos = RepositorioAvisosMemoria(d.repo)
    emisor = EmisorFalso([], reloj=t59.Reloj(T))
    from oip.persistencia.avisos import memoria

    def perdido(_self):
        raise CandadoPerdido

    monkeypatch.setattr(memoria._CandadoMemoria, "comprobar", perdido)
    codigo = t59._oip(
        ["avisos", "correr"],
        entorno,
        d,
        avisos,
        emisor,
        t59.Reloj(T),
        dormir=lambda _: None,
        vueltas=3,
    )
    assert codigo == 1
    assert "se perdió el candado de oip-avisos; se sale para que systemd lo reinicie" in (
        capsys.readouterr().err
    )


def test_cli_viaje_reconsultar_no_toma_el_candado(entorno, capsys):
    d = t59.Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = t59.Reloj(T)
    assert (
        t59._oip(["avisos", "tick"], entorno, d, avisos, EmisorFalso([True], reloj=reloj), reloj)
        == 0
    )
    capsys.readouterr()
    with avisos.candado():  # el servicio corriendo
        codigo = t59._oip(
            ["viaje", "reconsultar", "--tienda", t59.SUCURSAL_PRUEBA],
            entorno,
            d,
            avisos,
            None,
            reloj,
        )
    assert codigo == 0
    assert '"checks"' in capsys.readouterr().out
