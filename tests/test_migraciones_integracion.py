"""Pruebas de integración de las migraciones contra PostgreSQL + TimescaleDB (T05).

Comportamientos de tasks.md T05 (design.md §4 y §12): ``alembic upgrade head`` y
``downgrade base`` funcionan; las hypertables existen; los ``CHECK`` rechazan códigos fuera
del catálogo; las claves únicas de idempotencia existen.

Se saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233: no son gate mientras ``gates.yml`` no
levante una base). La URL sale **solo** del entorno y nunca se imprime (RNF-8). Debe apuntar
a una base **desechable**: cada prueba borra las tablas de OIP antes y después de correr.

Las pruebas que solo usan ``0001_esquema`` corren en cualquier PostgreSQL ≥ 14; las de
``0002_hypertables`` (y ``head``) necesitan la extensión ``timescaledb``.
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError

from oip.persistencia import tablas
from oip.persistencia.adquisicion import tablas as tablas_adquisicion
from oip.persistencia.avisos import tablas as avisos
from oip.persistencia.avisos import tablas as tablas_avisos
from oip.persistencia.busqueda import tablas as tablas_busqueda
from oip.persistencia.compras import tablas as tablas_compras
from oip.persistencia.configurable import tablas as tablas_config
from oip.persistencia.locales import tablas as tablas_locales

pytestmark = pytest.mark.integracion

RAIZ = Path(__file__).resolve().parent.parent
_VARIABLE = "OIP_TEST_DATABASE_URL"
_INSTANTE = dt.datetime(2026, 11, 16, 18, 0, tzinfo=dt.UTC)
_HUELLA = "0" * 64
#: Revisión vigente (``head``).
_HEAD = "0020_descuento_decide"
_0007 = "0007_avisos_y_viajes"


def _url():
    valor = os.environ.get(_VARIABLE, "").strip()
    if not valor:
        pytest.skip(f"sin {_VARIABLE}: las pruebas de integración se saltan (DEC-233)")
    url = make_url(valor)
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    return url


@pytest.fixture
def motor():
    motor = create_engine(_url())
    _limpiar(motor)
    try:
        yield motor
    finally:
        _limpiar(motor)
        motor.dispose()


def _limpiar(motor) -> None:
    """Borra lo que crean las migraciones; deja la extensión ``timescaledb`` instalada."""
    nombres = ", ".join(
        [
            *tablas.metadata.tables,
            *tablas_avisos.metadata.tables,
            *tablas_adquisicion.metadata.tables,
            *tablas_busqueda.metadata.tables,
            *tablas_config.metadata.tables,
            *tablas_compras.metadata.tables,
            *tablas_locales.metadata.tables,
            "alembic_version",
        ]
    )
    with motor.begin() as conexion:
        conexion.execute(text("DROP VIEW IF EXISTS open_opportunity"))
        conexion.execute(text(f"DROP TABLE IF EXISTS {nombres} CASCADE"))


def _alembic(motor, accion, revision: str) -> None:
    with motor.begin() as conexion:
        config = Config(str(RAIZ / "alembic.ini"))
        config.attributes["connection"] = conexion
        accion(config, revision)


def _revision(motor) -> str | None:
    with motor.connect() as conexion:
        return MigrationContext.configure(conexion).get_current_revision()


def _tablas(motor) -> set[str]:
    return set(inspect(motor).get_table_names())


def _vistas(motor) -> set[str]:
    return set(inspect(motor).get_view_names())


def _con_timescale(motor) -> None:
    with motor.connect() as conexion:
        hay = conexion.execute(
            text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
        ).first()
    if hay is None:
        pytest.fail("la base de OIP_TEST_DATABASE_URL no tiene la extensión timescaledb")


# --- 5.1: 0001_esquema sube y baja ------------------------------------------------------


def test_0001_sube_y_baja(motor):
    _alembic(motor, command.upgrade, "0001_esquema")
    assert _revision(motor) == "0001_esquema"
    assert _tablas(motor) == set(tablas.metadata.tables) | {"alembic_version"}
    assert _vistas(motor) == {"open_opportunity"}

    _alembic(motor, command.downgrade, "base")
    assert _revision(motor) is None
    assert _tablas(motor) == {"alembic_version"}
    assert _vistas(motor) == set()


def test_0001_coincide_con_el_modelo(motor):
    from alembic.autogenerate import compare_metadata

    _alembic(motor, command.upgrade, "0001_esquema")
    with motor.connect() as conexion:
        diferencias = compare_metadata(MigrationContext.configure(conexion), tablas.metadata_0001)
    # El índice con expresión (coalesce) no se compara por reflexión; lo cubre la prueba
    # sin base que compara el SQL de 0001 con el del modelo.
    diferencias = [
        d
        for d in diferencias
        if not (
            isinstance(d, tuple) and getattr(d[1], "name", "") == "uq_listing_retailer_url_store"
        )
    ]
    assert diferencias == []


# --- 5.1: los CHECK rechazan códigos fuera del catálogo ---------------------------------


def _config_version(conexion) -> int:
    return conexion.execute(
        text(
            "INSERT INTO config_version (version, sha256, schema_version, content,"
            " source_file, loaded_at) VALUES ('2026-11-18.1', :h, '1', '{}', 'base.yaml', :t)"
            " RETURNING id"
        ),
        {"h": _HUELLA, "t": _INSTANTE},
    ).scalar_one()


def _carga(conexion, config_id: int) -> uuid.UUID:
    id_carga = uuid.uuid4()
    conexion.execute(
        text(
            "INSERT INTO load_run (id, file_name, file_sha256, format, started_at, loaded,"
            " rejected, duplicates, rejected_by_reason, config_version_id)"
            " VALUES (:id, 'capturas.jsonl', :h, 'jsonl', :t, 0, 0, 0, '{}', :c)"
        ),
        {"id": id_carga, "h": _HUELLA, "t": _INSTANTE, "c": config_id},
    )
    return id_carga


def _producto_y_publicacion(conexion) -> tuple[uuid.UUID, uuid.UUID]:
    producto, publicacion = uuid.uuid4(), uuid.uuid4()
    conexion.execute(
        text("INSERT INTO product (id, category, created_at) VALUES (:p, 'tools', :t)"),
        {"p": producto, "t": _INSTANTE},
    )
    conexion.execute(
        text(
            "INSERT INTO listing (id, product_id, retailer_code, canonical_url, first_seen_at)"
            " VALUES (:l, :p, 'tienda_prueba', 'https://example.com/p/1', :t)"
        ),
        {"l": publicacion, "p": producto, "t": _INSTANTE},
    )
    return producto, publicacion


def _observacion(conexion, producto, publicacion, **cambios) -> None:
    valores = {
        "o": uuid.uuid4(),
        "t": _INSTANTE,
        "l": publicacion,
        "p": producto,
        "price": Decimal("29.00"),
        "seller": "comercio",
        "condition": "new",
        "purchase_mode": "tienda",
        "category": "tools",
        "identification": "confirmed",
        "schema_version": "3.1",
    } | cambios
    conexion.execute(
        text(
            "INSERT INTO price_observation (observation_id, observed_at, listing_id,"
            " product_id, price, seller, condition, purchase_mode, category, title,"
            " identification, schema_version) VALUES (:o, :t, :l, :p, :price, :seller,"
            " :condition, :purchase_mode, :category, 'Marca Modelo', :identification,"
            " :schema_version)"
        ),
        valores,
    )


@pytest.mark.parametrize(
    ("columna", "valor"),
    [
        ("seller", "vendedor_raro"),
        ("condition", "nuevo"),
        ("purchase_mode", "drone"),
        ("category", "foo"),
        ("identification", "maybe"),
        ("schema_version", "2.0"),
        ("price", Decimal("0.00")),
    ],
)
def test_check_rechaza_codigos_fuera_del_catalogo_en_price_observation(motor, columna, valor):
    _alembic(motor, command.upgrade, "0001_esquema")
    with motor.begin() as conexion:
        producto, publicacion = _producto_y_publicacion(conexion)
        _observacion(conexion, producto, publicacion)  # el válido entra
    with pytest.raises(IntegrityError, match="ck_price_observation_"), motor.begin() as c:
        _observacion(c, producto, publicacion, **{columna: valor})


@pytest.mark.parametrize(
    ("sql", "restriccion"),
    [
        (
            "INSERT INTO product (id, category, created_at) VALUES (:id, 'foo', :t)",
            "ck_product_category_catalogo",
        ),
        (
            "INSERT INTO product (id, brand, created_at) VALUES (:id, '  ', :t)",
            "ck_product_brand_no_vacio",
        ),
        (
            "INSERT INTO evaluation (id, evaluated_at, config_version_id, rn_versions, result,"
            " reasons, marks, observations_used, changed_references, no_longer_recommended)"
            " VALUES (:id, :t, :c, '{}', 'APROBADA', '{}', '{}', '[]', '{}', false)",
            "ck_evaluation_result_catalogo",
        ),
        (
            "INSERT INTO evaluation (id, evaluated_at, config_version_id, rn_versions, result,"
            " main_reason, reasons, marks, observations_used, changed_references,"
            " no_longer_recommended) VALUES (:id, :t, :c, '{}', 'DESCARTADA', 'EVITAR',"
            " '{\"EVITAR\",\"OTRO MOTIVO\"}', '{}', '[]', '{}', false)",
            "ck_evaluation_reasons_catalogo",
        ),
        (
            "INSERT INTO evaluation (id, evaluated_at, config_version_id, rn_versions, result,"
            " rejection_reason, reasons, marks, observations_used, changed_references,"
            " no_longer_recommended) VALUES (:id, :t, :c, '{}', 'RECHAZADA_VALIDACION',"
            " 'CAMPO OBLIGATORIO FALTANTE', '{}', '{}', '[]', '{}', false)",
            "ck_evaluation_rejection_reason_catalogo",
        ),
        (
            "INSERT INTO local_demand (id, load_run_id, idempotency_key, captured_at,"
            " category, level, date) VALUES (:id, :carga, :h, :t, 'tools', 'alta',"
            " '2026-11-16')",
            "ck_local_demand_level_catalogo",
        ),
        (
            "INSERT INTO load_rejection (load_run_id, line_number, reason)"
            " VALUES (:carga, 1, 'RENGLÓN FEO')",
            "ck_load_rejection_reason_catalogo",
        ),
        (
            "INSERT INTO client_request (id, load_run_id, idempotency_key, captured_at,"
            " client_alias, items, quantity, accepted_conditions, modality, date)"
            " VALUES (:id, :carga, :h, :t, 'cliente-a', '{\"M1\"}', 1, '{\"nuevo\"}',"
            " 'link_only', '2026-11-16')",
            "ck_client_request_accepted_conditions_catalogo",
        ),
    ],
    ids=[
        "product.category",
        "product.brand vacío",
        "evaluation.result",
        "evaluation.reasons",
        "evaluation.rejection_reason sin campo",
        "local_demand.level",
        "load_rejection.reason",
        "client_request.accepted_conditions",
    ],
)
def test_check_rechaza_valores_fuera_del_catalogo(motor, sql, restriccion):
    _alembic(motor, command.upgrade, "0001_esquema")
    with motor.begin() as conexion:
        config_id = _config_version(conexion)
        carga = _carga(conexion, config_id)
    parametros = {"id": uuid.uuid4(), "t": _INSTANTE, "c": config_id, "carga": carga}
    parametros["h"] = "a" * 64
    with pytest.raises(IntegrityError, match=restriccion), motor.begin() as conexion:
        conexion.execute(text(sql), parametros)


def test_check_acepta_el_motivo_de_rechazo_con_su_campo(motor):
    _alembic(motor, command.upgrade, "0001_esquema")
    with motor.begin() as conexion:
        carga = _carga(conexion, _config_version(conexion))
        conexion.execute(
            text(
                "INSERT INTO load_rejection (load_run_id, line_number, record_type, reason,"
                " field) VALUES (:c, 1, 'local_comparable',"
                " 'CAMPO OBLIGATORIO FALTANTE (exchangeRate)', 'exchangeRate'),"
                " (:c, 2, NULL, 'TIPO DE REGISTRO DESCONOCIDO', NULL)"
            ),
            {"c": carga},
        )


# --- 5.1: únicos de idempotencia --------------------------------------------------------


def test_ingest_receipt_rechaza_la_misma_clave_dos_veces(motor):
    _alembic(motor, command.upgrade, "0001_esquema")
    sql = text(
        "INSERT INTO ingest_receipt (idempotency_key, observation_id, source, received_at)"
        " VALUES ('tienda_prueba|https://example.com/p/1|t-1|2026-11-16T18:00', :o,"
        " 'worker', :t)"
    )
    with motor.begin() as conexion:
        conexion.execute(sql, {"o": uuid.uuid4(), "t": _INSTANTE})
    with pytest.raises(IntegrityError, match="pk_ingest_receipt"), motor.begin() as conexion:
        conexion.execute(sql, {"o": uuid.uuid4(), "t": _INSTANTE})


@pytest.mark.parametrize(
    "tabla",
    [
        "local_comparable",
        "local_estimate",
        "msrp_capture",
        "local_demand",
        "store_visit",
        "opportunity_outcome",
        "client_request",
    ],
)
def test_cada_captura_tiene_su_unico_de_idempotencia_en_la_base(motor, tabla):
    _alembic(motor, command.upgrade, "0001_esquema")
    unicos = inspect(motor).get_unique_constraints(tabla)
    assert {"name": f"uq_{tabla}_idempotency_key", "column_names": ["idempotency_key"]} in [
        {"name": u["name"], "column_names": u["column_names"]} for u in unicos
    ]


def test_la_misma_captura_dos_veces_choca_con_su_huella(motor):
    _alembic(motor, command.upgrade, "0001_esquema")
    with motor.begin() as conexion:
        carga = _carga(conexion, _config_version(conexion))
    sql = text(
        "INSERT INTO local_demand (id, load_run_id, idempotency_key, captured_at, category,"
        " level, date) VALUES (:id, :c, :h, :t, 'tools', 'high', '2026-11-16')"
    )
    datos = {"c": carga, "h": "b" * 64, "t": _INSTANTE}
    with motor.begin() as conexion:
        conexion.execute(sql, {"id": uuid.uuid4(), **datos})
    with pytest.raises(IntegrityError, match="uq_local_demand_idempotency_key"):
        with motor.begin() as conexion:
            conexion.execute(sql, {"id": uuid.uuid4(), **datos})


def test_los_montos_vuelven_como_decimal(motor):
    _alembic(motor, command.upgrade, "0001_esquema")
    with motor.begin() as conexion:
        producto, publicacion = _producto_y_publicacion(conexion)
        _observacion(conexion, producto, publicacion)
    with motor.connect() as conexion:
        precio = conexion.execute(text("SELECT price FROM price_observation")).scalar_one()
    assert precio == Decimal("29.00")
    assert isinstance(precio, Decimal)


def test_la_vista_da_la_evaluacion_mas_reciente_con_nivel_asignado(motor):
    _alembic(motor, command.upgrade, "0001_esquema")
    insertar = text(
        "INSERT INTO evaluation (id, evaluated_at, listing_id, product_id, config_version_id,"
        " rn_versions, result, main_reason, reasons, marks, chosen_channel, alert_level,"
        " alert_channel, observations_used, changed_references, no_longer_recommended)"
        " VALUES (:id, :t, :l, :p, :c, '{}', :r, :m, :motivos, '{}', :canal, :nivel, :canal,"
        " '[]', '{}', false)"
    )
    with motor.begin() as conexion:
        config_id = _config_version(conexion)
        producto, abierta = _producto_y_publicacion(conexion)
        cerrada = uuid.uuid4()
        conexion.execute(
            text(
                "INSERT INTO listing (id, product_id, retailer_code, canonical_url,"
                " first_seen_at) VALUES (:l, :p, 'tienda_prueba', 'https://example.com/p/2',"
                " :t)"
            ),
            {"l": cerrada, "p": producto, "t": _INSTANTE},
        )
        nivel = {"r": "NIVEL_ASIGNADO", "m": None, "motivos": [], "canal": "amazon"}
        sin_nivel = {"r": "SIN_NIVEL", "m": None, "motivos": [], "canal": None, "nivel": None}
        comun = {"p": producto, "c": config_id}
        id_abierta = uuid.uuid4()
        # Publicación abierta: antes sin nivel, ahora con nivel.
        conexion.execute(
            insertar,
            {"id": uuid.uuid4(), "t": _INSTANTE, "l": abierta, **comun, **sin_nivel},
        )
        conexion.execute(
            insertar,
            {
                "id": id_abierta,
                "t": _INSTANTE + dt.timedelta(hours=1),
                "l": abierta,
                **comun,
                **nivel,
                "nivel": "VIGILAR",
            },
        )
        # Publicación que perdió el nivel: la más reciente es SIN_NIVEL.
        conexion.execute(
            insertar,
            {
                "id": uuid.uuid4(),
                "t": _INSTANTE,
                "l": cerrada,
                **comun,
                **nivel,
                "nivel": "RECOMENDABLE",
            },
        )
        conexion.execute(
            insertar,
            {
                "id": uuid.uuid4(),
                "t": _INSTANTE + dt.timedelta(hours=1),
                "l": cerrada,
                **comun,
                **sin_nivel,
            },
        )
    with motor.connect() as conexion:
        filas = conexion.execute(text("SELECT id, listing_id FROM open_opportunity")).all()
    assert filas == [(id_abierta, abierta)]


# --- 5.2: 0002_hypertables --------------------------------------------------------------


def test_upgrade_head_y_downgrade_base(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == _HEAD
    assert set(tablas.metadata.tables) <= _tablas(motor)

    _alembic(motor, command.downgrade, "base")
    assert _revision(motor) is None
    assert _tablas(motor) == {"alembic_version"}
    assert _vistas(motor) == set()

    # Volver a subir después de bajar (la PoC de T23 hace lo mismo).
    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == _HEAD


def test_tab05_a_tab07_son_hypertables_con_chunks_de_7_dias(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.connect() as conexion:
        filas = conexion.execute(
            text(
                "SELECT hypertable_name, column_name, time_interval"
                " FROM timescaledb_information.dimensions"
                " WHERE hypertable_schema = 'public' ORDER BY hypertable_name"
            )
        ).all()
    assert filas == [
        (nombre, "observed_at", dt.timedelta(days=7)) for nombre in sorted(tablas.HYPERTABLES)
    ]


def test_las_demas_tablas_no_son_hypertables(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.connect() as conexion:
        nombres = set(
            conexion.execute(
                text("SELECT hypertable_name FROM timescaledb_information.hypertables")
            ).scalars()
        )
    assert nombres == set(tablas.HYPERTABLES)


def test_0002_no_se_revierte_con_datos(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.begin() as conexion:
        producto, publicacion = _producto_y_publicacion(conexion)
        _observacion(conexion, producto, publicacion)
    with pytest.raises(Exception, match="solo se revierte sin datos"):
        _alembic(motor, command.downgrade, "0001_esquema")
    assert _revision(motor) == _HEAD
    with motor.connect() as conexion:
        assert conexion.execute(text("SELECT count(*) FROM price_observation")).scalar_one() == 1


def test_0002_revertida_sin_datos_deja_las_tablas_normales(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    _alembic(motor, command.downgrade, "0001_esquema")
    assert _revision(motor) == "0001_esquema"
    with motor.connect() as conexion:
        nombres = set(
            conexion.execute(
                text("SELECT hypertable_name FROM timescaledb_information.hypertables")
            ).scalars()
        )
    assert nombres == set()
    assert set(tablas.HYPERTABLES) <= _tablas(motor)


def test_sin_timescaledb_la_0002_falla_y_no_deja_nada_a_medias(motor):
    with motor.connect() as conexion:
        hay = conexion.execute(
            text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
        ).first()
    if hay is not None:
        pytest.skip("la base tiene timescaledb: este caso es para PostgreSQL sin la extensión")
    _alembic(motor, command.upgrade, "0001_esquema")
    with pytest.raises(DBAPIError, match="timescaledb"):
        _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == "0001_esquema"


# --- 0003_registro_de_rechazo (DEC-250; T06) --------------------------------------------

_RECHAZO = text(
    "INSERT INTO evaluation (id, evaluated_at, config_version_id, rn_versions, result,"
    " reasons, rejection_reason, marks, observations_used, input_snapshot,"
    " changed_references, no_longer_recommended, load_run_id, line_number)"
    " VALUES (:id, :t, :c, '{}', :r, '{}', :motivo, '{}', '[]', CAST(:entrada AS jsonb),"
    " '{}', false, :carga, :renglon)"
)


def _con_rechazo_de_carga(conexion) -> dict[str, object]:
    config_id = _config_version(conexion)
    carga = _carga(conexion, config_id)
    conexion.execute(
        text(
            "INSERT INTO load_rejection (load_run_id, line_number, record_type, reason, field)"
            " VALUES (:c, 3, 'observation', 'CAMPO OBLIGATORIO FALTANTE (model)', 'model')"
        ),
        {"c": carga},
    )
    return {
        "id": uuid.uuid4(),
        "t": _INSTANTE,
        "c": config_id,
        "r": "RECHAZADA_VALIDACION",
        "motivo": "CAMPO OBLIGATORIO FALTANTE (model)",
        "entrada": None,
        "carga": carga,
        "renglon": 3,
    }


@pytest.mark.parametrize(
    ("cambios", "restriccion"),
    [
        ({"entrada": "{}"}, "ck_evaluation_rechazo_sin_entrada"),
        ({"renglon": None}, "ck_evaluation_renglon_del_rechazo"),
        ({"renglon": 0}, "ck_evaluation_line_number_positivo"),
        ({"renglon": 4}, "fk_evaluation_load_run_id_line_number_load_rejection"),
        (
            {"r": "SIN_NIVEL", "motivo": None, "entrada": "{}"},
            "ck_evaluation_renglon_del_rechazo",
        ),
    ],
)
def test_0003_el_rechazo_no_guarda_el_renglon_y_se_liga_a_load_rejection(
    motor, cambios, restriccion
):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.begin() as conexion:
        valores = _con_rechazo_de_carga(conexion)
        conexion.execute(_RECHAZO, valores)  # el registro de DEC-250 entra
    with pytest.raises(IntegrityError, match=restriccion), motor.begin() as conexion:
        conexion.execute(_RECHAZO, valores | {"id": uuid.uuid4()} | cambios)


def test_0003_una_evaluacion_sin_input_snapshot_sigue_entrando(motor):
    # DEC-250 pide "rechazo ⇒ input_snapshot nulo", no lo contrario: las filas que ya
    # escriben las pruebas de T05 (sin input_snapshot) siguen siendo válidas.
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.begin() as conexion:
        valores = _con_rechazo_de_carga(conexion)
        valores |= {"r": "SIN_NIVEL", "motivo": None, "renglon": None}
        conexion.execute(_RECHAZO, valores)


def test_0003_baja_y_sube_y_la_vista_lleva_la_columna_nueva(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")

    def columnas() -> list[str]:
        return [c["name"] for c in inspect(motor).get_columns("open_opportunity")]

    assert columnas()[-1] == "line_number"
    _alembic(motor, command.downgrade, "0002_hypertables")
    assert _revision(motor) == "0002_hypertables"
    assert "line_number" not in columnas()
    assert "line_number" not in [c["name"] for c in inspect(motor).get_columns("evaluation")]
    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == _HEAD
    assert columnas()[-1] == "line_number"


def test_0003_se_niega_a_bajar_con_un_rechazo_guardado(motor):
    """T23 (DEC-272; decisión 32 del #34, punto 5): como ``0002`` con datos, ``0003`` no baja
    con un registro ``RECHAZADA_VALIDACION`` guardado; la base queda en ``head`` y el
    rechazo conserva su renglón."""
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.begin() as conexion:
        conexion.execute(_RECHAZO, _con_rechazo_de_carga(conexion))
    with pytest.raises(Exception, match="solo se revierte sin rechazos guardados"):
        _alembic(motor, command.downgrade, "0002_hypertables")
    assert _revision(motor) == _HEAD
    with motor.connect() as conexion:
        renglones = conexion.execute(
            text("SELECT line_number FROM evaluation WHERE result = 'RECHAZADA_VALIDACION'")
        ).scalars()
        assert list(renglones) == [3]
    assert "line_number" in [c["name"] for c in inspect(motor).get_columns("evaluation")]


def test_0003_baja_con_evaluaciones_que_no_son_rechazos(motor):
    """La guarda de T23 solo mira los rechazos: una evaluación de otro resultado no la
    detiene (se pierde solo ``line_number``, que en ella es nulo)."""
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.begin() as conexion:
        valores = _con_rechazo_de_carga(conexion)
        valores |= {"r": "SIN_NIVEL", "motivo": None, "renglon": None}
        conexion.execute(_RECHAZO, valores)
    _alembic(motor, command.downgrade, "0002_hypertables")
    assert _revision(motor) == "0002_hypertables"
    with motor.connect() as conexion:
        assert conexion.execute(text("SELECT count(*) FROM evaluation")).scalar_one() == 1


# --- 0004_price_usd_sin_escala (DEC-258; T08a) --------------------------------------------

_0003 = "0003_registro_de_rechazo"


def _carga_y_producto(conexion) -> tuple[uuid.UUID, uuid.UUID]:
    """La carga (con su ``config_version``) y el ``product`` que necesita un comparable."""
    carga = _carga(conexion, _config_version(conexion))
    producto = uuid.uuid4()
    conexion.execute(
        text("INSERT INTO product (id, category, created_at) VALUES (:p, 'tools', :t)"),
        {"p": producto, "t": _INSTANTE},
    )
    return carga, producto


def _comparable(conexion, price_usd: str) -> uuid.UUID:
    """Un ``local_comparable`` sintético con ``price_usd`` dado como texto (sin ``float``)."""
    carga, producto = _carga_y_producto(conexion)
    return _fila_comparable(conexion, carga, producto, price_usd)


def _fila_comparable(conexion, carga: uuid.UUID, producto: uuid.UUID, price_usd: str) -> uuid.UUID:
    """Solo la fila de ``local_comparable``, con una carga y un producto que ya existen.

    ``config_version`` tiene ``sha256`` único y ``_config_version`` usa siempre ``_HUELLA``:
    para una segunda fila en la misma base se reutilizan la carga y el producto.
    """
    id_ = uuid.uuid4()
    conexion.execute(
        text(
            "INSERT INTO local_comparable (id, load_run_id, idempotency_key, captured_at,"
            " product_id, gtin, condition, asking_price, currency, exchange_rate, price_usd,"
            " city, date, sold) VALUES (:id, :c, :h, :t, :p, '0123456789012', 'used', 1500.00,"
            " 'MXN', 17.3, CAST(:usd AS numeric), 'tijuana', '2026-11-15', false)"
        ),
        {"id": id_, "c": carga, "h": "1" * 64, "t": _INSTANTE, "p": producto, "usd": price_usd},
    )
    return id_


def _escala_price_usd(motor) -> tuple[int | None, int | None]:
    with motor.connect() as conexion:
        fila = conexion.execute(
            text(
                "SELECT numeric_precision, numeric_scale FROM information_schema.columns"
                " WHERE table_schema = current_schema() AND table_name = 'local_comparable'"
                " AND column_name = 'price_usd'"
            )
        ).one()
    return fila.numeric_precision, fila.numeric_scale


def _price_usd(motor, id_: uuid.UUID) -> Decimal:
    with motor.connect() as conexion:
        return conexion.execute(
            text("SELECT price_usd FROM local_comparable WHERE id = :id"), {"id": id_}
        ).scalar_one()


def test_0004_sube_y_baja(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, _0003)
    assert _escala_price_usd(motor) == (14, 4)
    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == _HEAD
    assert _escala_price_usd(motor) == (None, None)
    _alembic(motor, command.downgrade, _0003)
    assert _revision(motor) == _0003
    assert _escala_price_usd(motor) == (14, 4)
    _alembic(motor, command.upgrade, "head")
    assert _escala_price_usd(motor) == (None, None)


def test_0004_conserva_los_valores_guardados_y_despues_guarda_el_valor_exacto(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, _0003)
    with motor.begin() as conexion:
        carga, producto = _carga_y_producto(conexion)
        antes = _fila_comparable(conexion, carga, producto, "86.7052")
    _alembic(motor, command.upgrade, "head")
    assert _price_usd(motor, antes) == Decimal("86.7052")
    exacto = Decimal("1500.00") / Decimal("17.3")
    with motor.begin() as conexion:
        conexion.execute(text("DELETE FROM local_comparable"))
        despues = _fila_comparable(conexion, carga, producto, str(exacto))
    leido = _price_usd(motor, despues)
    assert leido == exacto
    assert str(leido) == str(exacto)


def test_0004_no_se_revierte_si_un_price_usd_perderia_decimales(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    exacto = Decimal("1500.00") / Decimal("17.3")
    with motor.begin() as conexion:
        id_ = _comparable(conexion, str(exacto))
    with pytest.raises(Exception, match="no se revierte"):
        _alembic(motor, command.downgrade, _0003)
    assert _revision(motor) == _HEAD
    assert _escala_price_usd(motor) == (None, None)
    assert _price_usd(motor, id_) == exacto


def test_0004_se_revierte_si_ningun_valor_cambia(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with motor.begin() as conexion:
        id_ = _comparable(conexion, "86.7052")
    _alembic(motor, command.downgrade, _0003)
    assert _revision(motor) == _0003
    assert _price_usd(motor, id_) == Decimal("86.7052")


# --- 57.1: 0007_avisos_y_viajes (MIG-0007; CTR-17 y CTR-21) ----------------------------------

_0006 = "0006_rol_lector"
_PROPIAS = avisos.TABLAS
_CAPTURAS = ("store_visit", "opportunity_outcome")
_WEB = (
    "config_version",
    "load_run",
    "load_rejection",
    "product",
    "product_identifier",
    "listing",
    "price_observation",
    "availability_observation",
    "amazon_listing_observation",
    "local_comparable",
    "local_estimate",
    "msrp_capture",
    "local_demand",
    "evaluation",
    "evaluation_channel",
    "open_opportunity",
)
_SIN_PERMISO = r"permission denied|read-only"


def _como(motor, rol: str, sentencia: str, valores: dict | None = None):
    """Corre una sentencia como ``rol`` (``SET LOCAL ROLE``, sin LOGIN) y la deshace."""
    with motor.connect() as conexion:
        transaccion = conexion.begin()
        try:
            conexion.execute(text(f"SET LOCAL ROLE {rol}"))
            resultado = conexion.execute(text(sentencia), valores or {})
            return resultado.fetchall() if resultado.returns_rows else None
        finally:
            transaccion.rollback()


def _privilegio(motor, rol: str, tabla: str, privilegio: str) -> bool:
    with motor.connect() as conexion:
        return conexion.execute(
            text("SELECT has_table_privilege(:r, :t, :p)"), {"r": rol, "t": tabla, "p": privilegio}
        ).scalar_one()


def _de_avisos(diferencia) -> bool:
    """``True`` si una diferencia de ``compare_metadata`` es de TAB-13 a TAB-19."""
    if isinstance(diferencia, list):
        return any(_de_avisos(d) for d in diferencia)
    for parte in diferencia[1:]:
        tabla = getattr(parte, "table", parte)
        nombre = getattr(tabla, "name", tabla)
        if isinstance(nombre, str) and nombre in _PROPIAS:
            return True
    return False


def test_0007_sube_y_baja_y_coincide_con_el_modelo(motor):
    from alembic.autogenerate import compare_metadata

    _con_timescale(motor)
    _alembic(motor, command.upgrade, _0007)
    assert _revision(motor) == "0007_avisos_y_viajes"
    assert set(_PROPIAS) <= _tablas(motor)
    with motor.connect() as conexion:
        diferencias = compare_metadata(MigrationContext.configure(conexion), avisos.metadata)
    # Solo lo de avisos: lo demás de la base (parte B, chunks de TimescaleDB) no está aquí.
    diferencias = [d for d in diferencias if _de_avisos(d)]
    assert diferencias == []

    _alembic(motor, command.downgrade, _0006)
    assert _revision(motor) == _0006
    assert not set(_PROPIAS) & _tablas(motor)
    assert set(tablas.metadata.tables) <= _tablas(motor)  # la parte B queda entera
    assert not _privilegio(motor, "oip_lector", "store_visit", "SELECT")
    assert not _privilegio(motor, "oip_avisos", "evaluation", "SELECT")
    with motor.connect() as conexion:
        conecta = conexion.execute(
            text("SELECT has_database_privilege('oip_avisos', current_database(), 'CONNECT')")
        ).scalar_one()
        rol = conexion.execute(text("SELECT 1 FROM pg_roles WHERE rolname = 'oip_avisos'")).first()
    assert not conecta  # 0006 ya quitó CONNECT a PUBLIC
    assert rol is not None  # el rol es de todo el servidor: no se borra

    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == _HEAD
    assert _privilegio(motor, "oip_lector", "store_visit", "SELECT")


def test_0007_crea_oip_avisos_acotado(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, _0007)
    with motor.connect() as conexion:
        fila = conexion.execute(
            text(
                "SELECT rolconnlimit, rolsuper, rolcreatedb, rolcreaterole, rolreplication,"
                " rolbypassrls FROM pg_roles WHERE rolname = 'oip_avisos'"
            )
        ).one()
        base = conexion.execute(
            text(
                "SELECT has_database_privilege('oip_avisos', current_database(), 'CONNECT'),"
                " has_database_privilege('oip_avisos', current_database(), 'TEMPORARY')"
            )
        ).one()
    limite, *atributos = fila
    assert limite == 3
    assert not any(atributos)
    assert tuple(base) == (True, False)


def test_0007_oip_avisos_lee_y_escribe_solo_lo_suyo(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, _0007)  # 0008 le suma lo del bot (su prueba, abajo)

    for tabla in (*_WEB, *_CAPTURAS, *_PROPIAS):
        assert isinstance(_como(motor, "oip_avisos", f"SELECT * FROM {tabla} LIMIT 1"), list)  # noqa: S608
    for tabla in _PROPIAS:
        assert _privilegio(motor, "oip_avisos", tabla, "INSERT"), tabla
        assert _privilegio(motor, "oip_avisos", tabla, "UPDATE"), tabla
        assert not _privilegio(motor, "oip_avisos", tabla, "DELETE"), tabla
        assert not _privilegio(motor, "oip_avisos", tabla, "TRUNCATE"), tabla
    for tabla in tablas.metadata.tables:
        for privilegio in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert not _privilegio(motor, "oip_avisos", tabla, privilegio), (tabla, privilegio)
    for tabla in ("client_request", "ingest_receipt"):
        with pytest.raises(DBAPIError, match=_SIN_PERMISO):
            _como(motor, "oip_avisos", f"SELECT * FROM {tabla}")  # noqa: S608

    # Escribe de verdad en TAB-13 (insertar y reemplazar) y no puede borrar.
    insertar = (
        "INSERT INTO alert (id, kind, decided_at, attempts) VALUES (:id, 'INMEDIATO', :t, 0)"
        " ON CONFLICT (id) DO UPDATE SET attempts = 1"
    )
    _como(motor, "oip_avisos", insertar, {"id": uuid.uuid4(), "t": _INSTANTE})
    with pytest.raises(DBAPIError, match=_SIN_PERMISO):
        _como(motor, "oip_avisos", "DELETE FROM alert")
    with pytest.raises(DBAPIError, match=_SIN_PERMISO):
        _como(motor, "oip_avisos", "INSERT INTO evaluation DEFAULT VALUES")
    with pytest.raises(DBAPIError, match=_SIN_PERMISO):
        _como(motor, "oip_avisos", "CREATE TEMP TABLE t57_temporal (a int)")


def test_0007_el_lector_lee_avisos_visitas_y_resultados_y_no_escribe(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    for tabla in (*_PROPIAS, *_CAPTURAS):
        assert isinstance(_como(motor, "oip_lector", f"SELECT * FROM {tabla} LIMIT 1"), list)  # noqa: S608
        for privilegio in ("INSERT", "UPDATE", "DELETE"):
            assert not _privilegio(motor, "oip_lector", tabla, privilegio), (tabla, privilegio)
    with pytest.raises(DBAPIError, match=_SIN_PERMISO):
        _como(
            motor,
            "oip_lector",
            "INSERT INTO alert (id, kind, decided_at, attempts) VALUES (:id, 'INMEDIATO', :t, 0)",
            {"id": uuid.uuid4(), "t": _INSTANTE},
        )
    for tabla in ("client_request", "ingest_receipt"):
        with pytest.raises(DBAPIError, match=_SIN_PERMISO):
            _como(motor, "oip_lector", f"SELECT * FROM {tabla}")  # noqa: S608


# --- 62.1: 0008_bitacora_bot (MIG-0008; TAB-20, CTR-21) ---------------------------------------


def test_0008_sube_y_baja_y_coincide_con_el_modelo(motor):
    from alembic.autogenerate import compare_metadata

    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == _HEAD
    assert "bot_event" in _tablas(motor)
    with motor.connect() as conexion:
        diferencias = compare_metadata(MigrationContext.configure(conexion), avisos.metadata)
    diferencias = [
        d
        for d in diferencias
        if "bot_event" in str(getattr(getattr(d[1], "table", d[1]), "name", ""))
        or (isinstance(d, list) and "bot_event" in str(d))
    ]
    assert diferencias == []
    assert _limite(motor) == 5

    _alembic(motor, command.downgrade, _0007)
    assert _revision(motor) == _0007
    assert "bot_event" not in _tablas(motor)
    assert set(_PROPIAS) <= _tablas(motor)  # TAB-13 a TAB-19 quedan
    assert _limite(motor) == 3
    for tabla in ("store_visit", "load_run"):
        assert not _privilegio(motor, "oip_avisos", tabla, "INSERT"), tabla
        assert _privilegio(motor, "oip_avisos", tabla, "SELECT"), tabla

    _alembic(motor, command.upgrade, "head")
    assert _revision(motor) == _HEAD


def _limite(motor) -> int:
    with motor.connect() as conexion:
        return conexion.execute(
            text("SELECT rolconnlimit FROM pg_roles WHERE rolname = 'oip_avisos'")
        ).scalar_one()


def test_0008_oip_avisos_inserta_en_la_bitacora_y_las_visitas_y_nada_mas(motor):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    assert _privilegio(motor, "oip_avisos", "bot_event", "SELECT")
    assert _privilegio(motor, "oip_avisos", "bot_event", "INSERT")
    for privilegio in ("UPDATE", "DELETE", "TRUNCATE"):
        assert not _privilegio(motor, "oip_avisos", "bot_event", privilegio), privilegio
    for tabla in ("store_visit", "load_run"):
        assert _privilegio(motor, "oip_avisos", tabla, "INSERT"), tabla
        for privilegio in ("UPDATE", "DELETE", "TRUNCATE"):
            assert not _privilegio(motor, "oip_avisos", tabla, privilegio), (tabla, privilegio)
    for tabla in tablas.metadata.tables:
        if tabla in ("store_visit", "load_run"):
            continue
        for privilegio in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert not _privilegio(motor, "oip_avisos", tabla, privilegio), (tabla, privilegio)
    assert _privilegio(motor, "oip_lector", "bot_event", "SELECT")
    for privilegio in ("INSERT", "UPDATE", "DELETE"):
        assert not _privilegio(motor, "oip_lector", "bot_event", privilegio), privilegio

    insertar = (
        "INSERT INTO bot_event (update_id, received_at, allowed, kind)"
        " VALUES (1, :t, false, 'MENSAJE') ON CONFLICT (update_id) DO NOTHING RETURNING update_id"
    )
    assert _como(motor, "oip_avisos", insertar, {"t": _INSTANTE}) == [(1,)]
    with pytest.raises(DBAPIError, match=_SIN_PERMISO):
        _como(motor, "oip_avisos", "DELETE FROM bot_event")
    with pytest.raises(DBAPIError, match=_SIN_PERMISO):
        _como(motor, "oip_avisos", "UPDATE bot_event SET allowed = true")


_INSERTAR_BOT_EVENT = (
    "INSERT INTO bot_event (update_id, received_at, allowed, kind, action, store_code)"
)


@pytest.mark.parametrize(
    ("valores", "restriccion"),
    [
        ("false, 'BOTON', 'RECONSULTAR', NULL", "ck_bot_event_ajeno_sin_datos"),
        ("false, 'MENSAJE', NULL, 'tp-cv'", "ck_bot_event_ajeno_sin_datos"),
        ("true, 'MENSAJE', 'RECONSULTAR', NULL", "ck_bot_event_accion_solo_boton"),
        ("true, 'TEXTO', NULL, NULL", "ck_bot_event_kind_catalogo"),
        ("true, 'BOTON', 'BORRAR', NULL", "ck_bot_event_action_catalogo"),
        ("true, 'BOTON', NULL, ' '", "ck_bot_event_store_code_no_vacio"),
    ],
)
def test_0008_los_check_de_bot_event(motor, valores, restriccion):
    _con_timescale(motor)
    _alembic(motor, command.upgrade, "head")
    with pytest.raises(IntegrityError, match=restriccion), motor.begin() as conexion:
        conexion.execute(
            text(_INSERTAR_BOT_EVENT + f" VALUES (1, :t, {valores})"),  # noqa: S608
            {"t": _INSTANTE},
        )
