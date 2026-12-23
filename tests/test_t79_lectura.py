"""T79: lo que la lectura entrega de más para las pantallas nuevas (CMP-87; DEC-360).

- ``hoy``: el resumen de Inicio (oportunidades por nivel y su ganancia, el Worker, las consultas
  del día, las pausas y lo descubierto).
- El título y la categoría del producto en listas y detalles, y qué se evaluó en cada carga.
- ``requisitos``: qué pide cada nivel y qué tiene la oferta.
- ``no_convienen`` y ``avance_del_historial``: por qué no convienen y qué les falta.

Corre en memoria y, con base, en PostgreSQL **como** ``oip_lector``: también prueba que el rol
del tablero puede leer todo esto sin permisos nuevos. Datos sintéticos; nada consulta comercios.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from uuid import UUID

import pytest

import test_t06_tester as t06
from config_v3 import BASE
from config_v4 import configuracion_v4
from configurable_datos import AL, CARGADA, DIA, HORA, MIN, OFERTAS, Tablero, con_rol, producto
from oip.adquisicion import EstadoTrabajo, SiguienteIntento, TipoTrabajo
from oip.adquisicion import Resultado as ResultadoConsulta
from oip.adquisicion.pausas import Pausa
from oip.adquisicion.planificador import Trabajo
from oip.catalogos import Resultado
from oip.configurable.recalculo import Recalculador
from oip.configuracion import UmbralNivel, cargar_configuracion
from oip.evaluacion.rentabilidad import cumple_umbral
from oip.lectura.filtros import (
    ORDEN_ARTICULOS,
    ORDEN_EVALUACIONES,
    ORDEN_REVISION,
    FiltroArticulos,
    FiltroCargas,
    FiltroEvaluaciones,
    FiltroRevision,
    Pagina,
)
from oip.lectura.requisitos import avance_del_historial, requisitos
from oip.persistencia.adquisicion import (
    Latido,
    RepositorioAdquisicionMemoria,
    RepositorioAdquisicionPostgres,
)
from oip.persistencia.adquisicion.protocolo import (
    ConsultaRegistrada,
    PaginaDescubierta,
    ProductoDescubierto,
)
from oip.persistencia.configurable import RepositorioCambiosMemoria, RepositorioCambiosPostgres
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from oip.persistencia.repositorios import RepositorioMemoria, RepositorioPostgres, crear_motor

D = Decimal
HD = "homedepot"
ZONA = "America/Tijuana"
SEG = dt.timedelta(seconds=1)
#: El inicio del 18 de diciembre en Tijuana (UTC-8).
MEDIANOCHE = dt.datetime(2026, 12, 18, 8, 0, tzinfo=dt.UTC)
GTIN = "0045242631414"
#: Le falta historial para decidir: solo un día de precios de Amazon.
SIN_HISTORIAL = producto("T-79R", "Rotomartillo sintético", "40.00", "140.00", "130.00")[:2]


def _config(**cambios):
    """La "4" de pruebas con Home Depot por el servicio externo: 8 consultas al día y una
    tienda."""
    base = {
        "acquisition__discovery__homedepot__source": "external",
        "acquisition__tracking__sources": {
            HD: {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034"]}
        },
        "retailers__homedepot__active": True,
        "retailers__homedepot__terms_reviewed_on": dt.date(2026, 12, 1),
        "retailers__homedepot__access_mode": "api",
    }
    return configuracion_v4(**{**base, **cambios})


class Lado:
    """Las cinco ofertas de ``configurable_datos``, la adquisición y su lectura."""

    def __init__(self, motor=None, ofertas=OFERTAS) -> None:
        cfg = _config()
        if motor is None:
            repo = RepositorioMemoria()
            cambios = RepositorioCambiosMemoria(repo)
            self.adq = RepositorioAdquisicionMemoria(repo)
            self.lectura = ConsultasLecturaMemoria(repo, cfg, ZONA, adquisicion=self.adq)
        else:
            repo = RepositorioPostgres(motor)
            cambios = RepositorioCambiosPostgres(motor, motor)
            self.adq = RepositorioAdquisicionPostgres(motor)
            self.motor_lector = con_rol(motor, "oip_lector")
            self.lectura = ConsultasLecturaPostgres(self.motor_lector, cfg, ZONA)
        self.t = Tablero(cfg, repo=repo, cambios=cambios, ofertas=ofertas)

    def filas(self, al=AL):
        pagina = self.lectura.evaluaciones(FiltroEvaluaciones(), ORDEN_EVALUACIONES, Pagina(50), al)
        return {f.producto: f for f in pagina.filas}

    def detalle(self, modelo: str, al=AL):
        return self.lectura.evaluacion(self.filas(al)[f"MarcaT {modelo}"].id, al=al)

    def trabajo(self, n: int, creado: dt.datetime, tipo=TipoTrabajo.TRACK, **mas) -> Trabajo:
        return Trabajo(
            id=str(UUID(int=0x7900_0000 + n)),
            comercio=mas.pop("comercio", HD),
            tipo=tipo,
            objetivo=f"objetivo-{n}",
            estado=EstadoTrabajo.PENDIENTE,
            creado_en=creado,
            **mas,
        )

    def descubrir(self, n: int, visto: dt.datetime, items: int) -> None:
        pagina = UUID(int=0x7910_0000 + n)
        url = f"https://tienda.example.com/ofertas/{n}"
        assert self.adq.guardar_descubrimiento(
            PaginaDescubierta(
                pagina, f"clave-{n}", HD, "navegador", "ofertas", "tools", url, 0, "1034",
                visto, "OK", None, visto, items, items, items,
            ),
            [
                ProductoDescubierto(
                    HD, f"{n}{i:08d}", "1034", f"https://tienda.example.com/p/{n}{i:08d}", None,
                    f"Taladro sintético {n}-{i}", D("100"), D("40"), "ofertas", "tools", visto,
                    True, pagina,
                )
                for i in range(items)
            ],
        )  # fmt: skip


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def lado(request):
    if request.param == "memoria":
        yield Lado()
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        ld = Lado(motor)
        yield ld
        ld.motor_lector.dispose()
    finally:
        t06._limpiar(motor)
        motor.dispose()


# --- hoy -------------------------------------------------------------------------------------


@pytest.mark.scenario("C12")
def test_hoy_cuenta_lo_abierto_por_nivel_y_suma_su_ganancia(lado):
    h = lado.lectura.hoy(AL)
    assert h.abiertas == 3
    assert [(c.codigo, n) for c, n in h.por_nivel] == [
        ("COMPRAR_YA", 0),
        ("MUY_RECOMENDABLE", 1),
        ("RECOMENDABLE", 1),
        ("VIGILAR", 1),
    ]
    # La suma de lo guardado en el canal elegido: $248.65 + $124.80 + $61.56.
    assert (h.ganancia_posible.valor, h.ganancia_posible.texto) == (D("435.01"), "$435.01")
    assert h.ultimo_dato.relativo == "hace 2 h" and h.en_revision == 0
    assert h.configuracion.version == lado.t.version.configuracion.version
    assert (h.ultima_pagina, h.worker_visto, h.worker_activo) == (None, None, False)
    assert [(c.comercio.texto, c.usadas, c.tope) for c in h.consultas] == [("Home Depot", 0, 8)]
    assert (h.descubiertos_hoy, h.pausas) == (0, ())
    # El embudo de Oportunidades cuenta lo mismo.
    resumen = lado.lectura.resumen(AL)
    assert (resumen.abiertas, resumen.por_nivel) == (h.abiertas, h.por_nivel)


def test_hoy_no_ve_nada_posterior_a_su_instante(lado):
    antes = AL - DIA
    h = lado.lectura.hoy(antes)
    assert (h.abiertas, h.ganancia_posible) == (0, None)
    assert all(n == 0 for _, n in h.por_nivel)
    # Los precios de Amazon de días anteriores sí se habían observado; la configuración también.
    assert h.ultimo_dato is not None and h.configuracion is not None
    assert lado.lectura.hoy(CARGADA - SEG).configuracion is None


def test_hoy_lleva_la_cuenta_de_consultas_del_dia_en_tijuana(lado):
    lado.adq.crear_trabajos(
        [
            lado.trabajo(1, MEDIANOCHE),  # el primero del día
            lado.trabajo(2, MEDIANOCHE - SEG),  # de ayer
            lado.trabajo(3, AL + MIN),  # todavía no existe
            lado.trabajo(4, AL - HORA, TipoTrabajo.AMAZON, comercio="amazon"),  # otra fuente
            # Un cliente por GTIN: una búsqueda de su tienda y otra de la ficha.
            lado.trabajo(5, AL - MIN, TipoTrabajo.REQUEST, busqueda=1, consulta=GTIN),
        ]
    )
    (homedepot,) = lado.lectura.hoy(AL).consultas
    assert (homedepot.usadas, homedepot.tope) == (3, 8)


def test_hoy_dice_si_el_worker_se_quedo_sin_consultas(lado):
    def agotado(n: int, cuando: dt.datetime) -> None:
        trabajo = lado.trabajo(n, cuando)
        lado.adq.crear_trabajos([trabajo])
        assert lado.adq.tomar({HD}, cuando, cuando + MIN).id == trabajo.id
        consulta = ConsultaRegistrada(
            UUID(int=0x7920_0000 + n), trabajo.id, HD, cuando, ResultadoConsulta.ERROR, 1, 0,
            "api", "PRESUPUESTO_AGOTADO",
        )  # fmt: skip
        assert lado.adq.cerrar(0, consulta, SiguienteIntento(EstadoTrabajo.FALLIDO, None))

    agotado(1, MEDIANOCHE - SEG)  # ayer
    (homedepot,) = lado.lectura.hoy(AL).consultas
    assert (homedepot.agotadas, homedepot.usadas) == (False, 0)
    agotado(2, AL - MIN)
    (homedepot,) = lado.lectura.hoy(AL).consultas
    assert (homedepot.agotadas, homedepot.usadas) == (True, 1)
    (homedepot,) = lado.lectura.hoy(AL - HORA).consultas
    assert not homedepot.agotadas


def test_hoy_cuenta_lo_descubierto_desde_la_medianoche_de_tijuana(lado):
    lado.descubrir(1, MEDIANOCHE - SEG, 3)
    assert lado.lectura.hoy(AL).descubiertos_hoy == 0
    lado.descubrir(2, MEDIANOCHE, 2)
    lado.descubrir(3, AL - 10 * MIN, 1)
    h = lado.lectura.hoy(AL)
    assert h.descubiertos_hoy == 3 and h.ultima_pagina.relativo == "hace 10 min"


def test_hoy_dice_si_el_worker_da_senal(lado):
    silencio = _config().contenido.acquisition.worker_silence_minutes * MIN
    lado.adq.latido(Latido(False, 1, AL - MIN))  # uno no autorizado no cuenta
    assert lado.lectura.hoy(AL).worker_visto is None
    lado.adq.latido(Latido(True, 1, AL - silencio))
    assert lado.lectura.hoy(AL).worker_activo is False
    lado.adq.latido(Latido(True, 1, AL - silencio + SEG))
    h = lado.lectura.hoy(AL)
    assert h.worker_activo is True and h.worker_visto.utc == AL - silencio + SEG


def test_hoy_ensena_solo_las_pausas_vigentes(lado):
    for pausa in (
        Pausa("walmart", AL - 3 * HORA, None, 1, 4, 10),  # hasta que se autorice
        Pausa(HD, AL - 2 * HORA, AL + 5 * HORA, 1, 3, 10),
        Pausa(HD, AL - 3 * DIA, AL - 2 * DIA, 1, 3, 10),  # ya pasó
        Pausa("target", AL - HORA, None, 1, 3, 10, AL - 10 * MIN, "jesus"),  # autorizada
        Pausa("bestbuy", AL + MIN, None, 1, 3, 10),  # todavía no empieza
    ):
        lado.adq.guardar_pausa(pausa)
    pausas = lado.lectura.hoy(AL).pausas
    assert [(p.comercio.texto, p.hasta and p.hasta.texto) for p in pausas] == [
        ("Home Depot", "18 dic 2026, 14:00"),
        ("Walmart", None),
    ]


def test_hoy_sin_la_parte_de_adquisicion():
    """La configuración "1" no tiene adquisición: no hay consultas ni Worker que contar."""
    repo = RepositorioMemoria()
    h = ConsultasLecturaMemoria(repo, cargar_configuracion(BASE), ZONA).hoy(AL)
    assert (h.consultas, h.worker_activo, h.abiertas) == ((), False, 0)
    assert (h.ganancia_posible, h.ultimo_dato, h.configuracion) == (None, None, None)


# --- Por qué no convienen ---------------------------------------------------------------------


def _sin_margen(modelo: str, renglones: int) -> list[dict]:
    """Una oferta que perdería dinero, con sus primeros ``renglones``: ella y los precios de
    Amazon de hoy, de ayer, de antier…"""
    return producto(modelo, "Cepillo sintético", "140.00", "150.00", "130.00")[:renglones]


@pytest.mark.scenario("C12")
def test_no_convienen_cuenta_cada_motivo_el_mas_comun_primero(lado):
    lado.t.cargar(_sin_margen("T-79F", 2), SIN_HISTORIAL, instante=AL - MIN)
    cuenta = lado.lectura.no_convienen(AL)
    # T-79D (sin nivel), T-79E (sin canal) y T-79F. El rotomartillo espera revisión: no se cuenta.
    assert cuenta.total == 3 and lado.lectura.hoy(AL).en_revision == 1
    assert [(c.codigo, n) for c, n in cuenta.por_motivo] == [
        ("SIN HISTORIAL SUFICIENTE", 2),
        ("SIN CANAL DISPONIBLE", 1),
        ("MARGEN NEGATIVO", 1),
        ("SIN_NIVEL", 1),
    ]

    # Cada cuenta es justo lo que ensena la lista con ese filtro.
    def filas(**filtro) -> int:
        pagina = Pagina(50)
        f = FiltroEvaluaciones(**filtro)
        return len(lado.lectura.evaluaciones(f, ORDEN_EVALUACIONES, pagina, AL).filas)

    en_contra = FiltroEvaluaciones.no_convienen().resultados
    assert filas(resultados=en_contra) == cuenta.total
    for codigo, cuantas in cuenta.por_motivo:
        filtro = (
            {"resultados": frozenset({codigo.codigo})}
            if codigo.codigo in en_contra
            else {"resultados": en_contra, "motivos": frozenset({codigo.codigo})}
        )
        assert filas(**filtro) == cuantas, codigo


def test_no_convienen_no_ve_nada_posterior_a_su_instante(lado):
    assert lado.lectura.no_convienen(AL).total == 2
    antes = lado.lectura.no_convienen(AL - DIA)
    assert (antes.total, antes.por_motivo) == (0, ())


@pytest.mark.parametrize(
    ("renglones", "lleva"),
    # Solo la oferta; con el precio de hoy, que no cuenta; con los de uno, tres y cuatro días.
    [(1, (0, 0)), (2, (0, 0)), (3, (1, 1)), (5, (3, 3)), (6, (4, 4)), (7, None)],
)
def test_cuanto_historial_le_falta_a_una_oferta(renglones, lleva):
    """Con el quinto precio el motor deja de pedirlo, así que ya no hay nada que decir."""
    t = Lado(ofertas=(_sin_margen("T-79F", renglones),))
    detalle = t.detalle("T-79F")
    avance = avance_del_historial(t.lectura.entrada(detalle.id), detalle)
    assert ("SIN HISTORIAL SUFICIENTE" in {m.codigo for m in detalle.motivos}) == (
        avance is not None
    )
    if lleva is None:
        assert avance is None and detalle.descuento_real is not None
    else:
        assert (avance.precios, avance.dias) == lleva
        assert (avance.precios_minimos, avance.dias_minimos) == (5, 3)


def test_el_historial_que_falta_es_el_de_la_configuracion_con_que_se_evaluo():
    t = Lado(ofertas=(_sin_margen("T-79F", 6),))
    detalle = t.detalle("T-79F")
    entrada = t.lectura.entrada(detalle.id)
    # Cambiar el mínimo no reescribe lo que ya se decidió.
    t.t.guardar("descuentos", AL, price_reference__sufficient_history_observations="4")
    assert avance_del_historial(entrada, detalle).precios_minimos == 5
    Recalculador(t.t.repo, t.t.cambios, nuevo_id=t.t.ids).tick(AL + MIN)
    despues = t.detalle("T-79F", AL + 2 * MIN)
    assert avance_del_historial(t.lectura.entrada(despues.id), despues) is None
    assert despues.descuento_real is not None
    for ilegible in (None, {}, {"esquema": "otro"}):
        assert avance_del_historial(ilegible, detalle) is None


# --- Título, categoría y cargas --------------------------------------------------------------


def test_cada_fila_dice_como_llama_el_comercio_al_producto_y_su_categoria(lado):
    filas = lado.filas()
    assert (filas["MarcaT T-79A"].titulo, filas["MarcaT T-79A"].categoria.texto) == (
        "Sierra circular sintética",
        "Herramientas",
    )
    detalle = lado.detalle("T-79A")
    assert detalle.titulo == "Sierra circular sintética" and detalle.categoria.codigo == "tools"
    articulo = lado.lectura.articulo(detalle.id_producto, AL)
    assert articulo.titulo == "Sierra circular sintética"
    pagina = lado.lectura.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(50), AL)
    assert {f.titulo for f in pagina.filas} == {o[0]["title"] for o in OFERTAS}


def test_lo_que_esta_en_revision_tambien(lado):
    lado.t.cargar(SIN_HISTORIAL, instante=AL - MIN)
    (fila,) = lado.lectura.revision_manual(FiltroRevision(), ORDEN_REVISION, Pagina(50), AL).filas
    assert (fila.titulo, fila.categoria.texto) == ("Rotomartillo sintético", "Herramientas")
    assert lado.lectura.hoy(AL).en_revision == 1


def test_una_carga_dice_que_se_evaluo_y_como_quedo(lado):
    (carga,) = lado.lectura.cargas(FiltroCargas(), Pagina(5), AL).filas
    detalle = lado.lectura.carga(carga.id, al=AL)
    quedo = {
        e.producto: (e.nivel and e.nivel.codigo, e.motivo_principal and e.motivo_principal.codigo)
        for e in detalle.evaluaciones
    }
    assert quedo["MarcaT T-79A"] == ("MUY_RECOMENDABLE", None)
    assert quedo["MarcaT T-79D"] == (None, None)
    assert quedo["MarcaT T-79E"][0] is None and quedo["MarcaT T-79E"][1] is not None
    assert len(quedo) == 5


def test_el_detalle_dice_si_se_volvio_a_calcular_con_los_mismos_datos(lado):
    antes = lado.detalle("T-79B")
    assert antes.datos_de is None
    lado.t.guardar("compra", AL, levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct="60")
    Recalculador(lado.t.repo, lado.t.cambios, nuevo_id=lado.t.ids).tick(AL + MIN)
    despues = lado.detalle("T-79B", AL + 2 * MIN)
    assert (antes.nivel.codigo, despues.nivel.codigo) == ("RECOMENDABLE", "MUY_RECOMENDABLE")
    assert despues.evaluada.utc > antes.evaluada.utc
    assert despues.datos_de.utc == antes.evaluada.utc


# --- Qué pide cada nivel ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("descuento", "margen", "esperado"),
    [
        ("70", "40", (True, True)),
        ("69.99", "40", (False, True)),
        ("70", "39.9999", (True, False)),
        ("0", "-5", (False, False)),
    ],
)
def test_cada_minimo_de_un_nivel_se_compara_por_separado(descuento, margen, esperado):
    umbral = UmbralNivel(min_real_discount_pct=70, min_adjusted_margin_pct=40, alert="dashboard")
    assert cumple_umbral(D(descuento), D(margen), umbral) == esperado


def test_los_requisitos_dicen_que_le_falta_a_una_oferta():
    lado = Lado()
    detalle = lado.detalle("T-79B")
    r = requisitos(lado.lectura.entrada(detalle.id), detalle)
    assert (r.canal.texto, r.descuento.texto, r.margen.texto) == ("Amazon", "60.0 %", "64.3 %")
    assert [(n.nivel.codigo, n.cumple_descuento, n.cumple_margen) for n in r.niveles] == [
        ("COMPRAR_YA", False, True),
        ("MUY_RECOMENDABLE", False, True),
        ("RECOMENDABLE", True, True),
        ("VIGILAR", True, True),
    ]
    assert (r.ganancia.texto, r.minimo.texto, r.cumple_minimo) == ("$41.60", "$10.00", True)


@pytest.mark.parametrize("descuento", ["45", "60", "76"])
def test_los_requisitos_nunca_contradicen_al_nivel_guardado(descuento):
    """El primer nivel que cumple sus dos mínimos es el que asignó el motor."""
    t = Lado()
    t.t.guardar(
        "compra",
        AL,
        levels__thresholds__VIGILAR__min_real_discount_pct="40",
        levels__thresholds__RECOMENDABLE__min_real_discount_pct="42",
        levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct=descuento,
    )
    Recalculador(t.t.repo, t.t.cambios, nuevo_id=t.t.ids).tick(AL + MIN)
    vistos = 0
    for fila in t.filas(AL + 2 * MIN).values():
        detalle = t.lectura.evaluacion(fila.id, al=AL + 2 * MIN)
        r = requisitos(t.lectura.entrada(fila.id), detalle)
        if detalle.resultado.codigo not in ("NIVEL_ASIGNADO", "SIN_NIVEL"):
            continue
        cumplidos = [n.nivel for n in r.niveles if n.cumple_descuento and n.cumple_margen]
        esperado = cumplidos[0] if cumplidos and r.cumple_minimo else None
        assert detalle.nivel == esperado, fila.producto
        vistos += 1
    assert vistos == 4


def test_sin_margen_o_sin_entrada_no_hay_requisitos():
    lado = Lado()
    descartada = lado.detalle("T-79E")
    assert descartada.resultado.codigo == Resultado.DESCARTADA.value
    assert requisitos(lado.lectura.entrada(descartada.id), descartada) is None
    buena = lado.detalle("T-79A")
    for entrada in (None, {}, {"esquema": "otro"}, {"configuracion": "secreto-123"}):
        assert requisitos(entrada, buena) is None
