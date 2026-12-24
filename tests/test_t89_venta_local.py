"""T89: en cuánto se vende algo cerca, puesto en el tablero (CMP-105 a CMP-108; CTR-39; DEC-374;
MIG-0018).

Lo escrito, el repositorio (en memoria y en PostgreSQL **como** ``oip_config``, ``oip_ingesta`` y
``oip_lector``), el recálculo, la migración y las pantallas, llenadas como lo haría el navegador
(``Pagina`` de T79). Todo sintético: ningún comercio se consulta (DEC-194).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import html
from decimal import Decimal
from importlib import util
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError
from sqlalchemy.schema import CreateIndex, CreateTable

import test_migraciones as tm
import test_t06_tester as t06
from config_v4 import configuracion_v4
from configurable_datos import AL, MIN, OFERTAS, Tablero, con_rol
from oip.catalogos import Canal, Condicion, Motivo, TipoRegistro
from oip.configurable.locales import RecalculadorLocal
from oip.configurable.servicio import Configurador
from oip.entradas.capturas import Moneda
from oip.lectura.formato import Monto
from oip.persistencia.configurable import RepositorioCambiosPostgres
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from oip.persistencia.locales import (
    AnuncioNuevo,
    EstimadoNuevo,
    NoEsta,
    NoSePuedeGuardar,
    RepositorioLocales,
    RepositorioLocalesMemoria,
    RepositorioLocalesPostgres,
    YaSeUso,
    tablas,
)
from oip.persistencia.repositorios import RepositorioPostgres, crear_motor
from oip.registros.locales import (
    AnuncioEscrito,
    EstimadoEscrito,
    revisar_anuncio,
    revisar_estimado,
)
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from pantalla import activa
from test_t42_api import ENTORNO, secretos_en
from test_t79_vistas_configuracion import Pagina

D = Decimal
HOY = dt.date(2026, 12, 18)  # AL en Tijuana
ZONA = "America/Tijuana"
CLAVE = "clave-sintetica-t89"
CIUDADES = ("tijuana", "san_diego")
ANUNCIO = AnuncioEscrito("850", "MXN", "18.50", "tijuana", "new", "2026-12-10")


# --- Lo escrito ------------------------------------------------------------------------------


def test_lo_bien_escrito_se_entiende():
    r = revisar_estimado(EstimadoEscrito("$1,062.50", "used"))
    assert r.errores == {}
    assert dict(r.valores) == {"precio": D("1062.50"), "condicion": Condicion.USED}
    r = revisar_anuncio(ANUNCIO, CIUDADES, HOY)
    assert r.errores == {} and r.valores["cambio"] == D("18.50")
    assert r.valores["moneda"] is Moneda.MXN and r.valores["vendido"] is False
    # En dólares el tipo de cambio no cuenta, aunque haya quedado escrito.
    en_dolares = dataclasses.replace(ANUNCIO, moneda="USD", cambio="basura", vendido="si")
    r = revisar_anuncio(en_dolares, CIUDADES, HOY)
    assert r.errores == {} and r.valores["cambio"] is None and r.valores["vendido"] is True


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        *(("precio", x) for x in ("", "0", "-5", "1.234", "1e3", "NaN", "٣")),
        ("moneda", "EUR"),
        *(("cambio", x) for x in ("", "0", "0.054", "mucho", "185")),
        *(("ciudad", x) for x in ("", "monterrey")),
        ("condicion", "roto"),
        *(("fecha", x) for x in ("", "2026-12-19", "10/12/2026")),
    ],
)
def test_cada_campo_mal_tiene_su_error(campo, valor):
    r = revisar_anuncio(dataclasses.replace(ANUNCIO, **{campo: valor}), CIUDADES, HOY)
    assert set(r.errores) == {campo} and campo not in r.valores


# --- Guardar, leer y recalcular --------------------------------------------------------------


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


@dataclasses.dataclass
class Entorno:
    tablero: Tablero
    locales: RepositorioLocales
    consultas: object
    recalculador: RecalculadorLocal

    def registro(self, al=AL, modelo="T-79E"):
        return self.tablero.registros(al)[modelo]

    @property
    def producto(self) -> UUID:
        return self.registro().id_producto

    def local(self, al):
        return next(c for c in self.registro(al).canales if c.canal is Canal.LOCAL)

    def estimado(self, precio="100", condicion=Condicion.NEW, id_=None) -> EstimadoNuevo:
        version = self.tablero.version.id
        return EstimadoNuevo(
            id_ or uuid4(), self.producto, condicion, D(precio), HOY, "jesus", version
        )

    def anuncio(self, precio="80", ciudad="tijuana", **k) -> AnuncioNuevo:
        campos = {
            "condicion": Condicion.NEW,
            "moneda": Moneda.USD,
            "cambio": None,
            "vendido": False,
            "fecha": HOY,
        } | k
        return AnuncioNuevo(
            uuid4(),
            self.producto,
            precio=D(precio),
            ciudad=ciudad,
            usuario="jesus",
            id_configuracion=self.tablero.version.id,
            **campos,
        )

    def capturas(self, al=AL):
        return self.consultas.capturas(self.producto, al)


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def e(request):
    """Las ofertas de T79. En PostgreSQL guarda ``oip_config``, lee ``oip_lector`` y recalcula
    ``oip_ingesta``."""
    config = configuracion_v4()
    if request.param == "memoria":
        tablero = Tablero()
        locales = RepositorioLocalesMemoria(tablero.repo)
        consultas = ConsultasLecturaMemoria(tablero.repo, config, ZONA, locales=locales)
        yield Entorno(tablero, locales, consultas, RecalculadorLocal(tablero.repo, locales))
        return
    pg = request.getfixturevalue("pg")
    repo = RepositorioPostgres(pg)
    tablero = Tablero(repo=repo, cambios=RepositorioCambiosPostgres(pg, pg))
    roles = [con_rol(pg, r) for r in ("oip_config", "oip_lector", "oip_ingesta")]
    escritor, lector, ingesta = roles
    yield Entorno(
        tablero,
        RepositorioLocalesPostgres(escritor),
        ConsultasLecturaPostgres(lector, config, ZONA),
        RecalculadorLocal(RepositorioPostgres(ingesta), RepositorioLocalesPostgres(ingesta)),
    )
    for motor in roles:
        motor.dispose()


def test_con_el_precio_puesto_oip_calcula_la_ganancia_local(e):
    assert isinstance(e.locales, RepositorioLocales) and e.locales.puede_guardar
    antes = e.registro()
    assert Motivo.SIN_CANAL_DISPONIBLE in antes.motivos and e.local(AL).precio_venta is None
    e.locales.guardar(e.estimado("100"), AL)
    c = e.capturas()
    assert [(x.precio.texto, x.del_tablero) for x in c.estimados] == [("$100.00", True)]
    assert c.por_recalcular.utc == AL
    assert e.recalculador.tick(AL + MIN) is False
    ahora = AL + MIN
    despues = e.registro(ahora)
    local = e.local(ahora)
    assert local.precio_venta == D("90.00")  # menos el 10 % del regateo
    assert local.margen_ajustado is not None and local.margen_ajustado > 0
    assert Motivo.SIN_CANAL_DISPONIBLE not in despues.motivos
    # Los mismos datos de antes: solo cambió el precio local.
    assert despues.id_evaluacion_anterior == antes.id
    assert despues.entrada.oferta == antes.entrada.oferta
    assert despues.entrada.instante == antes.entrada.instante
    assert e.capturas(ahora).por_recalcular is None
    # Otra vuelta ya no hace nada.
    assert e.recalculador.tick(AL + 2 * MIN) is False
    assert e.registro(AL + 2 * MIN).id == despues.id


def test_las_ofertas_de_otros_articulos_no_se_tocan(e):
    antes = {m: r.id for m, r in e.tablero.registros().items() if m != "T-79E"}
    e.locales.guardar(e.estimado(), AL)
    e.recalculador.tick(AL + MIN)
    despues = e.tablero.registros(AL + MIN)
    assert {m: despues[m].id for m in antes} == antes


def test_el_anuncio_mas_barato_pone_el_tope_y_quitarlo_lo_devuelve(e):
    e.locales.guardar(e.estimado("100"), AL)
    pesos = e.anuncio("1295", moneda=Moneda.MXN, cambio=D("18.50"))  # 70 dólares
    e.locales.guardar(pesos, AL)
    e.locales.guardar(e.anuncio("40", condicion=Condicion.USED), AL)  # de otro estado: no cuenta
    e.recalculador.tick(AL + MIN)
    assert e.local(AL + MIN).precio_venta == D("63.00")
    c = e.capturas(AL + MIN)
    assert c.ultimo_tipo_de_cambio == D("18.50") and len(c.comparables) == 2
    e.locales.quitar(e.producto, pesos.id, "jesus", AL + 2 * MIN)
    assert e.capturas(AL + 2 * MIN).por_recalcular.utc == AL + 2 * MIN
    e.recalculador.tick(AL + 3 * MIN)
    assert e.local(AL + 3 * MIN).precio_venta == D("90.00")
    with pytest.raises(NoEsta):
        e.locales.quitar(e.producto, pesos.id, "jesus", AL + 3 * MIN)


def test_quitar_el_unico_precio_vuelve_a_dejarla_sin_canal(e):
    puesto = e.estimado()
    e.locales.guardar(puesto, AL)
    e.recalculador.tick(AL + MIN)
    e.locales.quitar(e.producto, puesto.id, "jesus", AL + 2 * MIN)
    e.recalculador.tick(AL + 3 * MIN)
    assert Motivo.SIN_CANAL_DISPONIBLE in e.registro(AL + 3 * MIN).motivos
    assert e.capturas(AL + 3 * MIN).estimados == ()


def test_un_estimado_nuevo_reemplaza_al_del_mismo_estado(e):
    e.locales.guardar(e.estimado("100"), AL)
    e.locales.guardar(e.estimado("70", Condicion.USED), AL)
    e.locales.guardar(e.estimado("120"), AL + MIN)
    estimados = e.capturas(AL + MIN).estimados
    assert {(x.condicion.codigo, x.precio.texto) for x in estimados} == {
        ("new", "$120.00"),
        ("used", "$70.00"),
    }


def test_corregir_un_anuncio_y_un_doble_clic(e):
    a = e.anuncio("80")
    for _ in range(2):
        e.locales.guardar(a, AL)
    assert len(e.capturas().comparables) == 1
    b = e.anuncio("75")
    for _ in range(2):
        e.locales.guardar(b, AL, corrige=a.id)
    assert [x.id for x in e.capturas().comparables] == [b.id]
    # Volver atrás en el navegador y cambiar el precio no se pierde en silencio.
    with pytest.raises(YaSeUso):
        e.locales.guardar(dataclasses.replace(b, precio=D(70)), AL)
    # Corregir algo que ya no está no guarda nada.
    with pytest.raises(NoEsta):
        e.locales.guardar(e.anuncio("60"), AL, corrige=a.id)
    with pytest.raises(NoEsta):
        e.locales.quitar(uuid4(), b.id, "jesus", AL)
    assert [x.id for x in e.capturas().comparables] == [b.id]


def test_dos_anuncios_iguales_son_dos(e):
    for _ in range(2):
        e.locales.guardar(e.anuncio(), AL)
    assert len(e.capturas().comparables) == 2


def test_lo_que_cambia_mientras_se_calcula_sigue_pendiente(e):
    puesto = e.estimado()
    e.locales.guardar(puesto, AL)
    vistos = (
        e.locales.pendientes(AL)
        if isinstance(e.locales, RepositorioLocalesMemoria)
        else e.recalculador._locales.pendientes(AL)
    )
    e.locales.quitar(e.producto, puesto.id, "jesus", AL)
    e.recalculador._locales.marcar(vistos, AL)
    (queda,) = e.recalculador._locales.pendientes(AL)
    assert queda.id == puesto.id and queda.quitado == AL


def test_evaluada_en_ese_instante_espera_a_la_siguiente_vuelta(e):
    evaluada = e.registro().evaluado_en
    e.locales.guardar(e.estimado(), evaluada)
    assert e.recalculador.tick(evaluada) is True
    assert e.capturas(evaluada).por_recalcular is not None
    assert e.recalculador.tick(evaluada + MIN) is False


def test_un_cambio_de_configuracion_despues_usa_los_precios_puestos(e):
    """Aunque el precio no moviera el resultado, queda en los datos de la oferta."""
    e.locales.guardar(e.anuncio("80"), AL)  # sin estimado no abre el canal
    e.recalculador.tick(AL + MIN)
    assert len(e.registro(AL + MIN).entrada.comparables) == 1


def test_sin_permiso_no_guarda():
    tablero = Tablero()
    for locales in (
        RepositorioLocalesPostgres(None),
        RepositorioLocalesMemoria(tablero.repo, puede_guardar=False),
    ):
        assert not locales.puede_guardar
        with pytest.raises(NoSePuedeGuardar):
            locales.guardar(Entorno(tablero, locales, None, None).estimado(), AL)


# --- MIG-0018 --------------------------------------------------------------------------------


def _migracion():
    raiz = Path(__file__).resolve().parent.parent
    ruta = raiz / "migrations" / "versions" / "0018_precios_locales.py"
    spec = util.spec_from_file_location("m0018", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_0018_crea_lo_mismo_que_el_modelo_y_da_a_cada_rol_solo_lo_suyo():
    modulo = _migracion()
    sql = tm._sql(command.upgrade, f"{modulo.down_revision}:{modulo.revision}")
    generadas = tm._create_tables(sql)
    assert set(generadas) == set(tablas.TABLAS) == set(modulo.TABLAS)
    dialecto = postgresql.dialect()
    sentencias = tm._sentencias(sql)
    for tabla in tablas.metadata.sorted_tables:
        _, esperado = tm._cuerpo(str(CreateTable(tabla).compile(dialect=dialecto)))
        assert generadas[tabla.name] == esperado
        for indice in tabla.indexes:
            assert str(CreateIndex(indice).compile(dialect=dialecto)) in sentencias
    assert modulo.CONDICIONES == tuple(c.value for c in Condicion)
    assert modulo.MONEDAS == tuple(m.value for m in Moneda)
    assert [x for x in sentencias if x.startswith("GRANT ")] == [
        "GRANT SELECT, INSERT, UPDATE (removed_at, removed_by, recalculated_at) ON local_price"
        " TO oip_config",
        "GRANT SELECT (id), INSERT, DELETE ON local_estimate, local_comparable TO oip_config",
        "GRANT SELECT, UPDATE (recalculated_at) ON local_price TO oip_ingesta",
        "GRANT SELECT ON local_price TO oip_lector",
    ]
    assert not [x for x in sentencias if x.startswith(("ALTER", "DROP", "DELETE"))]


@pytest.mark.integracion
def test_0018_baja_y_vuelve_a_subir_y_los_precios_se_quedan(pg):
    repo = RepositorioPostgres(pg)
    e = Entorno(
        Tablero(repo=repo, cambios=RepositorioCambiosPostgres(pg, pg)),
        RepositorioLocalesPostgres(pg),
        None,
        None,
    )
    e.locales.guardar(e.estimado(), AL)
    t06._alembic(pg, "downgrade", _migracion().down_revision)
    assert "local_price" not in inspect(pg).get_table_names()
    with pg.connect() as c:
        permisos = text(
            "SELECT has_table_privilege('oip_config', 'local_estimate', 'INSERT, DELETE')"
            " OR has_any_column_privilege('oip_config', 'local_comparable', 'SELECT')"
        )
        assert c.execute(permisos).scalar_one() is False
    t06._alembic(pg, "upgrade", "head")
    guardados = repo.capturas(TipoRegistro.LOCAL_ESTIMATE, instante=AL, id_producto=e.producto)
    assert [g.captura.price for g in guardados] == [D(100)]


@pytest.mark.integracion
@pytest.mark.parametrize(
    ("rol", "orden"),
    [
        ("oip_config", "UPDATE local_price SET price = 1"),
        ("oip_config", "DELETE FROM local_price"),
        ("oip_config", "SELECT price FROM local_estimate"),
        ("oip_config", "UPDATE local_comparable SET sold = true"),
        ("oip_ingesta", "UPDATE local_price SET removed_by = 'x'"),
        ("oip_ingesta", "DELETE FROM local_estimate"),
        ("oip_lector", "UPDATE local_price SET recalculated_at = now()"),
    ],
)
def test_ningun_rol_puede_mas_de_lo_suyo(pg, rol, orden):
    motor = con_rol(pg, rol)
    with pytest.raises(DBAPIError, match="permission denied"), motor.begin() as c:
        c.execute(text(orden))
    motor.dispose()


# --- Las pantallas ---------------------------------------------------------------------------


class Sitio:
    def __init__(self, directorio, *, puede_guardar=True, entrar=True, ofertas=OFERTAS) -> None:
        self.ahora = AL
        self.tablero = Tablero(ofertas=ofertas)
        repo = self.tablero.repo
        self.token, linea = generar_token("lector")
        secretos_en(directorio, (linea_usuario("jesus", CLAVE), self.token, linea))
        ajustes = AjustesWeb.desde_entorno(ENTORNO)

        def reloj() -> dt.datetime:
            return self.ahora

        self.locales = RepositorioLocalesMemoria(repo, puede_guardar=puede_guardar)
        self.consultas = ConsultasLecturaMemoria(
            repo, configuracion_v4(), ZONA, locales=self.locales
        )
        self.recalculador = RecalculadorLocal(repo, self.locales)
        app = crear_app(
            self.consultas,
            ajustes,
            Acceso.desde_archivos(directorio, ajustes, reloj),
            reloj,
            zona=ZONA,
            configurador=Configurador(self.tablero.cambios),
            locales=self.locales,
        )
        self.cliente = TestClient(app, follow_redirects=False)
        if entrar:
            r = self.cliente.post("/entrar", data={"usuario": "jesus", "contrasena": CLAVE})
            assert r.status_code == 303

    def oferta(self, modelo="T-79E"):
        return self.tablero.registros(self.ahora)[modelo]

    def ruta(self, modelo="T-79E") -> str:
        return f"/articulos/{self.oferta(modelo).id_producto}/venta-local"

    def abrir(self, ruta: str, estado: int = 200) -> str:
        r = self.cliente.get(ruta)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:300])
        return html.unescape(r.text)

    def llenar(self, ruta: str, accion: str | None = None, **cambios) -> dict[str, list[str]]:
        r = self.cliente.get(ruta)
        formulario = dict(Pagina(r.text).formularios[accion or ruta.partition("?")[0]])
        for nombre, valor in cambios.items():
            if nombre != "vendido":  # sin marcar, el navegador no lo manda
                assert nombre in formulario, nombre
            formulario[nombre] = [valor]
        return formulario

    def enviar(self, ruta: str, formulario, estado: int = 303):
        tipo = {"Content-Type": "application/x-www-form-urlencoded"}
        r = self.cliente.post(ruta, data=formulario, headers=tipo)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:300])
        return r

    def capturas(self):
        return self.consultas.capturas(self.oferta().id_producto, self.ahora)


@pytest.fixture
def sitio(tmp_path):
    return Sitio(tmp_path)


def test_de_la_oferta_a_la_ganancia_local_sin_un_solo_comando(sitio):
    ruta = sitio.ruta()
    detalle = sitio.abrir(f"/evaluaciones/{sitio.oferta().id}")
    assert detalle.count(f'href="{ruta}"') == 2  # el botón y el motivo que lo pide
    assert "Poner en cuánto se vende cerca" in detalle
    assert f'href="{ruta}"' in sitio.abrir(ruta.removesuffix("/venta-local"))
    pagina = sitio.abrir(ruta)
    assert activa(pagina) == "Artículos" and "Sin anuncios todavía" in pagina
    f = sitio.llenar(ruta)
    assert (f["precio"], f["condicion"]) == ([""], ["new"])
    assert sitio.enviar(ruta, f | {"precio": ["100"]}).headers["location"] == ruta
    pagina = sitio.abrir(ruta)
    assert "se vuelven a calcular en menos de un minuto" in pagina
    assert "Vendiéndolo en $90.00, ya con el regateo, ganas" in pagina
    assert sitio.llenar(ruta)["precio"] == ["100.00"]
    # oip-ingesta hace lo suyo y la banda lo dice sola.
    assert "menos de un minuto" in sitio.abrir(f"{ruta}/avance")
    sitio.ahora += MIN
    sitio.recalculador.tick(sitio.ahora)
    listo = sitio.abrir(f"{ruta}/avance")
    assert "ya usan estos precios" in listo and "hx-get" not in listo
    assert 'id="avance"' not in sitio.abrir(ruta)
    nueva = sitio.abrir(f"/evaluaciones/{sitio.oferta().id}")
    assert "o precios de venta local" in nueva and "$90.00" in nueva


def test_la_vista_previa_es_lo_que_despues_calcula_ingesta(sitio):
    ruta = sitio.ruta()
    f = sitio.llenar(ruta)
    vacia = html.unescape(sitio.enviar(f"{ruta}/vista-previa", f, 200).text)
    assert "Escribe en cuánto lo venderías para ver" in vacia and "ajuste-error" not in vacia
    f["precio"] = ["95"]
    previa = html.unescape(sitio.enviar(f"{ruta}/vista-previa", f, 200).text)
    assert sitio.capturas().estimados == ()  # solo es una vista previa
    sitio.enviar(ruta, f)
    sitio.ahora += MIN
    sitio.recalculador.tick(sitio.ahora)
    r = sitio.oferta()
    local = next(c for c in r.canales if c.canal is Canal.LOCAL)
    assert f"Vendiéndolo en {Monto.de(local.precio_venta).texto}" in previa
    assert f"{Monto.de(local.margen_ajustado).texto} por pieza" in previa
    # Dice también lo que todavía le falta para recomendarse.
    assert Motivo.SIN_HISTORIAL_SUFICIENTE in r.motivos
    assert "Todavía no se recomienda: faltan lecturas de su precio" in previa
    f["precio"] = ["abc"]
    assert "ajuste-error" in sitio.enviar(f"{ruta}/vista-previa", f, 200).text


def test_un_precio_bajo_avisa_que_se_pierde(sitio):
    ruta = sitio.ruta()
    f = sitio.llenar(ruta, precio="20")
    previa = sitio.enviar(f"{ruta}/vista-previa", f, 200).text
    assert "pierdes $" in previa and "es-peligro" in previa


def test_un_precio_de_otro_estado_dice_que_no_cambia_la_oferta(sitio):
    ruta = sitio.ruta()
    f = sitio.llenar(ruta, precio="50", condicion="used")
    previa = sitio.enviar(f"{ruta}/vista-previa", f, 200).text
    assert "es de uno usado y la oferta es de uno nuevo" in previa


def test_agregar_corregir_y_quitar_un_anuncio(sitio):
    ruta = sitio.ruta()
    sitio.enviar(ruta, sitio.llenar(ruta, precio="100"))
    f = sitio.llenar(f"{ruta}/anuncio")
    assert (f["fecha"], f["moneda"], f["cambio"]) == (["2026-12-18"], ["USD"], [""])
    f |= {"precio": ["1295"], "moneda": ["MXN"], "cambio": ["18.50"], "ciudad": ["tijuana"]}
    previa = html.unescape(sitio.enviar(f"{ruta}/anuncio/vista-previa", f, 200).text)
    assert "Cuenta el anuncio más barato, $70.00" in previa and "Vendiéndolo en $63.00" in previa
    sitio.enviar(f"{ruta}/anuncio", f)
    pagina = sitio.abrir(ruta)
    assert "$1,295.00 MXN" in pagina and "Tijuana" in pagina
    # El tipo de cambio ya no hay que volver a escribirlo.
    assert sitio.llenar(f"{ruta}/anuncio")["cambio"] == ["18.50"]
    (a,) = sitio.capturas().comparables
    f = sitio.llenar(f"{ruta}/anuncio?corrige={a.id}")
    assert (f["precio"], f["ciudad"], f["corrige"]) == (["1295.00"], ["tijuana"], [str(a.id)])
    sitio.enviar(f"{ruta}/anuncio", f | {"precio": ["1480"], "vendido": ["si"]})
    (a,) = sitio.capturas().comparables
    assert (a.precio_usd.texto, a.vendido) == ("$80.00", True)
    quitar = {"precio": str(a.id)}
    sitio.enviar(f"{ruta}/quitar", quitar)
    sitio.enviar(f"{ruta}/quitar", quitar, 409)
    assert sitio.capturas().comparables == ()


def test_lo_mal_escrito_se_queda_en_la_pagina_con_su_error(sitio):
    ruta = sitio.ruta()
    r = sitio.enviar(ruta, sitio.llenar(ruta, precio="mucho"), 422)
    assert Pagina(r.text).formularios[ruta]["precio"] == ["mucho"]
    f = sitio.llenar(f"{ruta}/anuncio", precio="80", moneda="MXN")
    r = sitio.enviar(f"{ruta}/anuncio", f, 422)
    assert "cuántos pesos vale un dólar" in r.text and "Elige la ciudad." in r.text
    vuelta = Pagina(r.text).formularios[f"{ruta}/anuncio"]
    assert vuelta["precio"] == ["80"] and vuelta["ficha"] == f["ficha"]
    assert sitio.capturas().comparables == ()


def test_si_nadie_recalcula_lo_dice(sitio):
    ruta = sitio.ruta()
    sitio.enviar(ruta, sitio.llenar(ruta, precio="100"))
    sitio.ahora += 6 * MIN
    assert "Revisa que oip-ingesta esté encendido" in sitio.abrir(f"{ruta}/avance")


def test_volver_atras_y_cambiar_el_precio_no_se_pierde_en_silencio(sitio):
    ruta = sitio.ruta()
    f = sitio.llenar(ruta, precio="100")
    sitio.enviar(ruta, f)
    sitio.enviar(ruta, f)  # el doble clic
    r = sitio.enviar(ruta, f | {"precio": ["110"]}, 409)
    assert "Ábrela de nuevo" in html.unescape(r.text)


def test_lo_cargado_por_archivo_se_ve_pero_no_se_quita(tmp_path):
    lineas = [
        {
            "recordType": "local_estimate",
            "brand": "MarcaT",
            "model": "T-79E",
            "price": "88.00",
            "date": "2026-12-15",
        }
    ]
    sitio = Sitio(tmp_path, ofertas=(*OFERTAS, lineas))
    ruta = sitio.ruta()
    assert "Cargado por archivo" in sitio.abrir(ruta)
    (x,) = sitio.capturas().estimados
    assert not x.del_tablero
    sitio.enviar(f"{ruta}/quitar", {"precio": str(x.id)}, 409)
    # El que se pone hoy es más reciente: es el que cuenta.
    sitio.enviar(ruta, sitio.llenar(ruta, precio="100"))
    assert "Vendiéndolo en $90.00" in sitio.abrir(ruta)


def test_un_token_lee_pero_no_guarda(tmp_path):
    sitio = Sitio(tmp_path, entrar=False)
    cabecera = {"Authorization": f"Bearer {sitio.token}"}
    datos = {"ficha": str(uuid4()), "precio": "9", "condicion": "new"}
    r = sitio.cliente.post(sitio.ruta(), data=datos, headers=cabecera)
    assert r.status_code == 403 and sitio.capturas().estimados == ()


def test_sin_permiso_de_guardar_se_ve_pero_no_se_llena(tmp_path):
    sitio = Sitio(tmp_path, puede_guardar=False)
    pagina = sitio.abrir(sitio.ruta())
    assert "falta activar el permiso" in pagina and "Guardar precio" not in pagina
    sitio.enviar(sitio.ruta(), {"ficha": str(uuid4()), "precio": "9", "condicion": "new"}, 403)


def test_lo_que_no_existe_da_una_pagina_de_error(sitio):
    for ruta in (f"/articulos/{uuid4()}/venta-local", "/articulos/x/venta-local"):
        assert sitio.cliente.get(ruta).status_code in (400, 404)
    sitio.abrir(f"{sitio.ruta()}/anuncio?corrige={uuid4()}", 404)
