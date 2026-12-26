"""T93: los topes de SerpApi y el horario de la PC se cambian en el tablero (DEC-378; CTR-24 v1.4;
MIG-0019).

El Worker manda lo que tiene por ``POST /v1/ajustes`` y recibe lo que debe tener; la pantalla
Configuración › Tu PC enseña las dos cosas. Con base, cada servicio trabaja como su rol. Todo
sintético: nada abre la red ni consulta comercios.
"""

from __future__ import annotations

import datetime as dt
import json
from importlib import util
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.schema import CreateTable

import test_migraciones as tm
import test_t06_tester as t06
from config_v4 import configuracion_v4
from configurable_datos import AL, MIN, Tablero, con_rol
from oip.adquisicion.equipo import (
    Ajustes,
    ReporteWorker,
    Topes,
    ajustes,
    dia_en_que_se_acaban,
    ya_los_tomo,
)
from oip.persistencia.adquisicion import (
    RepositorioAdquisicionMemoria,
    RepositorioAdquisicionPostgres,
    tablas,
)
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from oip.persistencia.repositorios import ErrorDeIntegridad, RepositorioMemoria, crear_motor
from test_t66_ingesta import EQUIPO, Ingesta, T
from test_t79_vistas_configuracion import Sitio, _llano, credenciales  # noqa: F401

ZONA = "America/Tijuana"
FUENTE = {"via": "serpapi", "store_codes": ["1"]}
#: Lo que manda la PC: 6 usadas hoy y 61 en el mes, con otros topes que los del tablero.
CONSULTAS = {
    "dia": "2026-12-16",
    "usadasHoy": 6,
    "usadasMes": 61,
    "diario": 20,
    "clientes": 5,
    "mensual": 250,
}
DE_LA_PC = Topes(20, 5, 250)
HORARIO = {"desde": 9, "hasta": 24}


def _config(target: bool = True, worker: dict | None = None, **cambios):
    encendido = {"active": True, "terms_reviewed_on": dt.date(2026, 12, 1), "access_mode": "api"}
    base = {
        "acquisition__authorized_host": EQUIPO,
        "acquisition__discovery__homedepot__source": "external",
        "acquisition__tracking__sources": {
            "homedepot": {**FUENTE, "daily_cap": 5, "client_reserve": 2},
            "target": {**FUENTE, "daily_cap": 3, "client_reserve": 1},
        },
        "retailers__target__active": False,
    }
    for comercio in ("homedepot", "target") if target else ("homedepot",):
        base.update({f"retailers__{comercio}__{k}": v for k, v in encendido.items()})
    if worker is not None:
        base["acquisition__worker"] = worker
    return configuracion_v4(**{**base, **cambios})


# --- Qué se le pide a la PC ------------------------------------------------------------------


def test_el_tope_del_dia_es_la_suma_de_los_comercios_encendidos():
    assert ajustes(_config().contenido) == Ajustes(Topes(8, 3, None), None)
    assert ajustes(_config(target=False).contenido).topes == Topes(5, 2, None)
    completo = {"monthly_cap": 250, "start_hour": 9, "end_hour": 24}
    assert ajustes(_config(worker=completo).contenido) == Ajustes(Topes(8, 3, 250), (9, 24))


def test_sin_ningun_comercio_encendido_no_se_piden_topes():
    apagado = _config(target=False, retailers__homedepot__active=False)
    assert ajustes(apagado.contenido) == Ajustes(None, None)


@pytest.mark.parametrize(
    "worker", [{"start_hour": 9}, {"end_hour": 9}, {"start_hour": 9, "end_hour": 9}]
)
def test_un_horario_a_medias_o_al_reves_no_entra(worker):
    with pytest.raises(Exception, match=r"acquisition\.worker"):
        _config(worker=worker)


def test_ya_los_tomo_compara_solo_lo_que_se_pide():
    def r(topes, horario=(9, 24)):
        return ReporteWorker(AL, topes=topes, horario=horario)

    pide = Ajustes(Topes(8, 3, None), None)
    assert ya_los_tomo(r(Topes(8, 3, 250)), pide)
    assert not ya_los_tomo(r(Topes(20, 5, 250)), pide)
    assert not ya_los_tomo(r(Topes(8, 3, 250)), Ajustes(Topes(8, 3, 1000), None))
    assert not ya_los_tomo(r(Topes(8, 3, 250)), Ajustes(None, (8, 22)))
    # La PC no deja pasar el día del mes ni la reserva del día: también cuenta como tomado.
    assert ya_los_tomo(r(Topes(5, 3, 5)), Ajustes(Topes(8, 3, 5), None))


def test_el_dia_en_que_se_acaban():
    hoy = dt.date(2026, 12, 26)
    assert dia_en_que_se_acaban(hoy, 6, 61, 8, 250) is None
    assert dia_en_que_se_acaban(hoy, 0, 250, 8, 250) == hoy
    assert dia_en_que_se_acaban(hoy, 8, 240, 8, 250) == dt.date(2026, 12, 29)
    # Con 8 al día desde el 1, las 250 alcanzan 31 días y 2 consultas más.
    assert dia_en_que_se_acaban(dt.date(2027, 1, 1), 0, 0, 12, 250) == dt.date(2027, 1, 22)


# --- POST /v1/ajustes ------------------------------------------------------------------------


@pytest.fixture
def ing():
    return Ingesta(_config(worker={"monthly_cap": 250, "start_hour": 9, "end_hour": 24}))


def test_la_pc_manda_lo_suyo_y_recibe_lo_del_tablero(ing):
    r = ing.post("/v1/ajustes", {"consultas": CONSULTAS, "horario": {"desde": 8, "hasta": 20}})
    assert r.status_code == 200
    assert r.json() == {
        "consultas": {"diario": 8, "clientes": 3, "mensual": 250},
        "horario": HORARIO,
    }
    (fila,) = ing.adq.filas(tablas.worker_report)
    assert (fila["used_today"], fila["used_month"], fila["daily_cap"]) == (6, 61, 20)
    assert (fila["start_hour"], fila["end_hour"]) == (8, 20)
    assert fila["received_at"] == T
    # Otro reporte reemplaza al anterior.
    assert ing.post("/v1/ajustes", {"consultas": None, "horario": None}).status_code == 200
    (fila,) = ing.adq.filas(tablas.worker_report)
    assert fila["daily_cap"] is None and fila["start_hour"] is None


def test_lo_que_jesus_no_ha_puesto_va_nulo():
    ing = Ingesta(_config())
    r = ing.post("/v1/ajustes", {"consultas": CONSULTAS, "horario": HORARIO})
    assert r.json() == {
        "consultas": {"diario": 8, "clientes": 3, "mensual": None},
        "horario": None,
    }


def test_un_cambio_en_el_tablero_vale_en_la_siguiente_vuelta(ing):
    ing.recepcion.usar_configuracion(_config(target=False).contenido)
    r = ing.post("/v1/ajustes", {})
    assert r.json()["consultas"] == {"diario": 5, "clientes": 2, "mensual": None}


@pytest.mark.parametrize(
    ("cuerpo", "campo"),
    [
        ({"x": 1}, "campo desconocido"),
        ({"consultas": []}, "consultas"),
        ({"consultas": {"diario": 1}}, "consultas"),
        ({"consultas": {**CONSULTAS, "ip": "1"}}, "consultas"),
        ({"consultas": {**CONSULTAS, "usadasHoy": -1}}, "consultas.usadasHoy"),
        ({"consultas": {**CONSULTAS, "diario": 8.0}}, "consultas.diario"),
        ({"consultas": {**CONSULTAS, "dia": "2026-13-01"}}, "consultas.dia"),
        ({"consultas": {**CONSULTAS, "dia": "hoy"}}, "consultas.dia"),
        ({"horario": {"desde": 24, "hasta": 24}}, "horario.desde"),
        ({"horario": {"desde": 9}}, "horario"),
    ],
)
def test_un_cuerpo_fuera_del_contrato_no_se_guarda(ing, cuerpo, campo):
    r = ing.post("/v1/ajustes", crudo=json.dumps(cuerpo).encode())
    assert (r.status_code, r.json()["field"]) == (422, campo)
    assert ing.adq.filas(tablas.worker_report) == ()


def test_sin_token_no_responde(ing):
    r = ing.post("/v1/ajustes", {"consultas": CONSULTAS}, token=None)
    assert (r.status_code, r.content) == (401, b"")
    assert ing.adq.filas(tablas.worker_report) == ()


# --- La pantalla -----------------------------------------------------------------------------


class _Sitio(Sitio):
    def __init__(self, directorio, credenciales, configuracion) -> None:  # noqa: F811
        super().__init__(directorio, credenciales, t=Tablero(configuracion))
        self.adq = RepositorioAdquisicionMemoria(self.t.repo)
        self.consultas._adquisicion = self.adq

    def reportar(self, topes=DE_LA_PC, horario=(9, 24), hace=MIN, dia=None) -> None:
        local = dia or AL.astimezone(dt.timezone(dt.timedelta(hours=-8))).date()
        self.adq.guardar_reporte(ReporteWorker(AL - hace, local, 6, 61, topes, horario))

    def texto(self) -> str:
        return _llano(self.abrir("/configuracion/pc"))


@pytest.fixture
def sitio(tmp_path, credenciales):  # noqa: F811
    return _Sitio(tmp_path, credenciales, _config())


def test_sin_reporte_lo_dice_y_se_puede_guardar(sitio):
    texto = sitio.texto()
    assert "Tu PC todavía no manda sus datos aquí" in texto
    assert "8 (Home Depot, 5; Target, 3), y de esas aparta 3 para tus clientes" in texto


def test_ensena_lo_que_tiene_la_pc_y_si_ya_tomo_los_cambios(sitio):
    sitio.reportar()
    texto = sitio.texto()
    for frase in ("6 de 20", "61 de 250", "quedan 189", "9:00 a 24:00", "Todavía no toma"):
        assert frase in texto, frase
    sitio.reportar(Topes(8, 3, 250))
    assert "Ya usa los valores de esta pantalla" in sitio.texto()
    sitio.reportar(Topes(8, 3, 250), hace=60 * MIN)
    assert "No responde: esto es lo último que dijo" in sitio.texto()


def test_lo_usado_otro_dia_o_en_otro_mes_no_cuenta(sitio):
    hoy = AL.date()
    sitio.reportar(dia=hoy.replace(day=1))
    assert "0 de 20" in sitio.texto() and "61 de 250" in sitio.texto()
    sitio.reportar(dia=hoy.replace(month=hoy.month - 1))
    assert "0 de 250" in sitio.texto()


def test_avisa_si_no_alcanzan(sitio):
    sitio.reportar(Topes(60, 5, 250))
    assert "se acaban antes del" in sitio.texto()
    sitio.reportar(Topes(8, 3, 61))
    assert "Ya no quedan consultas de este mes" in sitio.texto()


def test_guardar_y_regresar_el_horario_a_la_pc(sitio):
    pagina = sitio.guardar(
        "pc",
        acquisition__worker__monthly_cap="1000",
        acquisition__worker__start_hour="8",
        acquisition__worker__end_hour="22",
    )
    assert "Tu PC" in _llano(pagina)
    guardada = sitio.t.repo.version_configuracion_activa(sitio.ahora).configuracion.contenido
    assert ajustes(guardada) == Ajustes(Topes(8, 3, 1000), (8, 22))
    sitio.guardar("pc", acquisition__worker__start_hour="", acquisition__worker__end_hour="")
    guardada = sitio.t.repo.version_configuracion_activa(sitio.ahora).configuracion.contenido
    assert ajustes(guardada) == Ajustes(Topes(8, 3, 1000), None)


def test_los_campos_salen_llenos_con_lo_que_tiene_la_pc(sitio):
    claves = [f"acquisition.worker.{x}" for x in ("monthly_cap", "start_hour", "end_hour")]

    def campos() -> list[str]:
        formulario = sitio.llenar("pc")
        return [formulario[c][0] for c in claves]

    assert campos() == ["", "", ""]
    sitio.reportar()
    assert campos() == ["250", "9", "24"]
    # Cambiar una sola hora basta: la otra ya va escrita.
    sitio.guardar("pc", acquisition__worker__end_hour="22")
    guardada = sitio.t.repo.version_configuracion_activa(sitio.ahora).configuracion.contenido
    assert ajustes(guardada) == Ajustes(Topes(8, 3, 250), (9, 22))
    sitio.reportar(Topes(8, 3, 100), horario=(1, 2))  # lo guardado manda sobre lo que diga la PC
    assert campos() == ["250", "9", "22"]


@pytest.mark.parametrize(
    ("desde", "hasta", "mensaje"),
    [
        ("9", "", "Falta esta hora"),
        ("", "9", "Falta esta hora"),
        ("22", "8", "Debe ser mayor que la hora en que empieza"),
        ("9", "25", "Debe estar entre"),
    ],
)
def test_un_horario_que_no_vale_se_explica_y_no_se_guarda(sitio, desde, hasta, mensaje):
    formulario = sitio.llenar(
        "pc", acquisition__worker__start_hour=desde, acquisition__worker__end_hour=hasta
    )
    r = sitio.enviar("/configuracion/pc", formulario, 422)
    assert mensaje in _llano(r.text)


def test_subir_las_de_un_comercio_avisa_con_el_plan_de_jesus(tmp_path, credenciales):  # noqa: F811
    sitio = _Sitio(tmp_path, credenciales, _config(worker={"monthly_cap": 300}))
    formulario = sitio.llenar("busqueda", acquisition__tracking__sources__target__daily_cap="8")
    r = sitio.enviar("/configuracion/busqueda/vista-previa", formulario, 200)
    texto = _llano(r.text)
    assert "SerpApi: de 8 a 13 consultas al día como máximo, unas 390 al mes." in texto
    assert "Tu plan trae 300, y tu PC se detiene al llegar a su tope." in texto


# --- MIG-0019 y los roles --------------------------------------------------------------------


def _migracion():
    ruta = Path(__file__).parents[1] / "migrations" / "versions" / "0019_reporte_worker.py"
    spec = util.spec_from_file_location("m0019", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_0019_crea_lo_mismo_que_el_modelo_y_da_a_cada_rol_solo_lo_suyo():
    modulo = _migracion()
    sql = tm._sql(command.upgrade, f"{modulo.down_revision}:{modulo.revision}")
    generadas = tm._create_tables(sql)
    assert set(generadas) == set(tablas.TABLAS_0019)
    creada = str(CreateTable(tablas.worker_report).compile(dialect=postgresql.dialect()))
    assert generadas["worker_report"] == tm._cuerpo(creada)[1]
    assert [x for x in tm._sentencias(sql) if x.startswith("GRANT ")] == [
        "GRANT SELECT, INSERT, UPDATE ON worker_report TO oip_ingesta",
        "GRANT SELECT ON worker_report TO oip_lector",
    ]


def test_un_solo_renglon_y_los_topes_completos():
    adq = RepositorioAdquisicionMemoria(RepositorioMemoria())
    with pytest.raises(ErrorDeIntegridad):
        adq.guardar_reporte(ReporteWorker(AL, topes=Topes(8, 3, None)))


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
def test_en_la_base_cada_servicio_con_su_rol(pg):
    ingesta, lector = con_rol(pg, "oip_ingesta"), con_rol(pg, "oip_lector")
    adq = RepositorioAdquisicionPostgres(ingesta)
    lectura = ConsultasLecturaPostgres(lector, _config(), ZONA)
    assert lectura.reporte_worker() is None
    for usadas in (6, 7):  # el segundo reemplaza al primero
        r = ReporteWorker(AL, AL.date(), usadas, 61, Topes(8, 3, 250), (9, 24))
        adq.guardar_reporte(r)
    memoria = RepositorioAdquisicionMemoria(RepositorioMemoria())
    memoria.guardar_reporte(r)
    en_memoria = ConsultasLecturaMemoria(memoria.base, _config(), ZONA, adquisicion=memoria)
    assert lectura.reporte_worker() == r == en_memoria.reporte_worker()
    for motor, orden in (
        (lector, "UPDATE worker_report SET used_today = 0"),
        (ingesta, "DELETE FROM worker_report"),
    ):
        with pytest.raises(ProgrammingError), motor.connect() as c:
            c.execute(text(orden))
    t06._alembic(pg, "downgrade", _migracion().down_revision)
    t06._alembic(pg, "upgrade", "head")
    assert lectura.reporte_worker() is None
