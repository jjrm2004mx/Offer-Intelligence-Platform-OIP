"""T66 (66.1): servicio ``oip-ingesta`` (CMP-65; CTR-24 v1; CTR-27 ``oip ingesta servir``).

Con ``TestClient`` de FastAPI sobre ``RepositorioAdquisicionMemoria`` y ``RepositorioMemoria``
(el cargador real de la parte B) y, en las pruebas ``integracion``, sobre PostgreSQL como el rol
``oip_ingesta``. Escenarios: A6 (b) (latido con otra identidad), A8, A9 (a), A10 (lado del Core)
y A11 (regresión: la carga por archivo sigue igual). Datos sintéticos de comercios de
example.com y de la ficha de PAR-02: ninguna prueba abre la red ni consulta un comercio
(DEC-194).
"""

from __future__ import annotations

import datetime as dt
import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import test_migraciones_integracion as ti
import test_t22_tester as t22
from config_tienda_prueba import DOMINIO_PRUEBA, TIENDA_PRUEBA
from config_v3 import configuracion_v3, datos_v3, poner, texto
from oip import cli
from oip.adquisicion import EstadoTrabajo, Resultado, TipoTrabajo, Trabajo
from oip.adquisicion.pausas import Pausa
from oip.adquisicion.reintentos import siguiente_intento
from oip.adquisicion.servicio import ServicioAdquisicion
from oip.adquisicion.tipos import CODIGOS_SIN_CONSULTA, hubo_consulta
from oip.catalogos import Canal, CausaCanalCerrado, Identificacion
from oip.ingesta import ErrorToken, leer_token
from oip.ingesta.app import crear_app
from oip.ingesta.recepcion import (
    MAX_CUERPO,
    MOTIVO_COMERCIO,
    MOTIVO_TIPO,
    CuerpoInvalido,
    RecepcionIngesta,
    leer_json,
)
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import (
    ClaseAvisoAdquisicion,
    RepositorioAdquisicionMemoria,
    tablas,
)
from oip.persistencia.repositorios import RepositorioMemoria

TIJUANA = ZoneInfo("America/Tijuana")
#: Miércoles 16 de diciembre, 10:00 en Tijuana: dentro del horario de la fase 1.
T = dt.datetime(2026, 12, 16, 10, 0, tzinfo=TIJUANA)
MIN = dt.timedelta(minutes=1)
EQUIPO = "PC-JESUS"
TOKEN = "tok_" + "A1b2C3d4" * 5  # sintético, solo para las pruebas
HOY = dt.date(2026, 12, 1)
motor = ti.motor  # fixture de PostgreSQL (OIP_TEST_DATABASE_URL)
FICHA = t22.FICHA


def _config(**cambios):
    base = {
        "acquisition__phase": 1,
        "acquisition__authorized_host": EQUIPO,
        f"retailers__{TIENDA_PRUEBA}__active": True,
        f"retailers__{TIENDA_PRUEBA}__terms_reviewed_on": HOY,
        "retailers__homedepot__active": True,
        "retailers__homedepot__terms_reviewed_on": HOY,
        f"retailers__{FICHA}__active": True,
        f"retailers__{FICHA}__terms_reviewed_on": HOY,
    }
    return configuracion_v3(**{**base, **cambios})


class Ids:
    def __init__(self, base: int = 0x6600_0000) -> None:
        self.n = base

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=self.n)


class Ingesta:
    """``oip-ingesta`` en memoria: los dos repositorios comparten la parte B, la configuración
    "3" va a la base (TAB-01) para el cargador y el reloj es falso."""

    def __init__(self, config=None, *, version_b=None, base=None, adq=None) -> None:
        self.config = _config() if config is None else config
        self.base = RepositorioMemoria() if base is None else base
        self.adq = RepositorioAdquisicionMemoria(self.base) if adq is None else adq
        if version_b is not False:
            self.base.guardar_version_configuracion(
                self.config if version_b is None else version_b,
                cargada_en=dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
            )
        self.ahora = T
        self.ids = Ids()
        self.servicio = ServicioAdquisicion(self.adq, self.config, nuevo_id=self.ids)
        self.recepcion = RecepcionIngesta(
            self.servicio, self.adq, self.base, self.config.contenido, nuevo_id=self.ids
        )
        self.app = crear_app(self.recepcion, TOKEN, lambda: self.ahora)
        self.cliente = TestClient(self.app)
        self.n_trabajo = 0

    def post(self, ruta: str, cuerpo: Any = None, *, token: str | None = TOKEN, crudo=None):
        cabeceras = {} if token is None else {"Authorization": f"Bearer {token}"}
        datos = crudo if crudo is not None else json.dumps(cuerpo or {}).encode("utf-8")
        return self.cliente.post(ruta, content=datos, headers=cabeceras)

    def latir(self, host: str = EQUIPO, fase: int = 1):
        return self.post("/v1/latido", {"phase": fase, "host": host})

    def crear(self, comercio: str, tipo=TipoTrabajo.TRACK, objetivo=None, sucursal=None) -> str:
        self.n_trabajo += 1
        id_ = str(UUID(int=0x6666_0000 + self.n_trabajo))
        if objetivo is None:
            objetivo = f"https://www.{DOMINIO_PRUEBA}/p/{self.n_trabajo}"
        self.adq.crear_trabajos(
            [
                Trabajo(
                    id=id_,
                    comercio=comercio,
                    tipo=tipo,
                    objetivo=objetivo,
                    estado=EstadoTrabajo.PENDIENTE,
                    creado_en=self.ahora - MIN,
                    sucursal=sucursal,
                )
            ]
        )
        return id_

    def tomado(self, comercio: str = TIENDA_PRUEBA, **kw) -> str:
        """Crea un trabajo y lo toma como el Worker (latido + ``tomar``)."""
        id_ = self.crear(comercio, **kw)
        assert self.latir().status_code == 200
        r = self.post("/v1/trabajos/tomar", {"retailer": comercio})
        assert r.status_code == 200, r.text
        assert r.json()["crawlJobId"] == id_
        return id_

    def entregar(self, id_: str, outcome="OK", observaciones=(), **extra):
        cuerpo = {
            "crawlJobId": id_,
            "outcome": outcome,
            "durationMs": 1840,
            "accessMode": "browser",
            "errorCode": None,
            "observations": list(observaciones),
            "candidates": [],
            **extra,
        }
        return self.post("/v1/resultados", cuerpo)

    def bitacora(self) -> list[dict[str, Any]]:
        return list(self.adq._de(tablas.crawl_log))


def _obs(n: int = 1, **cambios) -> dict[str, Any]:
    """Observación en línea de ``tienda-prueba`` (contrato 3.1), como la mandaría el Worker."""
    datos = t22._obs(
        TIENDA_PRUEBA,
        f"https://www.{DOMINIO_PRUEBA}/p/T66-{n}",
        "49.00",
        (T - dt.timedelta(minutes=5)).isoformat(),
        {"title": f"Taladro sintetico T66 {n}", "brand": "MarcaT66", "model": f"TD-T66-{n}"},
        t22.GTIN_TALADRO if n == 1 else None,
        price={"current": "49.00", "was": "129.00", "currency": "USD"},
        availability={"state": "in_stock_confirmed", "addToCart": True},
        idempotencyKey=f"t66-{n}",
    )
    datos.update(cambios)
    return datos


@pytest.fixture
def ing() -> Ingesta:
    return Ingesta()


# --- Token (CTR-24) -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cabecera",
    [None, "Bearer otro-token-de-al-menos-32-caracteres-x", "Basic " + TOKEN, "Bearer", TOKEN],
)
@pytest.mark.parametrize("ruta", ["/v1/latido", "/v1/trabajos/tomar", "/v1/resultados"])
def test_sin_token_valido_401_sin_detalle_y_sin_tocar_nada(ing, ruta, cabecera):
    cabeceras = {} if cabecera is None else {"Authorization": cabecera}
    r = ing.cliente.post(ruta, content=b'{"phase": 1, "host": "PC-JESUS"}', headers=cabeceras)
    assert r.status_code == 401
    assert r.content == b""
    assert ing.adq.ultimo_latido(aceptado=True) is None
    assert ing.adq.ultimo_latido(aceptado=False) is None


def test_sin_documentacion_ni_otras_rutas(ing):
    for ruta in ("/docs", "/openapi.json", "/redoc"):
        assert ing.cliente.get(ruta).status_code == 404
    assert ing.cliente.get("/v1/latido").status_code == 405


def test_crear_app_exige_token():
    with pytest.raises(ValueError):
        crear_app(Ingesta().recepcion, "  ", lambda: T)


# --- Latido (A6 b) --------------------------------------------------------------------------


def test_latido_autorizado_200(ing):
    r = ing.latir()
    assert (r.status_code, r.json()) == (200, {})
    assert ing.adq.ultimo_latido(aceptado=True).visto_en == T


@pytest.mark.scenario("A6 (b)")
@pytest.mark.parametrize(("host", "fase"), [("OTRA-PC", 1), (EQUIPO, 2)])
def test_a6_b_latido_con_otra_identidad_409_y_aviso_identidad(ing, host, fase):
    r = ing.latir(host, fase)
    assert (r.status_code, r.json()) == (409, {"error": "IDENTIDAD"})
    (aviso,) = ing.adq.avisos(clase=ClaseAvisoAdquisicion.IDENTIDAD)
    assert aviso.levantado_en == T
    # y no recibe trabajos aunque los haya
    ing.crear(TIENDA_PRUEBA)
    assert ing.post("/v1/trabajos/tomar").status_code == 204


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"phase": 1},
        {"host": EQUIPO},
        {"phase": "1", "host": EQUIPO},
        {"phase": 1.0, "host": EQUIPO},
        {"phase": True, "host": EQUIPO},
        {"phase": 1, "host": "PC JESUS"},
        {"phase": 1, "host": EQUIPO, "ip": "x"},
    ],
)
def test_latido_con_cuerpo_invalido_422_sin_registrar(ing, cuerpo):
    r = ing.post("/v1/latido", crudo=json.dumps(cuerpo).replace("1.0", "1.0").encode())
    assert r.status_code == 422
    assert r.json()["error"] == "CUERPO INVÁLIDO"
    assert ing.adq.ultimo_latido(aceptado=False) is None


# --- Tomar ----------------------------------------------------------------------------------


def test_tomar_sin_latido_204(ing):
    ing.crear(TIENDA_PRUEBA)
    r = ing.post("/v1/trabajos/tomar")
    assert (r.status_code, r.content) == (204, b"")


def test_tomar_devuelve_el_trabajo_de_ctr24(ing):
    id_ = ing.crear(TIENDA_PRUEBA, sucursal="tp-cv")
    ing.latir()
    r = ing.post("/v1/trabajos/tomar", {})
    assert r.status_code == 200
    assert r.json() == {
        "crawlJobId": id_,
        "kind": "TRACK",
        "retailer": TIENDA_PRUEBA,
        "target": f"https://www.{DOMINIO_PRUEBA}/p/1",
        "storeCode": "tp-cv",
        "prefilter": None,
        "deadlineAt": "2026-12-16T18:30:00Z",  # 10:00 Tijuana + worker_silence_minutes (30)
        "accessMode": "browser",
        "query": None,  # CTR-24 v1.1 (T75): solo REQUEST
        "stores": [],
        "product": None,  # CTR-24 v1.2 (T70): solo AMAZON
        "historyDays": None,
        "extra": False,  # CTR-24 v1.5 (T102): solo REQUEST
    }
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.TOMADO
    # ya tomado: no se vuelve a dar
    assert ing.post("/v1/trabajos/tomar").status_code == 204


def test_tomar_discover_lleva_el_filtro_previo_de_la_configuracion(ing):
    ing.crear("homedepot", tipo=TipoTrabajo.DISCOVER, objetivo="tools")
    ing.latir()
    datos = ing.post("/v1/trabajos/tomar", {"retailer": "homedepot"}).json()
    assert datos["prefilter"] == {"minDiscountPct": 40, "brands": None, "categories": ["tools"]}
    assert isinstance(datos["prefilter"]["minDiscountPct"], int)  # sin .0 (DEC-248)
    assert datos["accessMode"] == "browser"


def test_tomar_respeta_prioridad_y_comercio(ing):
    track = ing.crear(TIENDA_PRUEBA)
    request = ing.crear(TIENDA_PRUEBA, tipo=TipoTrabajo.REQUEST)
    otro = ing.crear("homedepot", tipo=TipoTrabajo.REQUEST, objetivo="https://x.invalid/")
    ing.latir()
    assert ing.post("/v1/trabajos/tomar", {"retailer": TIENDA_PRUEBA}).json()["crawlJobId"] == (
        request
    )
    assert ing.post("/v1/trabajos/tomar", {"retailer": TIENDA_PRUEBA}).json()["crawlJobId"] == (
        track
    )
    assert ing.post("/v1/trabajos/tomar", {"retailer": TIENDA_PRUEBA}).status_code == 204
    assert ing.post("/v1/trabajos/tomar").json()["crawlJobId"] == otro


def test_tomar_respeta_la_pausa(ing):
    ing.crear(TIENDA_PRUEBA)
    ing.adq.guardar_pausa(Pausa(TIENDA_PRUEBA, T - MIN, None, 1, 3, 10))
    ing.latir()
    assert ing.post("/v1/trabajos/tomar").status_code == 204


def test_tomar_fuera_de_horario_de_la_fase_1_204(ing):
    ing.crear(TIENDA_PRUEBA)
    ing.ahora = T.replace(hour=23)
    ing.latir()
    assert ing.post("/v1/trabajos/tomar").status_code == 204


@pytest.mark.parametrize("cuerpo", [{"retailer": 1}, {"retailer": "Tienda Prueba"}, {"x": 1}])
def test_tomar_con_cuerpo_invalido_422(ing, cuerpo):
    ing.latir()
    assert ing.post("/v1/trabajos/tomar", cuerpo).status_code == 422


def test_tomar_comercio_desconocido_204(ing):
    ing.latir()
    assert ing.post("/v1/trabajos/tomar", {"retailer": "otro"}).status_code == 204


# --- Resultados: OK pasa por el cargador ---------------------------------------------------


@pytest.mark.scenario("A8")
def test_a8_observacion_completa_confirmada_y_evaluada(ing):
    id_ = ing.tomado()
    evaluaciones_antes = len(ing.base.filas(tablas_b.evaluation))
    r = ing.entregar(id_, observaciones=[_obs()])
    assert r.status_code == 200, r.text
    assert r.json() == {"accepted": 1, "rejected": []}
    (disp,) = ing.base.filas(tablas_b.availability_observation)
    assert (disp["state"], disp["add_to_cart"]) == ("in_stock_confirmed", True)
    (precio,) = ing.base.filas(tablas_b.price_observation)
    assert (precio["price"], precio["was_price"]) == (Decimal("49.00"), Decimal("129.00"))
    assert precio["identification"] == Identificacion.CONFIRMED.value
    # la observación nueva de un origen de compra dispara su evaluación (REQ §3.1 punto 10)
    assert len(ing.base.filas(tablas_b.evaluation)) == evaluaciones_antes + 1
    # bitácora, trabajo cerrado y recibo con crawlJobId + idempotencyKey (DEC-349 10)
    (consulta,) = ing.bitacora()
    assert (consulta["outcome"], consulta["duration_ms"], consulta["access_mode"]) == (
        "OK",
        1840,
        "browser",
    )
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.HECHO
    (recibo,) = ing.adq.recibos(id_)
    assert (recibo.clave_idempotencia, recibo.motivo_rechazo) == ("t66-1", None)
    assert recibo.carga is not None


@pytest.mark.scenario("A8")
def test_a8_sin_boton_de_carrito_queda_no_confirmada(ing):
    id_ = ing.tomado()
    obs = _obs(availability={"state": "unconfirmed", "addToCart": False})
    assert ing.entregar(id_, observaciones=[obs]).json()["accepted"] == 1
    (disp,) = ing.base.filas(tablas_b.availability_observation)
    assert (disp["state"], disp["add_to_cart"]) == ("unconfirmed", False)


@pytest.mark.scenario("A9 (a)")
def test_a9_a_codigo_invalido_se_ignora_y_confirma_por_marca_y_modelo(ing):
    id_ = ing.tomado()
    obs = _obs(gtin="012345678901")  # dígito verificador inválido (el bueno es 5)
    assert ing.entregar(id_, observaciones=[obs]).json()["accepted"] == 1
    (precio,) = ing.base.filas(tablas_b.price_observation)
    assert precio["identification"] == Identificacion.CONFIRMED.value
    identificadores = {(f["kind"], f["value"]) for f in ing.base.filas(tablas_b.product_identifier)}
    assert all(kind != "gtin" for kind, _ in identificadores)
    assert ("brand_model", "marcat66|td-t66-1") in identificadores


@pytest.mark.scenario("A10")
def test_a10_ficha_de_amazon_guarda_300_9_y_8500_sin_evaluar_como_oferta():
    ing = Ingesta(version_b=t22.CONFIG)
    id_ = ing.tomado(FICHA, tipo=TipoTrabajo.AMAZON, objetivo=str(UUID(int=7)))
    ficha = t22._ficha(
        "60.00",
        (T - dt.timedelta(minutes=3)).isoformat(),
        sellersNew=9,
        rankMain=8500,
        boughtLastMonth=300,
    )
    assert ing.entregar(id_, observaciones=[ficha]).json() == {"accepted": 1, "rejected": []}
    (fila,) = ing.base.filas(tablas_b.amazon_listing_observation)
    assert (fila["bought_last_month"], fila["sellers_new"], fila["rank_main"]) == (300, 9, 8500)
    assert fila["buy_box_price"] == Decimal("60.00")
    assert ing.base.filas(tablas_b.evaluation) == ()  # la ficha no es una oferta (DEC-203)


@pytest.mark.scenario("A10")
def test_a10_la_ficha_reevalua_la_oportunidad_abierta():
    """B1 abierta por archivo; la ficha de B9 (b) llega del Worker y la reevalúa (§3.2.5)."""
    base = RepositorioMemoria()
    c = t22.Carga(repo=base)
    anterior, _ = t22._abrir_b1(c)
    ing = Ingesta(version_b=False, base=base)
    ing.ahora = t22.T1
    id_ = ing.tomado(FICHA, tipo=TipoTrabajo.AMAZON, objetivo=str(anterior.id_producto))
    assert ing.entregar(id_, observaciones=[t22._ficha_b9_b()]).json()["accepted"] == 1
    (nueva,) = [f for f in base.filas(tablas_b.evaluation) if f["previous_evaluation_id"]]
    assert nueva["previous_evaluation_id"] == anterior.id


@pytest.mark.scenario("A11")
def test_a11_la_carga_por_archivo_sigue_igual():
    """Regresión: la captura de particular B18 por archivo sigue como "usado" y evaluada, y la
    carga por archivo da el mismo reporte que antes de separar ``cargar_renglones``."""
    c = t22.Carga()
    renglon = {"recordType": "observation", **t22_b18()}
    reporte = c.cargar("b18.jsonl", renglon, en=t22.T0)
    assert (reporte.cargados, reporte.rechazados) == (1, 0)
    registro = c.evaluacion_de(reporte, renglon)  # disparó su evaluación
    amazon = t22._canal(registro, Canal.AMAZON)
    assert CausaCanalCerrado.PRODUCTO_NO_NUEVO in amazon.causas_cerrado  # "usado" (S-13)
    (carga,) = c.repo.filas(tablas_b.load_run)
    assert carga["file_name"] == "b18.jsonl"
    assert len(carga["file_sha256"]) == 64


def t22_b18() -> dict[str, Any]:
    ruta = t22.RAIZ / "tests" / "fixtures" / "observaciones" / "b18_particular.json"
    datos = json.loads(ruta.read_text("utf-8"))
    datos.pop("condition", None)
    datos.pop("recordType", None)
    return datos


# --- Resultados: rechazos, DEC-248 e idempotencia ------------------------------------------


def test_rechazo_del_cargador_queda_en_el_recibo_con_su_origen(ing):
    id_ = ing.tomado()
    mala = _obs(2)
    del mala["price"]
    r = ing.entregar(id_, observaciones=[_obs(), mala])
    assert r.status_code == 200
    datos = r.json()
    assert datos["accepted"] == 1
    (rechazo,) = datos["rejected"]
    assert rechazo["idempotencyKey"] == "t66-2"
    assert rechazo["reason"].startswith("CAMPO OBLIGATORIO FALTANTE")
    recibos = {x.clave_idempotencia: x for x in ing.adq.recibos(id_)}
    assert recibos["t66-2"].motivo_rechazo == rechazo["reason"]
    assert recibos["t66-2"].carga == recibos["t66-1"].carga is not None
    assert len(ing.base.filas(tablas_b.price_observation)) == 1


def test_comercio_distinto_del_trabajo_o_tipo_de_registro_se_rechazan_antes_de_cargar(ing):
    id_ = ing.tomado()
    ajena = _obs(2, retailerCode="homedepot")
    captura = {"recordType": "msrp", "idempotencyKey": "t66-3"}
    datos = ing.entregar(id_, observaciones=[ajena, captura]).json()
    assert datos == {
        "accepted": 0,
        "rejected": [
            {"idempotencyKey": "t66-2", "reason": MOTIVO_COMERCIO},
            {"idempotencyKey": "t66-3", "reason": MOTIVO_TIPO},
        ],
    }
    assert ing.base.filas(tablas_b.load_run) == ()  # no se llamó al cargador
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.HECHO


def test_sin_idempotency_key_usa_la_clave_del_cargador_o_el_renglon(ing):
    id_ = ing.tomado()
    sin_clave = _obs(2)
    del sin_clave["idempotencyKey"]
    datos = ing.entregar(id_, observaciones=[sin_clave, "no es un objeto"]).json()
    claves = {x.clave_idempotencia for x in ing.adq.recibos(id_)}
    assert "renglon:2" in claves
    assert any(k.startswith(f"{TIENDA_PRUEBA}|") for k in claves)
    assert datos["accepted"] == 1


@pytest.mark.parametrize(
    "crudo",
    [
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1840.0}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1e3}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": -1}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": true}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": NaN}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1, "durationMs": 2}',
        b'{"crawlJobId": "%s", "outcome": "OK"}',
        b'{"crawlJobId": "%s", "outcome": "ok", "durationMs": 1}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1, "accessMode": "tunel"}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1, "errorCode": "mal codigo"}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1, "html": "<p>"}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1, "observations": {}}',
        b'{"crawlJobId": "%s", "outcome": "OK", "durationMs": 1, "candidates": ["http://x"]}',
        b"[1, 2]",
        b"\xff\xfe",
    ],
)
def test_dec_248_y_cuerpos_invalidos_422_sin_registrar(ing, crudo):
    id_ = ing.tomado()
    if b"%s" in crudo:
        crudo = crudo % id_.encode()
    r = ing.post("/v1/resultados", crudo=crudo)
    assert r.status_code == 422, r.text
    assert r.json()["error"] == "CUERPO INVÁLIDO"
    assert ing.bitacora() == []
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.TOMADO


def test_dec_248_un_entero_con_punto_dentro_de_la_observacion_se_rechaza(ing):
    id_ = ing.tomado()
    crudo = json.dumps(
        {
            "crawlJobId": id_,
            "outcome": "OK",
            "durationMs": 1,
            "observations": [_obs(availability={"state": "in_stock", "quantity": 7})],
        }
    ).replace('"quantity": 7', '"quantity": 7.0')
    datos = ing.post("/v1/resultados", crudo=crudo.encode()).json()
    assert datos["accepted"] == 0
    (rechazo,) = datos["rejected"]
    assert "availability.quantity" in rechazo["reason"]
    assert ing.base.filas(tablas_b.availability_observation) == ()


def test_un_resultado_repetido_es_idempotente(ing):
    id_ = ing.tomado()
    primera = ing.entregar(id_, observaciones=[_obs()])
    ing.ahora = T + MIN
    segunda = ing.entregar(id_, observaciones=[_obs()])
    assert primera.json() == segunda.json() == {"accepted": 1, "rejected": []}
    assert len(ing.bitacora()) == 1
    assert len(ing.base.filas(tablas_b.price_observation)) == 1
    assert len(ing.base.filas(tablas_b.load_run)) == 1


def test_trabajo_desconocido_404(ing):
    r = ing.entregar(str(UUID(int=99)))
    assert (r.status_code, r.json()) == (404, {"error": "TRABAJO DESCONOCIDO"})


def test_crawl_job_id_que_no_es_uuid_422(ing):
    for valor in (123, "123", None):
        r = ing.post("/v1/resultados", {"crawlJobId": valor, "outcome": "OK", "durationMs": 1})
        assert r.status_code == 422


def test_cuerpo_demasiado_grande_413(ing):
    id_ = ing.tomado()
    r = ing.post("/v1/resultados", crudo=b" " * (MAX_CUERPO + 1))
    assert r.status_code == 413
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.TOMADO


def test_sin_configuracion_activa_503_y_el_trabajo_sigue_abierto():
    ing = Ingesta(version_b=False)
    id_ = ing.tomado()
    r = ing.entregar(id_, observaciones=[_obs()])
    assert (r.status_code, r.json()) == (503, {"error": "SIN CONFIGURACIÓN"})
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.TOMADO
    assert ing.bitacora() == []


def test_candidatos_del_comercio_se_aceptan(ing):
    id_ = ing.tomado()
    r = ing.entregar(id_, candidates=[f"https://www.{DOMINIO_PRUEBA}/p/9"])
    assert r.json() == {"accepted": 0, "rejected": []}


def test_candidatos_de_otro_dominio_422(ing):
    id_ = ing.tomado()
    r = ing.entregar(id_, candidates=["https://otro.invalid/p/9"])
    assert r.status_code == 422


# --- Resultados: BLOQUEADA y ERROR solo a la bitácora y a CMP-60/61 ------------------------


def test_bloqueada_va_a_la_bitacora_sin_cargar_y_queda_fallido(ing):
    id_ = ing.tomado()
    r = ing.entregar(id_, outcome="BLOQUEADA", errorCode="HTTP_403")
    assert r.json() == {"accepted": 0, "rejected": []}
    (consulta,) = ing.bitacora()
    assert (consulta["outcome"], consulta["error_code"]) == ("BLOQUEADA", "HTTP_403")
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.FALLIDO
    assert ing.base.filas(tablas_b.load_run) == ()


@pytest.mark.parametrize("outcome", ["BLOQUEADA", "ERROR"])
def test_bloqueada_o_error_con_observaciones_422(ing, outcome):
    id_ = ing.tomado()
    assert ing.entregar(id_, outcome=outcome, observaciones=[_obs()]).status_code == 422


def test_error_se_reintenta_y_su_repeticion_no_cuenta_dos_veces(ing):
    id_ = ing.tomado()
    ing.entregar(id_, outcome="ERROR", errorCode="TIMEOUT")
    trabajo = ing.adq.leer_trabajo(id_)
    assert (trabajo.estado, trabajo.siguiente_intento_en) == (EstadoTrabajo.REINTENTO, T + MIN)
    ing.entregar(id_, outcome="ERROR", errorCode="TIMEOUT")  # el Worker no vio la respuesta
    assert len(ing.bitacora()) == 1
    assert ing.adq.leer_trabajo(id_).intentos == 1


def test_bloqueos_en_la_ventana_pausan_el_comercio(ing):
    """CMP-60 al recibir: 3 bloqueadas de 10 (fase 1) → pausa hasta autorizar y aviso 🛑."""
    ing.latir()
    for i in range(10):
        ing.ahora = T + i * MIN
        ing.latir()
        id_ = ing.crear(TIENDA_PRUEBA)
        assert ing.post("/v1/trabajos/tomar").json()["crawlJobId"] == id_
        ing.entregar(id_, outcome="BLOQUEADA" if i < 3 else "OK", errorCode=None)
    (pausa,) = ing.adq.pausas(TIENDA_PRUEBA)
    assert (pausa.hasta, pausa.bloqueadas, pausa.total) == (None, 3, 10)
    assert ing.adq.avisos(clase=ClaseAvisoAdquisicion.PAUSA)
    ing.crear(TIENDA_PRUEBA)
    assert ing.post("/v1/trabajos/tomar").status_code == 204


@pytest.mark.parametrize("codigo", sorted(CODIGOS_SIN_CONSULTA))
def test_codigos_sin_consulta_no_cuentan_ni_se_reintentan(ing, codigo):
    id_ = ing.tomado()
    ing.entregar(id_, outcome="ERROR", errorCode=codigo)
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.FALLIDO
    (consulta,) = ing.bitacora()  # queda para saber por qué falló
    assert consulta["error_code"] == codigo
    assert ing.adq.consultas(TIENDA_PRUEBA, T - MIN, T + MIN) == ()  # tasa y tope diario


@pytest.mark.parametrize("outcome", ["OK", "BLOQUEADA"])
def test_codigo_sin_consulta_solo_con_error(ing, outcome):
    id_ = ing.tomado()
    assert ing.entregar(id_, outcome=outcome, errorCode="ROBOTS_PROHIBE").status_code == 422


def test_reglas_puras_de_sin_consulta():
    acq = _config().contenido.acquisition
    assert not hubo_consulta("ROBOTS_PROHIBE")
    assert hubo_consulta("TIMEOUT") and hubo_consulta(None)
    sin = siguiente_intento(1, Resultado.ERROR, T, acq, hubo_consulta=False)
    assert sin.estado is EstadoTrabajo.FALLIDO
    assert siguiente_intento(1, Resultado.ERROR, T, acq).estado is EstadoTrabajo.REINTENTO


# --- La vuelta del planificador ------------------------------------------------------------


def test_la_aplicacion_da_vueltas_del_planificador_y_aguanta_una_falla():
    ing = Ingesta()
    vueltas: list[dt.datetime] = []

    def tick(ahora):
        vueltas.append(ahora)
        if len(vueltas) == 1:
            raise RuntimeError("falla sintética")

    app = crear_app(ing.recepcion, TOKEN, lambda: T, tick=tick, cada_s=0.01)
    with TestClient(app) as cliente:
        for _ in range(200):
            if len(vueltas) >= 3:
                break
            cliente.post("/v1/latido", content=b"{}")  # cede tiempo al hilo
    assert len(vueltas) >= 3
    assert vueltas[0] == T


# --- Lectura estricta y token ---------------------------------------------------------------


def test_leer_json_usa_decimal_y_rechaza_lo_demas():
    assert leer_json(b"") == {}
    assert leer_json(b'{"a": 1.5}') == {"a": Decimal("1.5")}
    for malo in (b"[]", b'{"a": Infinity}', b'{"a":1,"a":2}', b"{", "{}".encode("utf-16")):
        with pytest.raises(CuerpoInvalido):
            leer_json(malo)


def test_leer_token(tmp_path: Path):
    ruta = tmp_path / "oip_ingesta_token"
    ruta.write_text(TOKEN + "\n", encoding="utf-8")
    assert leer_token(ruta) == TOKEN
    for malo in ("corto", TOKEN + " x", "", TOKEN + "\n\n"):
        ruta.write_text(malo, encoding="utf-8")
        with pytest.raises(ErrorToken) as error:
            leer_token(ruta)
        assert TOKEN not in str(error.value)
    with pytest.raises(ErrorToken):
        leer_token(tmp_path / "no-existe")


# --- CLI: oip ingesta servir (CTR-27) -------------------------------------------------------

_ENTORNO = {
    "OIP_INGESTA_HOST": "0.0.0.0",  # noqa: S104 (dentro del contenedor)
    "OIP_INGESTA_PUERTO": "8481",
    "OIP_INGESTA_TICK_S": "60",
    "OIP_DATABASE_URL": "postgresql://oip_ingesta@oip-db:5432/oip",
}


def _config_en_archivo(tmp_path: Path, datos=None) -> Path:
    if datos is None:
        datos = datos_v3()
        poner(datos, ["acquisition", "authorized_host"], EQUIPO)
    ruta = tmp_path / "oip-config.yaml"
    ruta.write_text(texto(datos), encoding="utf-8")
    return ruta


def _servir_cli(tmp_path: Path, entorno: dict[str, str], *, token: str | None = TOKEN):
    secretos = tmp_path / "secretos"
    secretos.mkdir(exist_ok=True)
    if token is not None:
        (secretos / "oip_ingesta_token").write_text(token + "\n", encoding="utf-8")
    llamadas: list[tuple[object, str, int]] = []
    base = RepositorioMemoria()
    errores = io.StringIO()
    codigo = cli.main(
        ["ingesta", "servir"],
        entorno=entorno,
        secretos=secretos,
        errores=errores,
        servir=lambda app, host, puerto: llamadas.append((app, host, puerto)),
        repositorios_ingesta=lambda e, s: (RepositorioAdquisicionMemoria(base), base),
        reloj=lambda: T,
    )
    return codigo, errores.getvalue(), llamadas


def test_cli_ingesta_servir_arranca_con_el_token_y_responde(tmp_path):
    entorno = {**_ENTORNO, "OIP_CONFIG": str(_config_en_archivo(tmp_path))}
    codigo, errores, llamadas = _servir_cli(tmp_path, entorno)
    assert codigo == 0, errores
    ((app, host, puerto),) = llamadas
    assert (host, puerto) == (_ENTORNO["OIP_INGESTA_HOST"], 8481)
    cliente = TestClient(app)
    cabecera = {"Authorization": f"Bearer {TOKEN}"}
    latido = json.dumps({"phase": 1, "host": EQUIPO}).encode()
    assert cliente.post("/v1/latido", content=latido, headers=cabecera).status_code == 200
    assert cliente.post("/v1/latido", content=latido).status_code == 401


@pytest.mark.parametrize(
    ("quitar", "poner_", "variable"),
    [
        ("OIP_INGESTA_PUERTO", None, "OIP_INGESTA_PUERTO"),
        (None, ("OIP_INGESTA_PUERTO", "80a"), "OIP_INGESTA_PUERTO"),
        (None, ("OIP_INGESTA_PUERTO", "70000"), "OIP_INGESTA_PUERTO"),
        (None, ("OIP_INGESTA_TICK_S", "0"), "OIP_INGESTA_TICK_S"),
        ("OIP_INGESTA_HOST", None, "OIP_INGESTA_HOST"),
        ("OIP_CONFIG", None, "OIP_CONFIG"),
    ],
)
def test_cli_ingesta_variable_invalida_sale_con_2_y_su_nombre(tmp_path, quitar, poner_, variable):
    entorno = {**_ENTORNO, "OIP_CONFIG": str(_config_en_archivo(tmp_path))}
    if quitar:
        del entorno[quitar]
    if poner_:
        entorno[poner_[0]] = poner_[1]
    codigo, errores, llamadas = _servir_cli(tmp_path, entorno)
    assert (codigo, llamadas) == (2, [])
    assert variable in errores
    assert "postgresql://" not in errores


def test_cli_ingesta_sin_acquisition_sale_con_2(tmp_path):
    datos = datos_v3()
    datos["schemaVersion"] = "2"
    del datos["acquisition"]
    for comercio in datos["retailers"].values():
        for campo in ("active", "terms_reviewed_on", "robots_exception", "access_mode", "stealth"):
            comercio.pop(campo, None)
    entorno = {**_ENTORNO, "OIP_CONFIG": str(_config_en_archivo(tmp_path, datos))}
    codigo, errores, _ = _servir_cli(tmp_path, entorno)
    assert codigo == 2
    assert "schemaVersion 3" in errores


@pytest.mark.parametrize("token", [None, "corto"])
def test_cli_ingesta_token_que_no_sirve_sale_con_1_sin_su_contenido(tmp_path, token):
    entorno = {**_ENTORNO, "OIP_CONFIG": str(_config_en_archivo(tmp_path))}
    codigo, errores, llamadas = _servir_cli(tmp_path, entorno, token=token)
    assert (codigo, llamadas) == (1, [])
    assert "oip_ingesta_token" in errores
    assert "corto" not in errores


# --- PostgreSQL como oip_ingesta ------------------------------------------------------------


@pytest.mark.integracion
@pytest.mark.scenario("A10")
def test_punta_a_punta_contra_postgres_como_oip_ingesta(motor):
    """Latido, tomar, A8 y A10 (con la reevaluación de B1) y un rechazo, contra PostgreSQL con
    el rol ``oip_ingesta`` (MIG-0009) y el motor de ``oip ingesta servir`` (2 conexiones)."""
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.repositorios import RepositorioPostgres
    from oip.persistencia.repositorios.conexion import crear_motor
    from test_t65_migracion import _como_rol

    ti._con_timescale(motor)
    ti._alembic(motor, __import__("alembic").command.upgrade, "head")
    duenio = RepositorioPostgres(motor)
    c = t22.Carga(repo=duenio)
    anterior, _ = t22._abrir_b1(c)

    ingesta = _como_rol(motor, "oip_ingesta")
    limitado = crear_motor(ingesta.url, conexiones=2)
    assert (limitado.pool.size(), limitado.pool._max_overflow) == (2, 0)
    limitado.dispose()
    try:
        base = RepositorioPostgres(ingesta)
        adq = RepositorioAdquisicionPostgres(ingesta)
        ing = Ingesta(version_b=False, base=base, adq=adq)
        ing.ahora = t22.T1
        id_ = ing.tomado(FICHA, tipo=TipoTrabajo.AMAZON, objetivo=str(anterior.id_producto))
        ficha = t22._ficha_b9_b()
        assert ing.entregar(id_, observaciones=[ficha]).json()["accepted"] == 1
        repetido = ing.entregar(id_, observaciones=[ficha]).json()
        assert repetido == {"accepted": 1, "rejected": []}
        from sqlalchemy import text

        with motor.connect() as cx:
            nuevas = cx.execute(
                text("SELECT count(*) FROM evaluation WHERE previous_evaluation_id = :a"),
                {"a": anterior.id},
            ).scalar_one()
            assert nuevas == 1
            assert cx.execute(text("SELECT count(*) FROM crawl_log")).scalar_one() == 1
            assert cx.execute(text("SELECT count(*) FROM worker_receipt")).scalar_one() == 1

        # una observación rechazada por el cargador en otro trabajo, con su recibo
        otro = ing.tomado(FICHA, tipo=TipoTrabajo.AMAZON, objetivo=str(UUID(int=8)))
        mala = t22._ficha("61.00", t22.T1.isoformat())
        del mala["extractedAt"]
        datos = ing.entregar(otro, observaciones=[mala]).json()
        assert datos["accepted"] == 0 and len(datos["rejected"]) == 1
        (recibo,) = adq.recibos(otro)
        assert recibo.motivo_rechazo == datos["rejected"][0]["reason"]
        # sin consulta: no cuenta
        tercero = ing.tomado(FICHA, tipo=TipoTrabajo.AMAZON, objetivo=str(UUID(int=9)))
        ing.entregar(tercero, outcome="ERROR", errorCode="ROBOTS_PROHIBE")
        assert len(adq.consultas(FICHA, t22.T1 - MIN, t22.T1 + MIN)) == 2
    finally:
        ingesta.dispose()
