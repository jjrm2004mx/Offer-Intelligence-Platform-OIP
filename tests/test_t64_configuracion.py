"""T64: configuración "3" (CMP-59, CTR-23; a-adquisicion design.md §8; RN-010 v3; DEC-349).

Todo sintético: ninguna prueba abre la red ni consulta un comercio (DEC-194).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from config_v3 import BASE, configuracion_v3, datos_v3, poner, texto
from oip.catalogos import Categoria
from oip.configuracion import (
    ErrorConfiguracion,
    ModoAcceso,
    cargar_configuracion,
    cargar_configuracion_texto,
)

PRODUCCION = Path(__file__).resolve().parents[1] / "config" / "oip-config.yaml"


def _errores(**cambios) -> tuple[str, ...]:
    with pytest.raises(ErrorConfiguracion) as info:
        configuracion_v3(**cambios)
    return info.value.errores


def _errores_datos(datos) -> tuple[str, ...]:
    with pytest.raises(ErrorConfiguracion) as info:
        cargar_configuracion_texto(texto(datos))
    return info.value.errores


# --- Carga -----------------------------------------------------------------------------


def test_la_configuracion_3_de_prueba_carga_con_los_numeros_del_req():
    cfg = configuracion_v3()
    assert cfg.schema_version == "3"
    a = cfg.contenido.acquisition
    assert a.phase == 1 and a.authorized_host is None
    assert (a.rate.per_minute, a.rate.delay_s, a.rate.concurrent) == (6, (10, 15), 1)
    assert (a.rate.timeout_s.http, a.rate.timeout_s.browser) == (30, 60)
    assert (a.cache_hours.automatic, a.cache_hours.request) == (6, 1)
    assert a.retry_minutes == (1, 5, 15)
    assert a.block.max_blocked_pct == Decimal("20")
    assert (a.block.window_minutes, a.block.min_requests) == (60, 10)
    assert a.block.steps_hours == (24, 48) and a.block.escalation_days == 7
    assert a.block.phase1_first_step_until_authorized is True
    assert (a.phase1.daily_cap, a.phase1.hours) == (300, "08:00-22:00")
    assert (a.tracking.every_hours, a.tracking.max_listings) == (24, 300)
    assert a.amazon.every_hours == 6
    assert (a.worker_silence_minutes, a.recheck_timeout_s) == (30, 300)
    hd = a.discovery["homedepot"]
    assert hd.categories == (Categoria.TOOLS, Categoria.HOME_LIGHTING)
    assert hd.prefilter_min_discount_pct == Decimal("40") and dict(hd.urls) == {}
    comercio = cfg.contenido.retailers["homedepot"]
    assert comercio.active is False and comercio.stealth is False
    assert comercio.access_mode is ModoAcceso.BROWSER
    assert comercio.terms_reviewed_on is None and comercio.robots_exception is None


def test_la_configuracion_real_es_4_con_todos_los_comercios_apagados():
    cfg = cargar_configuracion(PRODUCCION)
    assert cfg.schema_version == "4"
    contenido = cfg.contenido
    assert contenido.general.rn_versions["RN-010"] == 3
    assert contenido.acquisition.phase == 1
    assert contenido.acquisition.authorized_host == "HTIJROSALESJJ"
    # G5 de Jesús (2026-12-16, DEC-355): solo Home Depot activo y por API; los demás apagados.
    assert all(not c.stealth for c in contenido.retailers.values())
    assert [k for k, c in contenido.retailers.items() if c.active] == ["homedepot"]
    assert contenido.retailers["homedepot"].access_mode is ModoAcceso.API
    assert contenido.retailers["amazon"].access_mode is ModoAcceso.BROWSER
    assert list(contenido.acquisition.discovery) == ["homedepot", "target", "walmart", "bestbuy"]
    # Conserva las secciones del "2".
    assert contenido.trips is not None and contenido.alerts is not None


def test_1_y_2_siguen_cargando_sin_los_campos_nuevos():
    assert cargar_configuracion(BASE).contenido.acquisition is None
    datos = datos_v3()
    datos["schemaVersion"] = "2"
    del datos["acquisition"]
    for comercio in datos["retailers"].values():
        for campo in ("active", "terms_reviewed_on", "robots_exception", "access_mode", "stealth"):
            del comercio[campo]
    cfg = cargar_configuracion_texto(texto(datos))
    assert cfg.schema_version == "2" and cfg.contenido.acquisition is None


# --- Secciones y campos según el esquema -----------------------------------------------


def test_con_3_falta_acquisition():
    assert _errores(acquisition=...) == ("acquisition: falta el parámetro",)


@pytest.mark.parametrize("seccion", ["trips", "alerts", "records"])
def test_con_3_siguen_obligatorias_las_secciones_de_c(seccion):
    assert f"{seccion}: falta el parámetro" in _errores(**{seccion: ...})


@pytest.mark.parametrize(
    "campo", ["active", "terms_reviewed_on", "robots_exception", "access_mode", "stealth"]
)
def test_con_3_cada_comercio_trae_sus_campos_nuevos(campo):
    assert _errores(**{f"retailers__walmart__{campo}": ...}) == (
        f"retailers.walmart.{campo}: falta el parámetro",
    )


@pytest.mark.parametrize("campo", ["active", "access_mode", "stealth"])
def test_con_3_los_campos_sin_null_no_admiten_null(campo):
    assert _errores(**{f"retailers__walmart__{campo}": None}) == (
        f"retailers.walmart.{campo}: falta el parámetro",
    )


@pytest.mark.parametrize("version", ["1", "2"])
def test_con_1_o_2_acquisition_no_existe(version):
    datos = datos_v3()
    datos["schemaVersion"] = version
    if version == "1":
        for seccion in ("trips", "alerts", "records"):
            del datos[seccion]
        for sucursal in datos["stores"].values():
            for campo in ("garita_km", "trip_km", "trip_drive_hours"):
                sucursal.pop(campo, None)
    for comercio in datos["retailers"].values():
        for campo in ("active", "terms_reviewed_on", "robots_exception", "access_mode", "stealth"):
            del comercio[campo]
    assert _errores_datos(datos) == (f"acquisition: no existe con schemaVersion {version}",)


def test_con_2_un_campo_nuevo_del_comercio_no_existe():
    datos = datos_v3()
    datos["schemaVersion"] = "2"
    del datos["acquisition"]
    for codigo, comercio in datos["retailers"].items():
        for campo in ("terms_reviewed_on", "robots_exception", "access_mode", "stealth"):
            del comercio[campo]
        if codigo != "walmart":
            del comercio["active"]
    assert _errores_datos(datos) == ("retailers.walmart.active: no existe con schemaVersion 2",)


# --- Consulta responsable por comercio (RN-010 v3 §4.4) --------------------------------


def test_stealth_sin_stealth_g5_se_rechaza_con_la_ruta():
    errores = _errores(acquisition__phase=2, retailers__walmart__stealth=True)
    assert errores == (
        "retailers.walmart.stealth: stealth: true exige stealth_g5 con fecha y motivo (G5)",
    )


def test_stealth_con_g5_en_fase_2_carga():
    g5 = {"date": date(2026, 12, 20), "reason": "PoC con datos"}
    cfg = configuracion_v3(
        acquisition__phase=2, retailers__walmart__stealth=True, retailers__walmart__stealth_g5=g5
    )
    assert cfg.contenido.retailers["walmart"].stealth_g5.reason == "PoC con datos"


def test_en_fase_1_el_stealth_va_apagado_aunque_haya_g5():
    g5 = {"date": date(2026, 12, 20), "reason": "PoC con datos"}
    errores = _errores(retailers__walmart__stealth=True, retailers__walmart__stealth_g5=g5)
    assert errores == ("retailers.walmart.stealth: en la fase 1 el stealth va apagado (DEC-349)",)


def test_browser_stealth_exige_stealth():
    assert _errores(retailers__walmart__access_mode="browser_stealth") == (
        "retailers.walmart.access_mode: browser_stealth exige stealth: true",
    )


def test_excepcion_de_robots_solo_en_fase_2():
    excepcion = {"date": date(2026, 12, 20), "reason": "G5"}
    assert _errores(retailers__walmart__robots_exception=excepcion) == (
        "retailers.walmart.robots_exception: en la fase 1 no hay excepciones de robots.txt "
        "(DEC-349)",
    )
    cfg = configuracion_v3(acquisition__phase=2, retailers__walmart__robots_exception=excepcion)
    assert cfg.contenido.retailers["walmart"].robots_exception.date == date(2026, 12, 20)


def test_excepcion_de_robots_necesita_fecha_y_motivo():
    errores = _errores(acquisition__phase=2, retailers__walmart__robots_exception={"reason": "x"})
    assert errores == ("retailers.walmart.robots_exception.date: falta el parámetro",)


def test_un_comercio_activo_necesita_la_revision_de_terminos():
    assert _errores(retailers__walmart__active=True) == (
        "retailers.walmart.terms_reviewed_on: un comercio activo necesita la fecha de revisión "
        "de sus términos",
    )
    cfg = configuracion_v3(
        retailers__walmart__active=True, retailers__walmart__terms_reviewed_on=date(2026, 12, 1)
    )
    assert cfg.contenido.retailers["walmart"].active is True


def test_access_mode_fuera_de_la_escalera_se_rechaza():
    (error,) = _errores(retailers__walmart__access_mode="tunel")
    assert error.startswith("retailers.walmart.access_mode: tipo o valor inválido")


# --- acquisition -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ruta", "valor"),
    [
        ("acquisition__phase", 3),
        ("acquisition__phase", 0),
        ("acquisition__phase", "1"),
        ("acquisition__rate__per_minute", 0),
        ("acquisition__rate__per_minute", 6.5),
        ("acquisition__rate__delay_s", [10]),
        ("acquisition__rate__delay_s", [10, 15, 20]),
        ("acquisition__block__max_blocked_pct", 101),
        ("acquisition__block__min_requests", 0),
        ("acquisition__phase1__daily_cap", 0),
        ("acquisition__phase1__daily_cap", True),
        ("acquisition__authorized_host", "con espacio"),
        ("acquisition__authorized_host", ""),
    ],
)
def test_valores_invalidos_se_rechazan_con_su_ruta(ruta, valor):
    errores = _errores(**{ruta: valor})
    assert len(errores) == 1
    assert errores[0].startswith(ruta.replace("__", ".")), errores


def test_la_pausa_entre_consultas_va_de_menor_a_mayor():
    assert _errores(acquisition__rate__delay_s=[15, 10]) == (
        "acquisition.rate.delay_s: el mínimo no puede pasar del máximo",
    )


@pytest.mark.parametrize("valor", [[1, 1, 15], [5, 1], []])
def test_reintentos_crecientes(valor):
    (error,) = _errores(acquisition__retry_minutes=valor)
    assert error.startswith("acquisition.retry_minutes:")


@pytest.mark.parametrize("valor", [[48, 24], [24, 24], []])
def test_escalones_crecientes(valor):
    (error,) = _errores(acquisition__block__steps_hours=valor)
    assert error.startswith("acquisition.block.steps_hours:")


@pytest.mark.parametrize(
    "horario", ["8:00-22:00", "22:00-08:00", "08:00-08:00", "08:00", "24:00-25:00"]
)
def test_horario_invalido(horario):
    (error,) = _errores(acquisition__phase1__hours=horario)
    assert error.startswith("acquisition.phase1.hours:")


def test_authorized_host_acepta_nombre_de_equipo_o_ip():
    assert configuracion_v3(acquisition__authorized_host="PC-JESUS").contenido.acquisition
    cfg = configuracion_v3(acquisition__phase=2, acquisition__authorized_host="203.0.113.7")
    assert cfg.contenido.acquisition.authorized_host == "203.0.113.7"


def test_una_seccion_desconocida_en_acquisition_se_rechaza():
    assert _errores(acquisition__stealth=True) == (
        "acquisition.stealth: sección o parámetro desconocido",
    )


def test_descubrimiento_de_un_comercio_desconocido():
    descubrimiento = {"categories": ["tools"], "prefilter_min_discount_pct": 40, "urls": {}}
    assert _errores(acquisition__discovery={"otro": descubrimiento}) == (
        "acquisition.discovery.otro: comercio desconocido",
    )


def test_la_ficha_de_amazon_no_tiene_descubrimiento():
    descubrimiento = {"categories": ["tools"], "prefilter_min_discount_pct": 40, "urls": {}}
    assert _errores(acquisition__discovery={"amazon": descubrimiento}) == (
        "acquisition.discovery.amazon: la ficha de Amazon no tiene descubrimiento",
    )


def test_categoria_desconocida_o_repetida_en_el_descubrimiento():
    (error,) = _errores(acquisition__discovery__homedepot__categories=["tools", "tools"])
    assert error.startswith("acquisition.discovery.homedepot.categories:")
    (error,) = _errores(acquisition__discovery__homedepot__categories=["no_existe"])
    assert error.startswith("acquisition.discovery.homedepot.categories.0:")


def test_urls_del_descubrimiento_de_los_dominios_del_comercio():
    datos = datos_v3()
    # tienda-prueba (example.com) es sintético: ninguna URL se abre.
    datos["acquisition"]["discovery"] = {
        "tienda-prueba": {
            "categories": ["tools"],
            "prefilter_min_discount_pct": 40,
            "urls": {"tools": ["https://www.example.com/liquidacion?x=1"]},
        }
    }
    cfg = cargar_configuracion_texto(texto(datos))
    urls = cfg.contenido.acquisition.discovery["tienda-prueba"].urls[Categoria.TOOLS]
    assert urls == ("https://www.example.com/liquidacion?x=1",)

    poner(datos, ["acquisition", "discovery", "tienda-prueba", "urls", "tools"],
          ["https://example.org/x"])  # fmt: skip
    assert _errores_datos(datos) == (
        "acquisition.discovery.tienda-prueba.urls.tools.0: la URL no es de los domains del "
        "comercio",
    )
    poner(datos, ["acquisition", "discovery", "tienda-prueba", "urls", "tools"],
          ["https://evilexample.com/x"])  # fmt: skip
    assert len(_errores_datos(datos)) == 1


@pytest.mark.parametrize(
    "url", ["http://www.example.com/x", "https://www.example.com/a b", "ftp://example.com"]
)
def test_url_del_descubrimiento_solo_https_sin_espacios(url):
    datos = datos_v3()
    datos["acquisition"]["discovery"] = {
        "tienda-prueba": {
            "categories": ["tools"],
            "prefilter_min_discount_pct": 40,
            "urls": {"tools": [url]},
        }
    }
    (error,) = _errores_datos(datos)
    assert error.startswith("acquisition.discovery.tienda-prueba.urls.tools.0:")


def test_url_de_una_categoria_fuera_de_categories():
    datos = datos_v3()
    datos["acquisition"]["discovery"] = {
        "tienda-prueba": {
            "categories": ["tools"],
            "prefilter_min_discount_pct": 40,
            "urls": {"home_lighting": ["https://example.com/x"]},
        }
    }
    assert _errores_datos(datos) == (
        "acquisition.discovery.tienda-prueba.urls.home_lighting: categoría fuera de categories",
    )


def test_la_huella_cambia_con_acquisition():
    assert configuracion_v3().sha256 != configuracion_v3(acquisition__phase=2).sha256


def test_la_configuracion_3_se_guarda_y_se_lee_en_json_canonico():
    # La configuración viaja en el snapshot de la evaluación (CTR-06).
    from oip.configuracion import Configuracion
    from oip.evaluacion._canonico import a_json, desde_json

    g5 = {"date": date(2026, 12, 20), "reason": "PoC con datos"}
    for cfg in (
        cargar_configuracion(PRODUCCION).contenido,
        configuracion_v3(
            acquisition__phase=2,
            retailers__walmart__stealth=True,
            retailers__walmart__stealth_g5=g5,
        ).contenido,
    ):
        assert desde_json(a_json(cfg, Configuracion), Configuracion) == cfg


def test_la_configuracion_real_trae_la_busqueda_por_articulo_y_el_filtro_temporal():
    """T76: ``client_search`` con los valores de d-busqueda-articulo design.md §6 y el filtro
    previo de Home Depot en 5% (temporal, decisión de Jesús del 2026-12-17)."""
    contenido = cargar_configuracion(PRODUCCION).contenido
    busqueda = contenido.client_search
    assert (busqueda.max_age_minutes, busqueda.response_minutes) == (60, 60)
    assert (busqueda.max_stores_per_retailer, busqueda.max_candidates) == (5, 3)
    assert str(busqueda.default_tax_rate_pct) == "7.75"
    assert contenido.acquisition.discovery["homedepot"].prefilter_min_discount_pct == 5
