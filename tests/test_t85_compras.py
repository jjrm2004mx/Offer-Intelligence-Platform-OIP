"""T85: compras y ventas registradas en el tablero (CMP-101 a CMP-104; CTR-38; DEC-370; MIG-0016).

Las cuentas, lo escrito, el repositorio (en memoria y en PostgreSQL **como** ``oip_config``), la
lectura, la migración y las pantallas, llenadas como lo haría el navegador (``Pagina`` de T79).
Todo sintético: ningún comercio se consulta (DEC-194).
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import io
from concurrent.futures import ThreadPoolExecutor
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

import lectura_datos
import test_migraciones as tm
import test_t06_tester as t06
from configurable_datos import con_rol
from lectura_datos import AL, B1, B2, B7
from oip.catalogos import Canal
from oip.configurable.servicio import Configurador
from oip.persistencia.compras import (
    CompraNueva,
    NoAlcanzan,
    NoEsta,
    NoSePuedeRegistrar,
    RepositorioCompras,
    RepositorioComprasMemoria,
    RepositorioComprasPostgres,
    TieneVentas,
    VentaNueva,
    tablas,
)
from oip.persistencia.configurable import RepositorioCambiosMemoria
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from oip.persistencia.repositorios import RepositorioPostgres, crear_motor
from oip.registros.compras import (
    MAX_MONTO,
    Calculado,
    CompraEscrita,
    VentaEscrita,
    comparar,
    por_pieza,
    repartir_costo,
    revisar_compra,
    revisar_venta,
)
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from pantalla import activa, exportar
from test_t42_api import ENTORNO, secretos_en
from test_t79_vistas_configuracion import Pagina

D = Decimal
MIN = dt.timedelta(minutes=1)
HOY = dt.date(2026, 11, 18)  # AL en Tijuana
CLAVE = "clave-sintetica-t85"
ZONA = "America/Tijuana"
COMPRA = CompraEscrita("2", "62.50", "2026-11-10")
VENTA = VentaEscrita("amazon", "1", "119", "33.85", "2026-11-15")


# --- Las cuentas -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("total", "unidades", "ventas"),
    [("100", 3, [1, 1, 1]), ("0.05", 3, [2, 1]), ("99.99", 7, [3, 1, 3]), ("10", 1, [1])],
)
def test_vendido_todo_las_partes_suman_lo_pagado(total, unidades, ventas):
    partes, resto = repartir_costo(D(total), unidades, ventas)
    assert sum(partes) == D(total) and resto == 0
    assert all(p == p.quantize(D("0.01")) for p in partes)


def test_lo_que_no_se_ha_vendido_guarda_su_costo():
    assert repartir_costo(D(100), 3, [1]) == ((D("33.33"),), D("66.67"))
    assert repartir_costo(D(100), 3, []) == ((), D(100))
    for mal in ([4], [2, 2], [0]):
        with pytest.raises(ValueError, match="más piezas"):
            repartir_costo(D(100), 3, mal)
    assert por_pieza(D(100), 3) == D("33.33")


def test_la_comparacion_explica_toda_la_diferencia():
    calculado = Calculado(D("119"), D("33.85"), D("31.25"), D("9.17"), D("44.73"))
    renglones = comparar(2, D("100"), D("60"), D("50.50"), calculado)
    *partes, ganancia = renglones
    assert (ganancia.calculado, ganancia.real) == (D("89.46"), D("89.50"))
    for lado in ("calculado", "real"):
        venta, *restas = [getattr(r, lado) for r in partes]
        assert venta - sum(restas) == getattr(ganancia, lado)
    # Sin el canal calculado no se inventa una comparación.
    solo = comparar(1, D(10), D(4), D(1), None)
    assert [r.calculado for r in solo] == [None] * 4 and solo[-1].real == 5


# --- Lo escrito ------------------------------------------------------------------------------


def test_lo_bien_escrito_se_entiende():
    r = revisar_compra(CompraEscrita("2", "$1,062.50", "2026-11-18"), HOY)
    assert r.errores == {}
    assert dict(r.valores) == {"unidades": 2, "total": D("1062.50"), "fecha": HOY}
    v = revisar_venta(dataclasses.replace(VENTA, gastos="0"), 1, dt.date(2026, 11, 15), HOY)
    assert v.errores == {} and v.valores["gastos"] == 0 and v.valores["canal"] is Canal.AMAZON


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        *(("unidades", x) for x in ("", "0", "-1", "1.5", "10000", "²", "dos")),
        *(("total", x) for x in ("", "0", "-5", "1.234", "1,06", "1e3", "NaN", "٣", "1000000")),
        ("total", "0.01"),  # ni un centavo por pieza
        *(("fecha", x) for x in ("", "2026-11-19", "2026-02-30", "18/11/2026", "20261118")),
    ],
)
def test_compra_cada_campo_mal_tiene_su_error(campo, valor):
    r = revisar_compra(dataclasses.replace(COMPRA, **{campo: valor}), HOY)
    if (campo, valor) == ("total", "0.01"):
        r = revisar_compra(CompraEscrita("9", "0.01", "2026-11-10"), HOY)
    assert set(r.errores) == {campo} and campo not in r.valores


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("canal", ""),
        ("canal", "ebay"),
        ("unidades", "3"),
        ("precio", "0"),
        ("precio", ""),
        ("gastos", ""),
        ("gastos", "-1"),
        ("fecha", "2026-11-09"),
        ("fecha", "2026-11-19"),
    ],
)
def test_venta_cada_campo_mal_tiene_su_error(campo, valor):
    escrita = dataclasses.replace(VENTA, **{campo: valor})
    r = revisar_venta(escrita, 2, dt.date(2026, 11, 10), HOY)
    assert set(r.errores) == {campo} and campo not in r.valores


# --- Guardar y leer --------------------------------------------------------------------------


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
    compras: RepositorioCompras
    consultas: object
    id_config: int

    def comprar(self, evaluacion=B1, unidades=3, total="93.75", dia=9, ahora=AL, **k) -> UUID:
        nueva = CompraNueva(
            uuid4(), evaluacion, unidades, D(total), dt.date(2026, 11, dia), "jesus"
        )
        self.compras.comprar(nueva, ahora, **k)
        return nueva.id

    def venta(self, compra, unidades=1, precio="129", gastos="31.40", canal=Canal.AMAZON, dia=13):
        fecha = dt.date(2026, 11, dia)
        return VentaNueva(
            uuid4(),
            compra,
            canal,
            unidades,
            D(precio),
            D(gastos),
            fecha,
            "jesus",
            self.id_config,
        )

    def vender(self, compra, *, ahora=AL, corrige=None, **k) -> UUID:
        nueva = self.venta(compra, **k)
        self.compras.vender(nueva, ahora, corrige=corrige)
        return nueva.id

    def reales(self, al=AL) -> set[UUID]:
        """Los resultados reales que ve el motor (TAB-09)."""
        return {r.id for r in self.consultas.resultados_reales(al)}


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def e(request):
    """Los datos de T38; en PostgreSQL escribe ``oip_config`` y lee ``oip_lector``."""
    if request.param == "memoria":
        datos = lectura_datos.sembrar()
        compras = RepositorioComprasMemoria(datos.repo)
        consultas = ConsultasLecturaMemoria(datos.repo, datos.config, ZONA, compras=compras)
        yield Entorno(compras, consultas, datos.repo.version_configuracion_activa(AL).id)
        return
    pg = request.getfixturevalue("pg")
    repo = RepositorioPostgres(pg)
    datos = lectura_datos.sembrar(repo)
    escritor, lector = con_rol(pg, "oip_config"), con_rol(pg, "oip_lector")
    consultas = ConsultasLecturaPostgres(lector, datos.config, ZONA)
    yield Entorno(
        RepositorioComprasPostgres(escritor), consultas, repo.version_configuracion_activa(AL).id
    )
    escritor.dispose()
    lector.dispose()


def test_la_ganancia_real_contra_la_calculada(e):
    assert isinstance(e.compras, RepositorioCompras) and e.compras.puede_guardar
    antes = e.reales()
    compra = e.comprar()
    v1 = e.vender(compra)
    v2 = e.vender(compra, canal=Canal.LOCAL, precio="60", gastos="12", dia=16)
    d = e.consultas.compras(AL)
    (c,) = d.compras
    assert (c.id, c.producto, c.quedan, c.por_pieza.texto) == (compra, "MarcaT T-38A", 1, "$31.25")
    assert [(v.id, v.dias) for v in c.ventas] == [(v1, 4), (v2, 7)]
    amazon, local = c.ventas
    calculado = c.oferta.amazon.margen_ajustado.valor
    assert amazon.ganancia.valor == D("66.35")  # 129 − 31.25 − 31.40
    assert amazon.calculada.valor == calculado
    assert amazon.diferencia.valor == D("66.35") - calculado
    assert (amazon.canal_distinto, local.canal_distinto) == (False, True)
    assert local.ganancia.valor == D("16.75") and local.diferencia.valor < 0
    assert (d.sin_vender, d.invertido.valor, d.ventas) == (1, D("31.25"), 2)
    assert (d.ganancia.valor, d.comparables, d.cumplieron) == (D("83.10"), 2, 1)
    assert d.diferencia.valor == d.ganancia.valor - d.calculada.valor
    # Lo calculado se explica: los renglones cuadran con la ganancia.
    for v in c.ventas:
        venta, *restas, ganancia = [r.calculado.valor for r in v.renglones]
        assert abs(venta - sum(restas) - ganancia) <= D("0.02")
    # El motor las recibe como resultados reales, con el mismo id.
    assert e.reales() == antes | {v1, v2}


def test_un_doble_clic_guarda_una_vez(e):
    nueva = CompraNueva(uuid4(), B1, 1, D("31"), dt.date(2026, 11, 9), "jesus")
    for _ in range(2):
        e.compras.comprar(nueva, AL)
    venta = e.venta(nueva.id)
    for _ in range(2):
        e.compras.vender(venta, AL)
    (c,) = e.consultas.compras(AL).compras
    assert (c.quedan, len(c.ventas)) == (0, 1)


def test_dos_ventas_iguales_el_mismo_dia_son_dos(e):
    compra = e.comprar()
    ids = {e.vender(compra), e.vender(compra)}
    assert ids <= e.reales() and len(e.consultas.compras(AL).compras[0].ventas) == 2


def test_no_se_vende_mas_de_lo_comprado(e):
    compra = e.comprar(unidades=2)
    e.vender(compra)
    antes = e.reales()
    with pytest.raises(NoAlcanzan):
        e.vender(compra, unidades=2)
    assert e.reales() == antes


def test_quitar_una_venta_la_saca_tambien_del_motor(e):
    compra = e.comprar()
    antes = e.reales()
    venta = e.vender(compra)
    with pytest.raises(TieneVentas):
        e.compras.quitar_compra(compra, "jesus", AL)
    with pytest.raises(NoEsta):  # la venta no es de otra compra
        e.compras.quitar_venta(uuid4(), venta, "jesus", AL)
    e.compras.quitar_venta(compra, venta, "jesus", AL)
    assert e.reales() == antes and e.consultas.compras(AL).compras[0].quedan == 3
    with pytest.raises(NoEsta):
        e.compras.quitar_venta(compra, venta, "jesus", AL)
    e.compras.quitar_compra(compra, "jesus", AL)
    assert e.consultas.compras(AL).compras == ()
    with pytest.raises(NoEsta):
        e.vender(compra)


def test_corregir_reemplaza_y_si_falla_no_cambia_nada(e):
    compra = e.comprar(unidades=2)
    v1, v2 = e.vender(compra), e.vender(compra)
    # Las piezas de la que se corrige vuelven: no hace falta quitarla antes.
    v3 = e.vender(compra, corrige=v1, precio="99")
    assert {v.id for v in e.consultas.compras(AL).compras[0].ventas} == {v2, v3}
    assert v1 not in e.reales() and v3 in e.reales()
    with pytest.raises(NoAlcanzan):
        e.vender(compra, corrige=v3, unidades=2)
    assert {v.id for v in e.consultas.compras(AL).compras[0].ventas} == {v2, v3}
    assert v3 in e.reales()
    with pytest.raises(TieneVentas):
        e.comprar(corrige=compra)
    otra = e.comprar(B2, unidades=1, total="60")
    nueva = e.comprar(B2, unidades=1, total="61", corrige=otra)
    assert {c.id for c in e.consultas.compras(AL).compras} == {compra, nueva}


def test_lo_registrado_o_quitado_despues_no_se_ve_antes(e):
    compra = e.comprar(ahora=AL + MIN)
    assert e.consultas.compras(AL).compras == ()
    e.compras.quitar_compra(compra, "jesus", AL + 2 * MIN)
    assert len(e.consultas.compras(AL + MIN).compras) == 1
    assert e.consultas.compras(AL + 2 * MIN).compras == ()


def test_la_oferta_se_lee_por_su_id(e):
    oferta = e.consultas.oferta(B2, AL)
    assert (oferta.id, oferta.producto) == (B2, "MarcaT T-38B") and oferta.costo_compra.valor > 0
    assert e.consultas.oferta(uuid4(), AL) is None


def test_un_canal_que_oip_no_calculo_no_se_compara(e):
    oferta = e.consultas.oferta(B7, AL)
    assert oferta.amazon is None or oferta.amazon.margen_ajustado is None
    e.vender(e.comprar(B7, unidades=1, total="20"), precio="50", gastos="0")
    d = e.consultas.compras(AL)
    (venta,) = d.compras[0].ventas
    assert venta.ganancia.valor == 30 and venta.calculada is None and venta.diferencia is None
    assert (d.ventas, d.comparables, d.cumplieron) == (1, 0, 0)


def test_sin_permiso_no_guarda():
    datos = lectura_datos.sembrar()
    for compras in (
        RepositorioComprasPostgres(None),
        RepositorioComprasMemoria(datos.repo, puede_guardar=False),
    ):
        assert not compras.puede_guardar
        with pytest.raises(NoSePuedeRegistrar):
            Entorno(compras, None, 1).comprar()


@pytest.mark.integracion
def test_a_la_vez_no_se_vende_de_mas(pg):
    repo = RepositorioPostgres(pg)
    lectura_datos.sembrar(repo)
    motor = con_rol(pg, "oip_config")
    e = Entorno(RepositorioComprasPostgres(motor), None, repo.version_configuracion_activa(AL).id)
    compra = e.comprar(unidades=2)

    def vender(_) -> bool:
        try:
            e.vender(compra)
        except NoAlcanzan:
            return False
        return True

    with ThreadPoolExecutor(6) as hilos:
        assert sum(hilos.map(vender, range(6))) == 2
    motor.dispose()


# --- MIG-0016 --------------------------------------------------------------------------------


def _migracion():
    ruta = Path(__file__).resolve().parent.parent / "migrations" / "versions" / "0016_compras.py"
    spec = util.spec_from_file_location("m0016", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_0016_crea_lo_mismo_que_el_modelo_y_da_a_cada_rol_solo_lo_suyo():
    sql = tm._sql(command.upgrade, "0015_descubiertos_comercios:0016_compras")
    generadas = tm._create_tables(sql)
    assert set(generadas) == set(tablas.TABLAS) == set(_migracion().TABLAS)
    dialecto = postgresql.dialect()
    sentencias = tm._sentencias(sql)
    for tabla in tablas.metadata.sorted_tables:
        _, esperado = tm._cuerpo(str(CreateTable(tabla).compile(dialect=dialecto)))
        assert generadas[tabla.name] == esperado
        for indice in tabla.indexes:
            assert str(CreateIndex(indice).compile(dialect=dialecto)) in sentencias
    assert set(_migracion().CANALES) == {c.value for c in Canal}
    assert [x for x in sentencias if x.startswith("GRANT ")] == [
        "GRANT SELECT, INSERT, UPDATE (removed_at, removed_by) ON purchase, purchase_sale"
        " TO oip_config",
        "GRANT SELECT (id), INSERT, DELETE ON opportunity_outcome TO oip_config",
        "GRANT SELECT ON purchase, purchase_sale TO oip_lector",
    ]
    assert not [x for x in sentencias if x.startswith(("ALTER", "DROP", "DELETE"))]


@pytest.mark.integracion
def test_0016_baja_y_vuelve_a_subir_y_los_resultados_reales_se_quedan(pg):
    repo = RepositorioPostgres(pg)
    datos = lectura_datos.sembrar(repo)
    motor = con_rol(pg, "oip_config")
    e = Entorno(RepositorioComprasPostgres(motor), None, repo.version_configuracion_activa(AL).id)
    venta = e.vender(e.comprar())
    motor.dispose()
    t06._alembic(pg, "downgrade", "0015_descubiertos_comercios")
    assert not set(tablas.TABLAS) & set(inspect(pg).get_table_names())
    with pg.connect() as c:
        permisos = text(
            "SELECT has_table_privilege('oip_config', 'opportunity_outcome', 'INSERT, DELETE')"
            " OR has_any_column_privilege('oip_config', 'opportunity_outcome', 'SELECT')"
        )
        assert c.execute(permisos).scalar_one() is False
    t06._alembic(pg, "upgrade", "head")
    consultas = ConsultasLecturaPostgres(pg, datos.config, ZONA)
    assert consultas.compras(AL).compras == ()
    assert venta in {r.id for r in consultas.resultados_reales(AL)}


@pytest.mark.integracion
@pytest.mark.parametrize(
    ("rol", "orden"),
    [
        ("oip_config", "UPDATE purchase SET total_paid = 1"),
        ("oip_config", "DELETE FROM purchase_sale"),
        ("oip_config", "SELECT sale_price FROM opportunity_outcome"),
        ("oip_config", "UPDATE opportunity_outcome SET units = 1"),
        ("oip_lector", "DELETE FROM purchase"),
        ("oip_ingesta", "SELECT * FROM purchase"),
    ],
)
def test_ningun_rol_puede_mas_de_lo_suyo(pg, rol, orden):
    motor = con_rol(pg, rol)
    with pytest.raises(DBAPIError, match="permission denied"), motor.begin() as c:
        c.execute(text(orden))
    motor.dispose()


# --- Las pantallas ---------------------------------------------------------------------------


class Sitio:
    def __init__(self, directorio, *, puede_guardar=True, entrar=True) -> None:
        self.ahora = AL
        datos = lectura_datos.sembrar()
        self.token, linea = generar_token("lector")
        secretos_en(directorio, (linea_usuario("jesus", CLAVE), self.token, linea))
        ajustes = AjustesWeb.desde_entorno(ENTORNO)

        def reloj() -> dt.datetime:
            return self.ahora

        self.compras = RepositorioComprasMemoria(datos.repo, puede_guardar=puede_guardar)
        self.consultas = ConsultasLecturaMemoria(
            datos.repo, datos.config, ZONA, compras=self.compras
        )
        app = crear_app(
            self.consultas,
            ajustes,
            Acceso.desde_archivos(directorio, ajustes, reloj),
            reloj,
            zona=ZONA,
            configurador=Configurador(RepositorioCambiosMemoria(datos.repo)),
            compras=self.compras,
        )
        self.cliente = TestClient(app, follow_redirects=False)
        if entrar:
            r = self.cliente.post("/entrar", data={"usuario": "jesus", "contrasena": CLAVE})
            assert r.status_code == 303

    def abrir(self, ruta: str, estado: int = 200) -> str:
        r = self.cliente.get(ruta)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:300])
        return r.text

    def llenar(self, ruta: str, accion: str, **cambios) -> dict[str, list[str]]:
        formulario = dict(Pagina(self.abrir(ruta)).formularios[accion])
        for nombre, valor in cambios.items():
            if nombre != "canal":  # sin nada marcado el navegador no lo manda
                assert nombre in formulario, nombre
            formulario[nombre] = [valor]
        return formulario

    def enviar(self, ruta: str, formulario, estado: int = 303):
        # Un formulario sin campos también lleva su tipo, como lo manda el navegador.
        tipo = {"Content-Type": "application/x-www-form-urlencoded"}
        r = self.cliente.post(ruta, data=formulario, headers=tipo)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:300])
        return r

    def comprar(self, de=B1, **cambios) -> str:
        campos = {"unidades": "2", "total": "62.50", "fecha": "2026-11-10", **cambios}
        f = self.llenar(f"/compras/nueva?de={de}", "/compras/nueva", **campos)
        return self.enviar("/compras/nueva", f).headers["location"]

    def vender(self, compra: str, **cambios):
        campos = {"canal": "amazon", "precio": "129", "gastos": "31.40", **cambios}
        return self.enviar(f"{compra}/venta", self.llenar(compra, f"{compra}/venta", **campos))

    def leida(self):
        return self.consultas.compras(self.ahora)


@pytest.fixture
def sitio(tmp_path):
    return Sitio(tmp_path)


def test_de_la_oferta_a_la_ganancia_sin_un_solo_comando(sitio):
    assert f'href="/compras/nueva?de={B1}"' in sitio.abrir(f"/evaluaciones/{B1}")
    vacia = sitio.abrir("/compras")
    assert "Sin compras registradas todavía" in vacia and activa(vacia) == "Compras"
    # La fecha viene puesta: hoy, en la zona de Jesús.
    f = sitio.llenar(f"/compras/nueva?de={B1}", "/compras/nueva")
    assert (f["fecha"], f["unidades"], f["total"]) == (["2026-11-18"], ["1"], [""])
    compra = sitio.comprar()
    pagina = sitio.abrir(compra)
    assert "Por vender: 2 de 2" in pagina and "vender en $119.00" in pagina
    # El canal que OIP recomendó ya viene marcado.
    assert sitio.llenar(compra, f"{compra}/venta")["canal"] == ["amazon"]
    assert sitio.vender(compra).headers["location"] == compra
    pagina = sitio.abrir(compra)
    for texto in ("Por vender: 1 de 2", "+$66.35", "+$21.62", "Reserva por devoluciones"):
        assert texto in pagina, texto
    lista = sitio.abrir("/compras")
    assert "+$66.35" in lista and "1 de 1 dejaron lo calculado o más" in lista
    assert "$66.35" in sitio.abrir("/") and "1 pieza sin vender" in sitio.abrir("/")


def test_buscar_lo_que_compre(sitio):
    todas = sitio.abrir("/compras/nueva")
    assert f"/compras/nueva?de={B1}" in todas and f"/compras/nueva?de={B2}" in todas
    una = sitio.abrir("/compras/nueva?q=t-38b+TALADRO")
    assert f"de={B2}" in una and f"de={B1}" not in una
    assert "No hay ofertas con eso" in sitio.abrir("/compras/nueva?q=refrigerador")


def test_la_vista_previa_hace_la_cuenta_y_no_reclama_lo_vacio(sitio):
    ruta = "/compras/nueva/vista-previa"
    f = sitio.llenar(f"/compras/nueva?de={B1}", "/compras/nueva")
    vacio = sitio.enviar(ruta, f, 200).text
    assert "ajuste-error" not in vacio
    f |= {"unidades": ["3"], "total": ["100"]}
    listo = sitio.enviar(ruta, f, 200).text
    assert "$33.33" in listo and "$2.08 más de lo que OIP calculó por pieza" in listo
    assert "ajuste-error" in sitio.enviar(ruta, f | {"total": ["abc"]}, 200).text
    compra = sitio.comprar()
    f = sitio.llenar(compra, f"{compra}/venta", precio="50", gastos="33.85")
    previa = sitio.enviar(f"{compra}/venta/vista-previa", f, 200).text
    assert "Pierdes $15.10." in previa and "menos de lo que OIP calculó" in previa
    assert sitio.leida().ventas == 0  # solo es una vista previa


def test_lo_mal_escrito_se_queda_en_la_pagina_con_su_error(sitio):
    f = sitio.llenar(f"/compras/nueva?de={B1}", "/compras/nueva", total="mucho", unidades="4")
    r = sitio.enviar("/compras/nueva", f, 422)
    vuelta = Pagina(r.text).formularios["/compras/nueva"]
    assert vuelta["total"] == ["mucho"] and vuelta["ficha"] == f["ficha"]
    assert "por ejemplo 31.54" in r.text and sitio.leida().compras == ()
    compra = sitio.comprar()
    f = sitio.llenar(compra, f"{compra}/venta", unidades="3", precio="10", gastos="")
    r = sitio.enviar(f"{compra}/venta", f, 422)
    assert "Solo quedan 2 sin vender." in r.text and "escribe 0" in r.text


def test_enviar_dos_veces_el_mismo_formulario(sitio):
    f = sitio.llenar(f"/compras/nueva?de={B1}", "/compras/nueva", total="31")
    a, b = (sitio.enviar("/compras/nueva", f).headers["location"] for _ in range(2))
    assert a == b
    f = sitio.llenar(a, f"{a}/venta", precio="100", gastos="0")
    for _ in range(2):
        assert sitio.enviar(f"{a}/venta", f).headers["location"] == a
    assert (len(sitio.leida().compras), sitio.leida().ventas) == (1, 1)


def test_corregir_y_quitar(sitio):
    compra = sitio.comprar()
    id_ = compra.rsplit("/", 1)[1]
    f = sitio.llenar(f"/compras/nueva?corrige={id_}", "/compras/nueva")
    assert (f["unidades"], f["total"], f["fecha"]) == (["2"], ["62.50"], ["2026-11-10"])
    compra = sitio.enviar("/compras/nueva", f | {"unidades": ["1"]}).headers["location"]
    sitio.vender(compra)
    # Todo vendido: ya no hay formulario, pero la venta se puede corregir.
    assert f"{compra}/venta" not in Pagina(sitio.abrir(compra)).formularios
    (venta,) = sitio.leida().compras[0].ventas
    f = sitio.llenar(f"{compra}?corrige={venta.id}", f"{compra}/venta")
    assert (f["precio"], f["gastos"], f["unidades"]) == (["129.00"], ["31.40"], ["1"])
    sitio.enviar(f"{compra}/venta", f | {"precio": ["120"]})
    (venta,) = sitio.leida().compras[0].ventas
    assert venta.precio.valor == 120
    # Con ventas, la compra no se corrige ni se quita.
    id_ = compra.rsplit("/", 1)[1]
    assert "Quita primero sus ventas" in sitio.abrir(f"/compras/nueva?corrige={id_}", 409)
    sitio.enviar(f"{compra}/quitar", {}, 409)
    quitar = Pagina(sitio.abrir(compra)).formularios[f"{compra}/quitar-venta"]
    sitio.enviar(f"{compra}/quitar-venta", quitar)
    sitio.enviar(f"{compra}/quitar-venta", quitar, 409)
    assert sitio.enviar(f"{compra}/quitar", {}).headers["location"] == "/compras"
    assert sitio.leida().compras == ()
    sitio.abrir(compra, 404)


def test_las_pestanas_y_el_archivo(sitio):
    vendida = sitio.comprar(unidades="1")
    sitio.vender(vendida)
    abierta = sitio.comprar(B2, unidades="1")
    por_vender = sitio.abrir("/compras?estado=por_vender")
    assert abierta in por_vender and vendida not in por_vender
    listas = sitio.abrir("/compras?estado=vendidas")
    assert vendida in listas and abierta not in listas
    sitio.abrir("/compras?estado=otra", 400)
    href, _ = exportar(sitio.abrir("/compras"))
    archivo = sitio.cliente.get(href)
    filas = list(csv.DictReader(io.StringIO(archivo.text.removeprefix("\ufeff"))))
    assert len(filas) == 2 and {f["Ganancia real"] for f in filas} == {"35.10", ""}


def test_un_token_lee_pero_no_registra(tmp_path):
    sitio = Sitio(tmp_path, entrar=False)
    cabecera = {"Authorization": f"Bearer {sitio.token}"}
    r = sitio.cliente.get("/api/v1/compras", headers=cabecera)
    assert r.status_code == 200 and r.json()["compras"] == []
    datos = {"de": str(B1), "ficha": str(uuid4()), "unidades": "1", "total": "9"}
    r = sitio.cliente.post("/compras/nueva", data=datos, headers=cabecera)
    assert r.status_code == 403 and sitio.leida().compras == ()
    assert sitio.cliente.get("/compras").status_code in (303, 401)


def test_sin_permiso_de_guardar_se_ve_pero_no_se_llena(tmp_path):
    sitio = Sitio(tmp_path, puede_guardar=False)
    pagina = sitio.abrir(f"/compras/nueva?de={B1}")
    assert "falta activar el permiso" in pagina and "Guardar compra" not in pagina
    datos = {"de": str(B1), "ficha": str(uuid4()), "unidades": "1", "total": "9"}
    sitio.enviar("/compras/nueva", datos, 403)


@pytest.mark.parametrize("ruta", ["/compras/nueva?de=x", f"/compras/{uuid4()}", "/compras/x"])
def test_lo_que_no_existe_da_una_pagina_de_error(sitio, ruta):
    assert sitio.cliente.get(ruta).status_code in (400, 404)


def test_un_monto_enorme_no_rompe_la_base():
    assert MAX_MONTO < D("9999999999.99")
