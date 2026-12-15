"""T55: ventana de agrupación y reintentos (CMP-50; S-29, S-32; design.md §7).

Cada línea de "Entonces" de C7, C11 y C15 a (d) es una aserción con su instante. Las variantes
"si el agrupado no contara" (C7) y "con la regla anterior" (C15) usan ventanas de prueba que no
cuentan agrupados o que no apartan lugares, para mostrar que el resultado cambia.
Datos sintéticos; ninguna prueba abre la red.
"""

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from avisos_simulador import simular
from oip.avisos import AvisoEnVentana, Lugar, Ventana
from oip.configuracion import cargar_configuracion

RAIZ = Path(__file__).resolve().parents[1]
CONFIG = cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido
TIJUANA = ZoneInfo("America/Tijuana")


def hora(h, m=0, s=0):
    return datetime(2026, 12, 7, h, m, s, tzinfo=TIJUANA)


def vacia():
    return Ventana.desde_configuracion(CONFIG)


class VentanaSinAgrupados(Ventana):
    """Regla alternativa de C7: el agrupado no cuenta en la ventana."""

    def ocupa(self, aviso: AvisoEnVentana, t: datetime) -> bool:
        return not aviso.agrupado and super().ocupa(aviso, t)


class VentanaSoloEnviados(Ventana):
    """Regla anterior de C15: solo cuentan los avisos ya entregados (sin apartar lugar)."""

    def ocupa(self, aviso: AvisoEnVentana, t: datetime) -> bool:
        entregado = aviso.entregado_en
        return entregado is not None and t - self._duracion < entregado <= t


def alternativa(clase):
    base = vacia()
    return clase(base.max_por_ventana, base.minutos_ventana, base.reintentos)


def cuenta_sin(ventana, t, clave):
    """La cuenta a ``t`` sin el aviso ``clave`` (el instante justo antes de apartarlo)."""
    return sum(1 for a in ventana.avisos if a.clave != clave and ventana.ocupa(a, t))


# --- Configuración ------------------------------------------------------------------------------


def test_la_ventana_sale_de_la_configuracion():
    ventana = vacia()
    assert ventana.max_por_ventana == CONFIG.alerts.grouping.max_per_window == 10
    assert ventana.minutos_ventana == CONFIG.alerts.grouping.window_minutes == 60
    assert ventana.reintentos == tuple(CONFIG.alerts.retry_minutes) == (1, 5, 15)
    assert ventana.avisos == () and ventana.acumuladas == ()


def test_configuracion_de_esquema_1_levanta_value_error():
    base = cargar_configuracion(RAIZ / "tests" / "fixtures" / "config" / "base.yaml").contenido
    with pytest.raises(ValueError, match="alerts"):
        Ventana.desde_configuracion(base)


@pytest.mark.parametrize(
    "cambios",
    [
        {"max_por_ventana": 0},
        {"minutos_ventana": 0},
        {"max_por_ventana": True},
        {"reintentos": ()},
        {"reintentos": (1, 1, 15)},
        {"reintentos": (5, 1)},
        {"reintentos": (0, 5)},
    ],
)
def test_parametros_invalidos_levantan_value_error(cambios):
    datos = {"max_por_ventana": 10, "minutos_ventana": 60, "reintentos": (1, 5, 15)}
    datos.update(cambios)
    with pytest.raises(ValueError):
        Ventana(**datos)


# --- C7 -----------------------------------------------------------------------------------------

OS = [f"O{i}" for i in range(1, 15)]
EVALUACIONES_C7 = [(OS[k], hora(10, 4 * k)) for k in range(12)] + [
    ("O13", hora(11, 4)),
    ("O14", hora(11, 5)),
]


@pytest.mark.scenario("C7")
def test_c7_o1_a_o10_salen_solas_a_los_2_minutos():
    sim = simular(vacia(), EVALUACIONES_C7)
    for k in range(10):
        evaluada = hora(10, 4 * k)
        assert sim.lugares[OS[k]] is Lugar.APARTADO
        assert sim.entregado_en(OS[k]) == evaluada + timedelta(minutes=2)
        assert sim.entregado_en(OS[k]) - evaluada <= timedelta(minutes=5)
    assert sim.vistas["O10"] == 9  # al decidir O10 (10:36) la ventana tiene 9 envíos
    assert sim.individuales == OS[:10]


@pytest.mark.scenario("C7")
def test_c7_o11_y_o12_se_acumulan_y_salen_agrupadas_a_las_11_02():
    sim = simular(vacia(), EVALUACIONES_C7)
    assert sim.vistas["O11"] == 10 and sim.vistas["O12"] == 10
    assert sim.lugares["O11"] is Lugar.ACUMULADO and sim.lugares["O12"] is Lugar.ACUMULADO
    v = sim.ventana
    assert v.cuenta(hora(11, 1)) == 10  # (10:01, 11:01]
    antes = simular(vacia(), EVALUACIONES_C7, hasta=hora(11, 1)).ventana
    assert antes.cuenta(hora(11, 2)) == 9  # el envío de las 10:02 queda en el límite
    agrupado = v.aviso(("agrupado", "O11", "O12"))
    assert agrupado.agrupado and agrupado.oportunidades == ("O11", "O12")
    assert agrupado.decidido_en == agrupado.entregado_en == hora(11, 2)
    assert v.cuenta(hora(11, 2)) == 10  # la ventana vuelve a 10


@pytest.mark.scenario("C7")
def test_c7_o13_y_o14_ven_10_con_el_agrupado_y_salen_juntas_a_las_11_06():
    sim = simular(vacia(), EVALUACIONES_C7)
    v = sim.ventana
    # (10:04, 11:04]: 9 individuales (10:06 a 10:38) + el agrupado de las 11:02.
    assert sim.vistas["O13"] == 10 and sim.vistas["O14"] == 10
    assert sim.lugares["O13"] is Lugar.ACUMULADO and sim.lugares["O14"] is Lugar.ACUMULADO
    assert v.cuenta(hora(11, 5)) == 10
    assert cuenta_sin(v, hora(11, 6), ("agrupado", "O13", "O14")) == 9  # deja de contar 10:06
    assert sim.agrupados == [
        (hora(11, 2), ("O11", "O12")),
        (hora(11, 6), ("O13", "O14")),
    ]
    assert v.cuenta(hora(11, 6)) == 10
    assert v.acumuladas == ()


@pytest.mark.scenario("C7")
def test_c7_proximo_evento_es_exactamente_las_11_02():
    al_acumular = simular(vacia(), EVALUACIONES_C7, hasta=hora(10, 44)).ventana
    assert [x.oportunidad for x in al_acumular.acumuladas] == ["O11", "O12"]
    assert al_acumular.proximo_evento(hora(10, 44)) == hora(11, 2)


@pytest.mark.scenario("C7")
def test_c7_si_el_agrupado_no_contara_o13_saldria_sola():
    sim = simular(alternativa(VentanaSinAgrupados), EVALUACIONES_C7)
    assert sim.vistas["O13"] == 9
    assert sim.lugares["O13"] is Lugar.APARTADO
    assert sim.entregado_en("O13") == hora(11, 6)
    assert sim.vistas["O14"] == 10  # 9 + O13 apartada
    assert sim.lugares["O14"] is Lugar.ACUMULADO
    assert sim.agrupados == [(hora(11, 2), ("O11", "O12")), (hora(11, 6), ("O14",))]
    # La prueba distingue los dos casos.
    normal = simular(vacia(), EVALUACIONES_C7)
    assert normal.agrupados != sim.agrupados
    assert "O13" not in normal.individuales


# --- C11 ----------------------------------------------------------------------------------------


@pytest.mark.scenario("C11")
def test_c11_reintentos_a_1_5_y_15_minutos_y_no_entregado_a_las_10_15():
    v, lugar = vacia().decidir("A", hora(10))
    assert lugar is Lugar.APARTADO
    v = v.primer_intento("A", hora(10))
    intentos = []
    t = hora(10)
    while True:
        intentos.append(t)
        v = v.fallo("A", t)
        siguiente = v.aviso("A").proximo_intento(v.reintentos)
        if siguiente is None:
            break
        assert v.vencidos(siguiente - timedelta(microseconds=1)) == ()
        assert [a.clave for a in v.vencidos(siguiente)] == ["A"]
        assert v.proximo_evento(t) == siguiente
        t = siguiente
    assert intentos == [hora(10), hora(10, 1), hora(10, 5), hora(10, 15)]
    aviso = v.aviso("A")
    assert aviso.no_entregado_en == hora(10, 15) and aviso.entregado_en is None
    assert v.no_entregadas == ("A",)  # visible en el tablero como "aviso no entregado"
    assert v.cuenta(hora(10, 14, 59)) == 1  # aparta su lugar durante los reintentos
    assert v.cuenta(hora(10, 15)) == 0  # y lo libera a las 10:15
    assert v.proximo_evento(hora(10, 15)) is None


@pytest.mark.scenario("C11")
def test_c11_con_el_simulador():
    sim = simular(vacia(), [("A", hora(10))], fallos={"A": 4}, demora=timedelta(0))
    assert sim.intentos("A") == [hora(10), hora(10, 1), hora(10, 5), hora(10, 15)]
    assert sim.ventana.aviso("A").no_entregado_en == hora(10, 15)


# --- C15 ----------------------------------------------------------------------------------------

R = [f"R{i}" for i in range(1, 14)]
RAFAGA = [(r, hora(10)) for r in R[:12]]
CON_R13 = [*RAFAGA, ("R13", hora(10, 30))]


@pytest.mark.scenario("C15")
def test_c15_r1_a_r10_apartan_al_decidirse_y_salen_a_las_10_02():
    sim = simular(vacia(), RAFAGA)
    assert [sim.vistas[r] for r in R[:10]] == list(range(10))  # cuenta 1 a 10 al apartar
    for r in R[:10]:
        assert sim.lugares[r] is Lugar.APARTADO
        assert sim.entregado_en(r) == hora(10, 2)
    al_decidir = simular(vacia(), RAFAGA, hasta=hora(10)).ventana
    assert all(a.primer_intento is None for a in al_decidir.avisos)  # nada enviado todavía
    assert al_decidir.cuenta(hora(10)) == 10
    assert sim.ventana.cuenta(hora(10)) == 10


@pytest.mark.scenario("C15")
def test_c15_r11_y_r12_se_acumulan_y_salen_agrupadas_a_las_11_02():
    sim = simular(vacia(), RAFAGA)
    assert sim.vistas["R11"] == sim.vistas["R12"] == 10
    assert sim.lugares["R11"] is Lugar.ACUMULADO and sim.lugares["R12"] is Lugar.ACUMULADO
    assert sim.ventana.cuenta(hora(11, 1)) == 10  # (10:01, 11:01]
    antes = simular(vacia(), RAFAGA, hasta=hora(11, 1)).ventana
    assert antes.cuenta(hora(11, 2)) == 0
    assert antes.proximo_evento(hora(11, 1)) == hora(11, 2)
    assert sim.agrupados == [(hora(11, 2), ("R11", "R12"))]
    assert sim.entregado_en(("agrupado", "R11", "R12")) == hora(11, 2)


@pytest.mark.scenario("C15")
def test_c15_con_la_regla_anterior_las_12_salen_solas():
    sim = simular(alternativa(VentanaSoloEnviados), RAFAGA)
    assert [sim.vistas[r] for r in R[:12]] == [0] * 12
    assert sim.individuales == R[:12]
    assert all(sim.entregado_en(r) == hora(10, 2) for r in R[:12])
    assert sim.agrupados == []
    assert simular(vacia(), RAFAGA).individuales != sim.individuales


@pytest.mark.scenario("C15 (b)")
def test_c15_b_r3_no_entregado_libera_su_lugar_a_las_10_17():
    sim = simular(vacia(), CON_R13, fallos={"R3": 4})
    v = sim.ventana
    assert sim.intentos("R3") == [hora(10, 2), hora(10, 3), hora(10, 7), hora(10, 17)]
    assert v.aviso("R3").no_entregado_en == hora(10, 17)
    agrupado = ("agrupado", "R11", "R12")
    assert v.cuenta(hora(10, 16)) == 10
    assert cuenta_sin(v, hora(10, 17), agrupado) == 9
    assert sim.agrupados[0] == (hora(10, 17), ("R11", "R12"))
    assert sim.entregado_en(agrupado) == hora(10, 17)
    assert v.cuenta(hora(10, 17)) == 10


@pytest.mark.scenario("C15 (b)")
def test_c15_b_r13_se_acumula_y_sale_agrupada_a_las_11_02():
    sim = simular(vacia(), CON_R13, fallos={"R3": 4})
    assert sim.vistas["R13"] == 10  # 9 envíos de las 10:02 + el agrupado
    assert sim.lugares["R13"] is Lugar.ACUMULADO
    assert cuenta_sin(sim.ventana, hora(11, 2), ("agrupado", "R13")) == 1  # solo el agrupado
    assert sim.agrupados == [
        (hora(10, 17), ("R11", "R12")),
        (hora(11, 2), ("R13",)),
    ]


@pytest.mark.scenario("C15 (b)")
def test_c15_b_proximo_evento_es_exactamente_las_10_17():
    tras_el_tercer_fallo = simular(vacia(), CON_R13, fallos={"R3": 4}, hasta=hora(10, 7)).ventana
    assert tras_el_tercer_fallo.aviso("R3").fallos == 3
    assert tras_el_tercer_fallo.proximo_evento(hora(10, 7)) == hora(10, 17)


@pytest.mark.scenario("C15 (c)")
def test_c15_c_r3_entregado_en_el_reintento_cuenta_por_las_10_07():
    sim = simular(vacia(), RAFAGA, fallos={"R3": 2})
    v = sim.ventana
    assert sim.intentos("R3") == [hora(10, 2), hora(10, 3), hora(10, 7)]
    assert v.aviso("R3").entregado_en == hora(10, 7)
    assert v.cuenta(hora(11, 1)) == 10
    antes = simular(vacia(), RAFAGA, fallos={"R3": 2}, hasta=hora(11, 1)).ventana
    assert antes.cuenta(hora(11, 2)) == 1  # dejan de contar los 9 envíos de las 10:02
    assert sim.agrupados == [(hora(11, 2), ("R11", "R12"))]
    assert v.cuenta(hora(11, 5)) == 2  # R3 y el agrupado
    assert v.cuenta(hora(11, 6)) == 2
    assert v.cuenta(hora(11, 7)) == 1  # deja de contar R3


@pytest.mark.scenario("C15 (d)")
def test_c15_d_el_agrupado_mantiene_su_lugar_y_al_no_entregarse_sale_r13():
    agrupado = ("agrupado", "R11", "R12")
    sim = simular(vacia(), CON_R13, fallos={"R3": 4, agrupado: 4})
    v = sim.ventana
    assert sim.intentos(agrupado) == [hora(10, 17), hora(10, 18), hora(10, 22), hora(10, 32)]
    assert sim.vistas["R13"] == 10  # el agrupado mantiene su lugar durante los reintentos
    assert sim.lugares["R13"] is Lugar.ACUMULADO
    assert v.cuenta(hora(10, 31)) == 10
    assert v.aviso(agrupado).no_entregado_en == hora(10, 32)
    assert cuenta_sin(v, hora(10, 32), ("agrupado", "R13")) == 9
    assert sim.agrupados == [
        (hora(10, 17), ("R11", "R12")),
        (hora(10, 32), ("R13",)),
    ]
    assert set(v.no_entregadas) == {"R3", "R11", "R12"}  # "aviso no entregado" en el tablero


# --- Límites y contratos ------------------------------------------------------------------------


def test_limite_exclusivo_de_la_ventana():
    v, _ = vacia().decidir("A", hora(10))
    v = v.primer_intento("A", hora(10, 2)).entregado("A", hora(10, 2))
    assert v.cuenta(hora(10, 1)) == 1  # apartado desde la decisión
    assert v.cuenta(hora(11, 1, 59)) == 1
    assert v.cuenta(hora(11, 2) - timedelta(microseconds=1)) == 1
    assert v.cuenta(hora(11, 2)) == 0
    assert v.cuenta(hora(9, 59)) == 0  # antes de decidirse
    assert v.proximo_evento(hora(10, 2)) == hora(11, 2)
    assert v.proximo_evento(hora(11, 2)) is None


def test_agrupado_con_la_ventana_llena_no_se_libera():
    v = vacia()
    for i in range(11):
        v, _ = v.decidir(f"X{i}", hora(10))
    assert [x.oportunidad for x in v.acumuladas] == ["X10"]
    misma, agrupado = v.liberar_acumulados(hora(10, 30))
    assert agrupado is None and misma is v
    sin_acumuladas, nada = vacia().liberar_acumulados(hora(10))
    assert nada is None and sin_acumuladas.avisos == ()


def test_liberar_acumulados_acepta_una_clave_propia():
    v = Ventana(1, 60, (1, 5, 15))
    v, _ = v.decidir("A", hora(10))
    v, lugar = v.decidir("B", hora(10, 1))
    assert lugar is Lugar.ACUMULADO
    v = v.primer_intento("A", hora(10, 1))
    for t in (hora(10, 1), hora(10, 2), hora(10, 6), hora(10, 16)):
        v = v.fallo("A", t)
    v, agrupado = v.liberar_acumulados(hora(10, 16), clave="ag-1")
    assert agrupado.clave == "ag-1" and agrupado.oportunidades == ("B",)
    assert v.cuenta(hora(10, 16)) == 1


def test_cada_operacion_devuelve_una_ventana_nueva():
    v0 = vacia()
    v1, _ = v0.decidir("A", hora(10))
    v2 = v1.primer_intento("A", hora(10, 2))
    v3 = v2.entregado("A", hora(10, 2))
    assert v0.avisos == ()
    assert v1.aviso("A").primer_intento is None
    assert v2.aviso("A").entregado_en is None
    assert v3.aviso("A").entregado_en == hora(10, 2)
    with pytest.raises(FrozenInstanceError):
        v3.avisos = ()


def test_instantes_sin_zona_levantan_type_error():
    sin_zona = datetime(2026, 12, 7, 10)  # noqa: DTZ001
    v, _ = vacia().decidir("A", hora(10))
    for llamada in (
        lambda: vacia().decidir("B", sin_zona),
        lambda: v.cuenta(sin_zona),
        lambda: v.proximo_evento(sin_zona),
        lambda: v.primer_intento("A", sin_zona),
        lambda: v.vencidos(sin_zona),
        lambda: v.liberar_acumulados(sin_zona),
    ):
        with pytest.raises(TypeError):
            llamada()


def test_errores_de_orden_y_de_estado():
    v, _ = vacia().decidir("A", hora(10))
    with pytest.raises(ValueError, match="orden"):
        v.decidir("B", hora(9, 59))
    with pytest.raises(ValueError, match="ya está"):
        v.decidir("A", hora(10, 1))
    with pytest.raises(ValueError, match="primer intento"):
        v.entregado("A", hora(10, 2))
    with pytest.raises(ValueError, match="antes de la decisión"):
        v.primer_intento("A", hora(9, 59))
    v = v.primer_intento("A", hora(10, 2))
    with pytest.raises(ValueError, match="ya tiene primer intento"):
        v.primer_intento("A", hora(10, 3))
    v = v.fallo("A", hora(10, 2))
    with pytest.raises(ValueError, match="todavía no toca"):
        v.fallo("A", hora(10, 2, 59))
    v = v.entregado("A", hora(10, 3))
    with pytest.raises(ValueError, match="ya terminó"):
        v.fallo("A", hora(10, 7))
    with pytest.raises(KeyError):
        v.aviso("Z")


def test_la_ventana_no_importa_base_red_ni_reloj():
    import ast

    import oip.avisos.ventana as modulo

    arbol = ast.parse(Path(modulo.__file__).read_text(encoding="utf-8"))
    importados = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            importados.update(a.name.split(".")[0] for a in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            importados.add(nodo.module.split(".")[0])
    assert importados.isdisjoint({"sqlalchemy", "urllib", "fastapi", "http", "socket"})
    llamadas = {
        nodo.func.attr
        for nodo in ast.walk(arbol)
        if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute)
    }
    assert llamadas.isdisjoint({"now", "utcnow", "today"})
