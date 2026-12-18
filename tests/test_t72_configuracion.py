"""T72: configuración "4" (CTR-29, PAR-18 ``client_search``) y estados por defecto de
``client_request`` desde la configuración (DEC-246).

Todo sintético: ninguna prueba abre la red ni consulta un comercio (DEC-194).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from config_v3 import configuracion_v3, datos_v3, texto
from config_v4 import configuracion_v4, datos_v4
from oip.catalogos import Condicion, TipoRegistro, Zona
from oip.configuracion import (
    ESQUEMAS_SOPORTADOS,
    ErrorConfiguracion,
    cargar_configuracion_texto,
)
from oip.entradas.capturas import leer_captura
from oip.entradas.cargador import cargar
from oip.persistencia.repositorios import RepositorioMemoria

INSTANTE = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.UTC)


def _errores(**cambios) -> tuple[str, ...]:
    with pytest.raises(ErrorConfiguracion) as info:
        configuracion_v4(**cambios)
    return info.value.errores


def test_esquemas_soportados_incluyen_el_4():
    assert ESQUEMAS_SOPORTADOS == ("1", "2", "3", "4")


def test_la_configuracion_4_carga_con_los_numeros_del_req():
    cfg = configuracion_v4()
    assert cfg.schema_version == "4"
    b = cfg.contenido.client_search
    assert (b.max_age_minutes, b.response_minutes) == (60, 60)
    assert b.default_conditions == (Condicion.NEW,)
    assert b.zones == (Zona.ZONA_1, Zona.ZONA_2)
    assert (b.max_stores_per_retailer, b.max_candidates) == (5, 3)
    assert (b.combine.max_retailers, b.combine.min_savings_pct) == (2, Decimal("10"))
    assert b.default_tax_rate_pct == Decimal("7.75")
    assert dict(b.tax_by_postal_code) == {}
    # Conserva la parte A y la C.
    assert cfg.contenido.acquisition is not None and cfg.contenido.trips is not None


def test_1_a_3_siguen_cargando_sin_client_search():
    assert configuracion_v3().contenido.client_search is None


def test_con_4_falta_client_search():
    assert _errores(client_search=...) == ("client_search: falta el parámetro",)


def test_con_3_sobra_client_search():
    datos = datos_v3()
    datos["client_search"] = datos_v4()["client_search"]
    with pytest.raises(ErrorConfiguracion) as info:
        cargar_configuracion_texto(texto(datos))
    assert info.value.errores == ("client_search: no existe con schemaVersion 3",)


def test_con_4_tambien_es_obligatoria_la_parte_a():
    errores = _errores(acquisition=...)
    assert "acquisition: falta el parámetro" in errores


@pytest.mark.parametrize(
    ("ruta", "valor"),
    [
        ("client_search__max_age_minutes", 0),
        ("client_search__default_conditions", []),
        ("client_search__default_conditions", ["new", "new"]),
        ("client_search__default_conditions", ["nuevo"]),
        ("client_search__zones", ["ZONA_1", "ZONA_1"]),
        ("client_search__combine__max_retailers", 3),
        ("client_search__combine__min_savings_pct", 101),
        ("client_search__default_tax_rate_pct", -1),
        ("client_search__tax_by_postal_code", {"9217": 8}),
        ("client_search__tax_by_postal_code", {92174: 8}),
        ("client_search__max_candidates", ...),
        ("client_search__otro", 1),
    ],
)
def test_valores_invalidos_se_rechazan_con_su_ruta(ruta, valor):
    errores = _errores(**{ruta: valor})
    raiz = ".".join(ruta.split("__")[:2])
    assert any(e.startswith(raiz) for e in errores), errores


def test_codigo_postal_entre_comillas_con_su_tasa():
    cfg = configuracion_v4(client_search__tax_by_postal_code={"92174": 7.75, "91910": 8.75})
    assert cfg.contenido.client_search.tax_by_postal_code["91910"] == Decimal("8.75")


def test_el_sha256_cambia_con_client_search():
    a = configuracion_v4().sha256
    b = configuracion_v4(client_search__max_candidates=2).sha256
    assert a != b


# --- DEC-246: estados por defecto desde la configuración ---------------------------------

_SOLICITUD = {
    "clientAlias": "cliente-sintetico",
    "items": ["MS-1"],
    "quantity": 1,
    "modality": "link_only",
    "date": "2026-12-18",
}


@pytest.mark.parametrize("valor", [None, [], ...])
def test_leer_captura_usa_los_estados_de_la_configuracion(valor):
    datos = dict(_SOLICITUD)
    if valor is not ...:
        datos["acceptedConditions"] = valor
    captura = leer_captura(
        "client_request",
        datos,
        zona="America/Tijuana",
        condiciones_por_defecto=(Condicion.NEW, Condicion.OPEN_BOX),
    )
    assert captura.accepted_conditions == (Condicion.NEW, Condicion.OPEN_BOX)


def test_los_estados_capturados_ganan_y_sin_configuracion_vale_new():
    datos = {**_SOLICITUD, "acceptedConditions": ["used"]}
    captura = leer_captura(
        "client_request", datos, zona="America/Tijuana", condiciones_por_defecto=(Condicion.NEW,)
    )
    assert captura.accepted_conditions == (Condicion.USED,)
    captura = leer_captura("client_request", dict(_SOLICITUD), zona="America/Tijuana")
    assert captura.accepted_conditions == (Condicion.NEW,)


def test_condiciones_por_defecto_vacias_se_rechazan():
    with pytest.raises(TypeError):
        leer_captura(
            "client_request", dict(_SOLICITUD), zona="America/Tijuana", condiciones_por_defecto=()
        )


class _Ids:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self):
        from uuid import UUID

        self.n += 1
        return UUID(int=self.n)


def test_el_cargador_toma_default_conditions_de_la_configuracion_4():
    repo = RepositorioMemoria()
    cfg = configuracion_v4(client_search__default_conditions=["new", "refurbished"])
    version, _ = repo.guardar_version_configuracion(cfg, cargada_en=INSTANTE)
    contenido = (
        b"clientAlias,items,quantity,acceptedConditions,modality,date\n"
        b"alias-1,MS-1,1,,link_only,2026-12-18\n"
        b"alias-2,MS-1,1,used,link_only,2026-12-18\n"
    )
    reporte = cargar("client_request.csv", contenido, repo, version, INSTANTE, nuevo_id=_Ids())
    assert reporte.cargados == 2
    guardadas = repo.capturas(TipoRegistro.CLIENT_REQUEST, instante=INSTANTE)
    estados = sorted(tuple(c.value for c in g.captura.accepted_conditions) for g in guardadas)
    assert estados == [("new", "refurbished"), ("used",)]
