"""T49: configuración "2" (viajes, avisos y registros; sucursales con distancia).

CMP-43, CTR-16 (avisos-viajes design.md §4, §12 y §13). La tarea no cubre escenarios propios.
Todo sintético: ninguna prueba abre la red.
"""

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from config_tienda_prueba import (
    SUCURSAL_PRUEBA,
    SUCURSAL_PRUEBA_2,
    con_sucursales_prueba,
)
from oip.catalogos import Zona
from oip.configuracion import (
    ESQUEMAS_SOPORTADOS,
    ErrorConfiguracion,
    cargar_configuracion,
    cargar_configuracion_texto,
)
from oip.lectura.textos import etiqueta

RAIZ = Path(__file__).resolve().parents[1]
CONFIG_DIR = RAIZ / "tests" / "fixtures" / "config"
BASE = CONFIG_DIR / "base.yaml"
SECCIONES_V2 = CONFIG_DIR / "secciones_v2.yaml"
PRODUCCION = RAIZ / "config" / "oip-config.yaml"


def _texto_v2() -> str:
    """base.yaml en esquema "2": sucursales con distancia y las tres secciones nuevas."""
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    texto = texto.replace('schemaVersion: "1"', 'schemaVersion: "2"', 1)
    texto = texto.replace(
        f"  {SUCURSAL_PRUEBA}: {{retailer: tienda-prueba}}",
        f"  {SUCURSAL_PRUEBA}: {{retailer: tienda-prueba, garita_km: 12, trip_km: 50.5,"
        " trip_drive_hours: 1}",
        1,
    )
    return texto + SECCIONES_V2.read_text(encoding="utf-8")


def _texto_v1_con_distancia(campo: str) -> str:
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    return texto.replace(
        f"  {SUCURSAL_PRUEBA}: {{retailer: tienda-prueba}}",
        f"  {SUCURSAL_PRUEBA}: {{retailer: tienda-prueba, {campo}: 5}}",
        1,
    )


def _cambiar(ruta: str, valor: object) -> str:
    """El texto v2 con ``ruta`` (con puntos) puesta en ``valor``; ``...`` la quita."""
    datos = yaml.safe_load(_texto_v2())
    nodo = datos
    *padres, hoja = ruta.split(".")
    for p in padres:
        nodo = nodo[p]
    if valor is ...:
        del nodo[hoja]
    else:
        nodo[hoja] = valor
    return yaml.safe_dump(datos, allow_unicode=True, sort_keys=False)


def _errores(texto: str) -> tuple[str, ...]:
    with pytest.raises(ErrorConfiguracion) as info:
        cargar_configuracion_texto(texto)
    return info.value.errores


# --- Carga -----------------------------------------------------------------------------


def test_esquemas_soportados():
    assert ESQUEMAS_SOPORTADOS == ("1", "2", "3", "4")


def test_la_configuracion_real_trae_las_secciones_de_c_con_stores_vacio():
    # Desde T64 la configuración real es "3", que conserva las secciones del "2".
    cfg = cargar_configuracion(PRODUCCION)
    assert cfg.schema_version == "3"
    assert dict(cfg.contenido.stores) == {}
    trips, alerts, records = cfg.contenido.trips, cfg.contenido.alerts, cfg.contenido.records
    assert trips.zone_min_profit[Zona.LEJOS] == Decimal("150.00")
    assert trips.extra_store_hours == Decimal("0.25")
    assert trips.call.min_profit == Decimal("100.00")
    assert alerts.digest_times == ("08:00", "18:00")
    assert alerts.retry_minutes == (1, 5, 15)
    assert alerts.telegram.chat_id == 6592946278
    assert records.local_recalibration.medium_max_days == 21


def test_la_configuracion_2_de_prueba_carga_con_distancia():
    cfg = cargar_configuracion_texto(_texto_v2())
    sucursal = cfg.contenido.stores[SUCURSAL_PRUEBA]
    assert (sucursal.garita_km, sucursal.trip_km, sucursal.trip_drive_hours) == (
        Decimal("12"),
        Decimal("50.5"),
        Decimal("1"),
    )
    otra = cfg.contenido.stores[SUCURSAL_PRUEBA_2]
    assert otra.garita_km is None and otra.trip_km is None and otra.trip_drive_hours is None


def test_la_configuracion_1_de_la_parte_b_sigue_cargando():
    cfg = cargar_configuracion_texto(BASE.read_text(encoding="utf-8"))
    assert cfg.schema_version == "1"
    assert cfg.contenido.trips is None
    assert cfg.contenido.alerts is None
    assert cfg.contenido.records is None


# --- Secciones según la versión --------------------------------------------------------


@pytest.mark.parametrize("seccion", ["trips", "alerts", "records"])
def test_con_2_falta_una_seccion(seccion):
    assert f"{seccion}: falta el parámetro" in _errores(_cambiar(seccion, ...))


@pytest.mark.parametrize("seccion", ["trips", "alerts", "records"])
def test_con_1_sobra_una_seccion(seccion):
    texto = _texto_v2().replace('schemaVersion: "2"', 'schemaVersion: "1"', 1)
    texto = texto.replace("garita_km: 12, trip_km: 50.5, trip_drive_hours: 1", "")
    datos = yaml.safe_load(texto)
    for otra in {"trips", "alerts", "records"} - {seccion}:
        del datos[otra]
    datos["stores"] = {}
    errores = _errores(yaml.safe_dump(datos, allow_unicode=True))
    assert errores == (f"{seccion}: no existe con schemaVersion 1",)


@pytest.mark.parametrize("campo", ["garita_km", "trip_km", "trip_drive_hours"])
def test_con_1_la_sucursal_no_trae_distancia(campo):
    assert _errores(_texto_v1_con_distancia(campo)) == (
        f"stores.{SUCURSAL_PRUEBA}.{campo}: no existe con schemaVersion 1",
    )


def test_otra_version_de_esquema_se_rechaza():
    errores = _errores(_texto_v2().replace('schemaVersion: "2"', 'schemaVersion: "5"', 1))
    assert any(e.startswith("schemaVersion:") for e in errores)


# --- Validaciones con ruta -------------------------------------------------------------


@pytest.mark.parametrize("campo", ["garita_km", "trip_km", "trip_drive_hours"])
def test_la_distancia_de_la_sucursal_no_es_negativa(campo):
    ruta = f"stores.{SUCURSAL_PRUEBA}.{campo}"
    errores = _errores(_cambiar(ruta, -1))
    assert [e.split(":")[0] for e in errores] == [ruta]


def test_la_distancia_de_la_sucursal_no_es_float_ni_texto():
    assert _errores(_cambiar(f"stores.{SUCURSAL_PRUEBA}.trip_km", "50"))[0].startswith(
        f"stores.{SUCURSAL_PRUEBA}.trip_km:"
    )


@pytest.mark.parametrize("zona", ["ZONA_1", "ZONA_2", "LEJOS"])
def test_zone_min_profit_exige_las_tres_zonas(zona):
    errores = _errores(_cambiar(f"trips.zone_min_profit.{zona}", ...))
    assert errores == (f"trips.zone_min_profit.{zona}: falta el parámetro",)


def test_zone_min_profit_rechaza_una_zona_desconocida():
    errores = _errores(_cambiar("trips.zone_min_profit.ZONA_9", 10))
    assert errores and all(e.startswith("trips.zone_min_profit.") for e in errores)


@pytest.mark.parametrize(("z1", "z2"), [(40, 40), (50, 40)])
def test_zone1_debe_ser_menor_que_zone2(z1, z2):
    texto = _cambiar("trips.zones", {"zone1_max_km": z1, "zone2_max_km": z2})
    assert _errores(texto) == ("trips.zones.zone1_max_km: debe ser menor que zone2_max_km",)


@pytest.mark.parametrize(
    "horas",
    [["08:00", "08:00"], ["8:00"], ["24:00"], ["08:60"], ["08:00:00"], [], [800]],
)
def test_digest_times_son_horas_hhmm_sin_repetir(horas):
    errores = _errores(_cambiar("alerts.digest_times", horas))
    assert errores and all(e.startswith("alerts.digest_times") for e in errores)


@pytest.mark.parametrize("minutos", [[], [0, 5], [5, 1], [1, 1], [-1, 5]])
def test_retry_minutes_crecientes_y_positivos(minutos):
    errores = _errores(_cambiar("alerts.retry_minutes", minutos))
    assert errores and all(e.startswith("alerts.retry_minutes") for e in errores)


def test_max_per_window_al_menos_1():
    errores = _errores(_cambiar("alerts.grouping.max_per_window", 0))
    assert [e.split(":")[0] for e in errores] == ["alerts.grouping.max_per_window"]


@pytest.mark.parametrize("valor", ["123", 1.5, True, None])
def test_chat_id_es_entero(valor):
    errores = _errores(_cambiar("alerts.telegram.chat_id", valor))
    assert [e.split(":")[0] for e in errores] == ["alerts.telegram.chat_id"]


def test_chat_id_de_un_grupo_puede_ser_negativo():
    cfg = cargar_configuracion_texto(_cambiar("alerts.telegram.chat_id", -1001234567890))
    assert cfg.contenido.alerts.telegram.chat_id == -1001234567890


@pytest.mark.parametrize(
    "ruta",
    [
        "trips.extra_store_km",
        "trips.call.min_profit",
        "alerts.price_drop_pct",
        "records.store_history.min_visits",
    ],
)
def test_un_parametro_faltante_dice_su_ruta(ruta):
    assert _errores(_cambiar(ruta, ...)) == (f"{ruta}: falta el parámetro",)


def test_un_parametro_desconocido_se_rechaza_con_su_ruta():
    assert _errores(_cambiar("records.sobra", 1)) == (
        "records.sobra: sección o parámetro desconocido",
    )


def test_los_errores_no_traen_el_valor():
    secreto = "7654321"
    errores = _errores(_cambiar("alerts.telegram.chat_id", secreto))
    assert errores and all(secreto not in e for e in errores)
    errores = _errores(_cambiar("alerts.digest_times", [secreto]))
    assert errores and all(secreto not in e for e in errores)


# --- Huella ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ruta", "valor"),
    [
        ("trips.border_wait_hours", 2),
        ("trips.zone_min_profit.LEJOS", 160),
        ("alerts.telegram.chat_id", 42),
        ("alerts.retry_minutes", [1, 5, 20]),
        ("records.local_recalibration.min_sales", 6),
        (f"stores.{SUCURSAL_PRUEBA}.trip_km", 51),
    ],
)
def test_el_sha256_cambia_con_cualquier_valor_nuevo(ruta, valor):
    base = cargar_configuracion_texto(_texto_v2())
    cambiada = cargar_configuracion_texto(_cambiar(ruta, valor))
    assert cambiada.sha256 != base.sha256
    assert cargar_configuracion_texto(_texto_v2()).sha256 == base.sha256


def test_el_sha256_es_estable_ante_comentarios():
    base = cargar_configuracion_texto(_texto_v2())
    assert cargar_configuracion_texto("# otro comentario\n" + _texto_v2()).sha256 == base.sha256


def test_el_contenido_2_es_inmutable_y_sin_floats():
    trips = cargar_configuracion_texto(_texto_v2()).contenido.trips
    assert isinstance(trips.border_wait_hours, Decimal)
    assert isinstance(trips.zone_min_profit[Zona.ZONA_1], Decimal)
    with pytest.raises(TypeError):
        trips.zone_min_profit[Zona.ZONA_1] = Decimal(1)  # type: ignore[index]


# --- Zona ------------------------------------------------------------------------------


def test_etiquetas_de_zona():
    assert [etiqueta(z) for z in Zona] == ["Zona 1", "Zona 2", "Lejos"]
