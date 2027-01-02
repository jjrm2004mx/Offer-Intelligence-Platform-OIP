"""T77 (77.1 y 77.2): guardar lo descubierto en el Core (DEC-355; CMP-84; CTR-24 §13.3; CTR-35).

``POST /v1/descubrimientos`` de ``oip-ingesta`` con ``TestClient`` sobre los repositorios en
memoria (y, en las pruebas ``integracion``, sobre PostgreSQL con TimescaleDB): páginas y
productos en TAB-28 y TAB-29, el filtro previo (A7), el ``ALTO`` (bitácora y aviso 🛑 sin pausa),
los ``TRACK`` por SerpApi del planificador (tope diario, orden de design.md §13.5, sin horario ni
tope de la fase 1 con ``access_mode: api``), la observación de SerpApi por el cargador de la
parte B (A8) con el enlace a su publicación, el mensaje 🛑 y la lista "Descubiertos" del tablero.

Datos **sintéticos** (productos, precios e IDs inventados; el dominio es el de la ficha de PAR-02
de las pruebas): ninguna prueba abre la red ni consulta un comercio (DEC-194).
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any
from urllib.parse import quote_plus
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import test_migraciones_integracion as ti
import test_t22_tester as t22
import test_t66_ingesta as t66
from config_v3 import configuracion_v3
from oip.adquisicion import EstadoTrabajo, Resultado, TipoTrabajo
from oip.adquisicion.planificador import (
    Catalogo,
    DescubiertoPendiente,
    PublicacionSeguida,
    Trabajo,
    planificar,
)
from oip.adquisicion.tipos import CODIGOS_SIN_CONSULTA, descuento_anunciado
from oip.avisos.mensajes import AvisoOperativo, mensaje_operativo
from oip.configuracion import ErrorConfiguracion, cargar_configuracion
from oip.lectura.formato import Momento
from oip.persistencia.adquisicion import ClaseAvisoAdquisicion, tablas
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria

T = t66.T  # miércoles 16 de diciembre, 10:00 en Tijuana
HOY = t66.HOY
MIN = dt.timedelta(minutes=1)
HD = "homedepot"
CANONICA = "https://www.homedepot.com/p/{}"
PAGINA = "https://www.homedepot.com/b/Tool-Savings/N-5yc1vZ1z1zuqf"
motor = ti.motor


def _config(**cambios: Any):
    base = {
        "acquisition__phase": 1,
        "acquisition__authorized_host": t66.EQUIPO,
        "acquisition__discovery__homedepot__source": "external",
        "acquisition__tracking__sources": {
            HD: {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034"]}
        },
        "retailers__homedepot__active": True,
        "retailers__homedepot__terms_reviewed_on": HOY,
        "retailers__homedepot__access_mode": "api",
    }
    juntos = {**base, **cambios}
    return configuracion_v3(**{k: v for k, v in juntos.items() if v is not ... or k not in base})


def _con_minimo(minimo: int, **cambios: Any):
    """Con ese descuento mínimo en Home Depot."""
    descubrimiento = {
        "categories": ["tools"],
        "prefilter_min_discount_pct": minimo,
        "urls": {},
        "source": "external",
        **cambios,
    }
    return _config(acquisition__discovery__homedepot=descubrimiento)


def _dos_comercios():
    otro = {"categories": ["tools"], "prefilter_min_discount_pct": 40, "urls": {}}
    return _config(acquisition__discovery__target=otro)


def _producto(item: str, antes: str | None, ahora: str, **cambios: Any) -> dict[str, Any]:
    datos = {
        "itemId": item,
        "modelo": f"MOD-{item[-3:]}",
        "nombre": f"Taladro sintetico {item}",
        "precioAnterior": antes,
        "precioActual": ahora,
        "url": f"https://www.homedepot.com/p/Taladro-Sintetico/{item}",
        "urlCanonica": CANONICA.format(item),
    }
    datos.update(cambios)
    return datos


def _doc(
    productos: list[dict[str, Any]] | None = None,
    *,
    estado: str = "OK",
    motivo: str | None = None,
    nao: int = 0,
    visto: dt.datetime = T - 2 * MIN,
    categoria_oip: str | None = "tools",
    **cambios: Any,
) -> dict[str, Any]:
    if productos is None:
        productos = [_producto("100000001", "249.00", "98.88")]
    url = f"{PAGINA}?Nao={nao}"
    visto_texto = visto.isoformat(timespec="seconds")
    datos: dict[str, Any] = {
        "schema": "oip-descubrimiento/1",
        "fuente": "navegador",
        "comercio": HD,
        "pagina": {
            "categoria": "tool-deals",
            "url": url,
            "nao": nao,
            "tienda": "1034",
            "vistoEn": visto_texto,
            "estado": estado,
            "motivo": motivo,
            "categoriaOip": categoria_oip,
        },
        "productos": productos if estado == "OK" else [],
        "idempotencyKey": f"{HD}|{url}|{visto_texto[:16]}{visto_texto[19:]}",
    }
    datos.update(cambios)
    return datos


class Ingesta77(t66.Ingesta):
    def __init__(self, config=None) -> None:
        super().__init__(_config() if config is None else config)

    def descubrir(self, cuerpo: Any = None, **kw: Any):
        return self.post("/v1/descubrimientos", _doc(**kw) if cuerpo is None else cuerpo)

    def items(self) -> dict[str, dict[str, Any]]:
        return {f["item_id"]: f for f in self.adq.filas(tablas.discovered_item)}

    def tracks(self) -> list[Any]:
        return [t for t in self.adq.trabajos_abiertos() if t.tipo is TipoTrabajo.TRACK]


@pytest.fixture
def ing() -> Ingesta77:
    return Ingesta77()


# --- Configuración (CTR-23 siguiente; DEC-355) ----------------------------------------------


def test_la_configuracion_de_produccion_trae_la_fuente_externa_y_el_g5_de_home_depot():
    cfg = cargar_configuracion(t66.Path(__file__).parent.parent / "config" / "oip-config.yaml")
    contenido = cfg.contenido
    externo = contenido.acquisition.tracking.sources[HD]
    assert (externo.via, externo.daily_cap, externo.store_codes) == ("serpapi", 12, ("1034",))
    assert externo.client_reserve == 4  # T76: solo para búsquedas de cliente
    assert contenido.acquisition.discovery[HD].source == "external"
    # access_mode y active los cambió Jesús (G5 del 2026-12-16, DEC-195).
    assert contenido.retailers[HD].active is True
    assert contenido.retailers[HD].access_mode.value == "api"
    assert contenido.acquisition.discovery[HD].prefilter_min_discount_pct == 25  # DEC-382


@pytest.mark.parametrize(
    ("cambios", "ruta"),
    [
        ({"retailers__homedepot__access_mode": "browser"}, "retailers.homedepot.access_mode"),
        (
            {"acquisition__tracking__sources": {}, "retailers__homedepot__active": False},
            "retailers.homedepot.access_mode",
        ),
        (
            {"acquisition__tracking__sources": {"walmart-x": {"via": "serpapi", "daily_cap": 8,
                                                              "store_codes": ["1"]}}},
            "acquisition.tracking.sources.walmart-x",
        ),
        (
            {"acquisition__tracking__sources": {HD: {"via": "bigbox", "daily_cap": 8,
                                                     "store_codes": ["1034"]}}},
            "acquisition.tracking.sources.homedepot.via",
        ),
        (
            {"acquisition__tracking__sources": {HD: {"via": "serpapi", "daily_cap": 8,
                                                     "store_codes": []}}},
            "acquisition.tracking.sources.homedepot.store_codes",
        ),
        ({"acquisition__discovery__homedepot__source": "worker"},
         "acquisition.discovery.homedepot.source"),
    ],
)  # fmt: skip
def test_configuracion_incoherente_se_rechaza_con_la_ruta(cambios, ruta):
    with pytest.raises(ErrorConfiguracion) as error:
        _config(**cambios)
    assert ruta in str(error.value)


# --- POST /v1/descubrimientos (77.1) ---------------------------------------------------------


def test_sin_token_401(ing):
    r = ing.post("/v1/descubrimientos", _doc(), token=None)
    assert (r.status_code, r.content) == (401, b"")
    assert ing.items() == {}


def test_documento_valido_guarda_la_pagina_y_los_productos(ing):
    r = ing.descubrir(
        productos=[
            _producto("100000001", "249.00", "98.88"),
            _producto("100000002", None, "59.97", modelo=None),
        ]
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"aceptados": 2, "nuevos": 2, "aTrack": 1, "rejected": []}
    (pagina,) = ing.adq.filas(tablas.discovery_page)
    assert (pagina["state"], pagina["store_code"], pagina["nao"]) == ("OK", "1034", 0)
    assert (pagina["source"], pagina["category"], pagina["oip_category"]) == (
        "navegador",
        "tool-deals",
        "tools",
    )
    items = ing.items()
    uno = items["100000001"]
    assert uno["url"] == CANONICA.format("100000001")  # la canónica, no la de la tarjeta
    assert (uno["price_was"], uno["price_current"]) == (Decimal("249.00"), Decimal("98.88"))
    assert (uno["times_seen"], uno["passes_prefilter"], uno["listing_id"]) == (1, True, None)
    assert items["100000002"]["model"] is None
    assert items["100000002"]["passes_prefilter"] is False  # sin precio anterior


def test_repetido_responde_lo_mismo_sin_volver_a_contar(ing):
    primera = ing.descubrir()
    segunda = ing.descubrir()
    assert segunda.status_code == 200
    assert segunda.json() == primera.json()
    assert len(ing.adq.filas(tablas.discovery_page)) == 1
    assert ing.items()["100000001"]["times_seen"] == 1


def test_otra_vista_suma_una_vez_y_guarda_el_ultimo_precio(ing):
    ing.descubrir(visto=T - 30 * MIN)
    r = ing.descubrir(
        productos=[_producto("100000001", "249.00", "89.00")], nao=24, visto=T - 2 * MIN
    )
    assert r.json() == {"aceptados": 1, "nuevos": 0, "aTrack": 1, "rejected": []}
    uno = ing.items()["100000001"]
    assert (uno["times_seen"], uno["price_current"]) == (2, Decimal("89.00"))
    assert (uno["first_seen_at"], uno["last_seen_at"]) == (
        (T - 30 * MIN).astimezone(dt.UTC),
        (T - 2 * MIN).astimezone(dt.UTC),
    )
    # una vista más vieja que llega tarde cuenta, pero no cambia el último precio
    ing.descubrir(productos=[_producto("100000001", "249.00", "120.00")], nao=48,
                  visto=T - 60 * MIN)  # fmt: skip
    uno = ing.items()["100000001"]
    assert (uno["times_seen"], uno["price_current"]) == (3, Decimal("89.00"))
    assert uno["first_seen_at"] == (T - 60 * MIN).astimezone(dt.UTC)


@pytest.mark.scenario("A7")
def test_a7_el_taladro_al_60_3_pasa_a_track_y_el_del_30_no(ing):
    # 60.3%: 249.00 → 98.88 (descuento anunciado sin redondear); 30%: 100.00 → 70.00
    assert round(descuento_anunciado(Decimal("249.00"), Decimal("98.88")), 1) == Decimal("60.3")
    r = ing.descubrir(
        productos=[
            _producto("100000001", "249.00", "98.88"),
            _producto("100000002", "100.00", "70.00"),
        ]
    )
    assert r.json()["aTrack"] == 1
    ing.servicio.tick(T)
    (track,) = ing.tracks()
    assert (track.objetivo, track.sucursal, track.categoria) == (
        CANONICA.format("100000001"),
        "1034",
        "tools",
    )


def test_sin_categoria_ni_la_de_omision_no_pasa_a_track(ing):
    r = ing.descubrir(categoria_oip=None, productos=[_producto("100000003", "500.00", "99.00")])
    assert r.json() == {"aceptados": 1, "nuevos": 1, "aTrack": 1, "rejected": []}
    assert ing.items()["100000003"]["passes_prefilter"] is True
    ing.servicio.tick(T)
    assert ing.tracks() == []


def test_una_categoria_que_serpapi_no_busca_tambien_pasa(ing):
    ing.descubrir(categoria_oip="toys", productos=[_producto("100000004", "500.00", "99.00")])
    ing.servicio.tick(T)
    assert [t.categoria for t in ing.tracks()] == ["toys"]


def test_pagina_de_150_productos_entra_completa_y_una_de_151_no(ing):
    """DEC-393: las ofertas del día pasan de 48."""
    productos = [_producto(f"100000{i:03}", "249.00", "98.88") for i in range(151)]
    r = ing.descubrir(productos=productos)
    assert (r.status_code, r.json()["field"]) == (422, "productos")
    r = ing.descubrir(productos=productos[:150])
    assert r.json()["aceptados"] == 150 and len(ing.items()) == 150


def test_producto_con_url_de_otro_item_se_rechaza_solo(ing):
    r = ing.descubrir(
        productos=[
            _producto("100000001", "249.00", "98.88"),
            _producto("100000005", "249.00", "98.88", urlCanonica=CANONICA.format("999999999")),
        ]
    )
    assert r.json()["rejected"] == [{"itemId": "100000005", "reason": "URL DISTINTA DEL ITEM"}]
    assert set(ing.items()) == {"100000001"}
    assert ing.descubrir().json() == r.json()  # la repetición devuelve también el rechazo


def _quitar(datos: dict[str, Any], ruta: str) -> dict[str, Any]:
    nodo = datos
    *padres, hoja = ruta.split(".")
    for p in padres:
        nodo = nodo[int(p)] if isinstance(nodo, list) else nodo[p]
    del nodo[hoja]
    return datos


@pytest.mark.parametrize(
    ("cambiar", "campo"),
    [
        (lambda d: d.update(extra=1), "campo desconocido"),
        (lambda d: d["pagina"].update(html="<p>"), "pagina.campo desconocido"),
        (lambda d: d["productos"][0].update(cookie="x"), "productos.0.campo desconocido"),
        (lambda d: d.update(schema="oip-descubrimiento/2"), "schema"),
        (lambda d: d.update(fuente="hoja"), "fuente"),
        (lambda d: d.update(comercio="walmart"), "comercio"),
        (lambda d: d["pagina"].update(url="https://evil.example/b/x"), "pagina.url"),
        (lambda d: d["pagina"].update(nao=1.0), "pagina.nao"),
        (lambda d: d["pagina"].update(vistoEn="2026-12-16T09:58:00"), "pagina.vistoEn"),
        (lambda d: d["pagina"].update(vistoEn="2026-12-16T11:00:00-08:00"), "pagina.vistoEn"),
        (lambda d: d["pagina"].update(estado="ROTA"), "pagina.estado"),
        (lambda d: d["pagina"].update(motivo="CAPTCHA"), "pagina.motivo"),
        (lambda d: d["pagina"].update(categoriaOip="ferreteria"), "pagina.categoriaOip"),
        (lambda d: d.update(productos=[]), "productos"),
        (lambda d: d["productos"].append(dict(d["productos"][0])), "productos.itemId"),
        (lambda d: d["productos"][0].update(itemId="12345"), "productos.0.itemId"),
        (lambda d: d["productos"][0].update(precioActual=98.88), "productos.0.precioActual"),
        (lambda d: d["productos"][0].update(precioActual="$98.88"), "productos.0.precioActual"),
        (lambda d: d["productos"][0].update(precioActual="98.888"), "productos.0.precioActual"),
        (lambda d: d["productos"][0].update(precioActual="0"), "productos.0.precioActual"),
        (lambda d: d["productos"][0].update(nombre="a\nb"), "productos.0.nombre"),
        (lambda d: _quitar(d, "productos.0.urlCanonica"), "productos.0.urlCanonica"),
        (lambda d: d.update(idempotencyKey="otra|clave|2026"), "idempotencyKey"),
    ],
)
def test_documento_invalido_422_con_el_campo_y_sin_guardar(ing, cambiar, campo):
    datos = _doc()
    cambiar(datos)
    r = ing.descubrir(datos)
    assert r.status_code == 422, r.text
    assert r.json() == {"error": "CUERPO INVÁLIDO", "field": campo}
    assert ing.adq.filas(tablas.discovery_page) == ()


def test_numero_decimal_en_un_monto_es_invalido_aunque_parezca_texto(ing):
    crudo = json.dumps(_doc()).replace('"98.88"', "98.88").encode()
    r = ing.post("/v1/descubrimientos", crudo=crudo)
    assert r.json()["field"] == "productos.0.precioActual"


def test_vacia_guarda_la_pagina_sin_productos(ing):
    r = ing.descubrir(estado="VACIA", nao=1344)
    assert r.json() == {"aceptados": 0, "nuevos": 0, "aTrack": 0, "rejected": []}
    (pagina,) = ing.adq.filas(tablas.discovery_page)
    assert (pagina["state"], pagina["reason"]) == ("VACIA", None)


def test_alto_deja_bitacora_y_aviso_sin_pausar_el_comercio(ing):
    r = ing.descubrir(estado="ALTO", motivo="CAPTCHA")
    assert r.status_code == 200, r.text
    (fila,) = ing.bitacora()
    assert (fila["crawl_job_id"], fila["outcome"], fila["access_mode"], fila["error_code"]) == (
        None,
        "BLOQUEADA",
        "navegador",
        "CAPTCHA",
    )
    (aviso,) = ing.adq.avisos(clase=ClaseAvisoAdquisicion.DESCUBRIMIENTO_ALTO)
    assert (aviso.comercio, aviso.motivo, aviso.levantado_en) == (HD, "CAPTCHA", T)
    # diez ALTO no son una tasa de bloqueo: el comercio no se pausa (el TRACK va por SerpApi)
    for n in range(1, 11):
        ing.descubrir(estado="ALTO", motivo="ACCESO_NEGADO", nao=24 * n)
    assert ing.servicio.tick(T).pausados == ()
    assert ing.adq.pausas(HD) == ()
    assert ing.adq.consultas(HD, T - 60 * MIN, T) == ()


def test_alto_de_una_api_avisa_sin_bitacora_de_navegador(ing):
    ing.descubrir(estado="ALTO", motivo="OTRO", fuente="api")
    assert ing.bitacora() == []
    assert len(ing.adq.avisos(clase=ClaseAvisoAdquisicion.DESCUBRIMIENTO_ALTO)) == 1


# --- Planificador: TRACK por SerpApi (77.1) --------------------------------------------------


def test_sin_discover_para_un_comercio_con_fuente_externa(ing):
    ing.servicio.tick(T)
    assert [t for t in ing.adq.trabajos_abiertos() if t.tipo is TipoTrabajo.DISCOVER] == []
    sin_fuente = t66.Ingesta(_config(**{"acquisition__discovery__homedepot__source": ...}))
    sin_fuente.servicio.tick(T)
    assert {t.tipo for t in sin_fuente.adq.trabajos_abiertos()} == {TipoTrabajo.DISCOVER}


def _diez(ing: Ingesta77) -> None:
    # 10 productos que pasan: de 41% a 50% de descuento anunciado
    productos = [_producto(f"20000000{n}", "100.00", f"{59 - n}.00") for n in range(10)]
    ing.descubrir(productos=productos)


def test_track_por_serpapi_dentro_del_tope_diario_y_de_mayor_descuento(ing):
    _diez(ing)
    ing.servicio.tick(T)
    tracks = ing.tracks()
    assert len(tracks) == 8  # daily_cap
    elegidos = {t.objetivo for t in tracks}
    assert CANONICA.format("200000000") not in elegidos  # 41%: el de menor descuento
    assert CANONICA.format("200000001") not in elegidos
    ing.servicio.tick(T + MIN)
    assert len(ing.tracks()) == 8  # ni repetidos ni más que el tope en el día
    # al día siguiente hay cupo otra vez para los que faltan
    ing.servicio.tick(T + dt.timedelta(days=1))
    assert len(ing.tracks()) == 10


def test_tomar_da_el_track_con_su_categoria_y_access_mode_api(ing):
    ing.descubrir()
    ing.servicio.tick(T)
    assert ing.latir().status_code == 200
    r = ing.post("/v1/trabajos/tomar", {"retailer": HD})
    assert r.status_code == 200, r.text
    trabajo = r.json()
    assert trabajo["kind"] == "TRACK"
    assert trabajo["target"] == CANONICA.format("100000001")
    assert trabajo["storeCode"] == "1034"
    assert trabajo["accessMode"] == "api"
    assert trabajo["prefilter"] == {"minDiscountPct": 40, "brands": None, "categories": ["tools"]}


def test_con_access_mode_api_no_hay_horario_ni_tope_de_la_fase_1():
    noche = dt.datetime(2026, 12, 16, 23, 30, tzinfo=t66.TIJUANA)  # fuera de 08:00-22:00
    ing = Ingesta77(_config(**{"acquisition__phase1__daily_cap": 1}))
    ing.ahora = noche
    ing.descubrir(visto=noche - 2 * MIN)
    ing.servicio.tick(noche)
    assert len(ing.tracks()) == 1
    assert ing.latir().status_code == 200
    assert ing.post("/v1/trabajos/tomar", {"retailer": HD}).status_code == 200


def test_resultados_con_api_no_cuentan_en_la_tasa_ni_en_el_tope(ing):
    _diez(ing)
    ing.servicio.tick(T)
    assert ing.latir().status_code == 200
    for _ in range(8):
        r = ing.post("/v1/trabajos/tomar", {"retailer": HD})
        id_ = r.json()["crawlJobId"]
        ing.entregar(id_, "BLOQUEADA", accessMode="api", errorCode="API_LIMITE")
    assert ing.adq.pausas(HD) == ()
    assert ing.adq.consultas(HD, T - 60 * MIN, T) == ()
    assert {f["access_mode"] for f in ing.bitacora()} == {"api"}


@pytest.mark.parametrize("codigo", ["PRESUPUESTO_AGOTADO", "RESERVADO_CLIENTES"])
def test_presupuesto_agotado_falla_sin_reintento_y_vuelve_otro_dia(ing, codigo):
    assert codigo in CODIGOS_SIN_CONSULTA
    ing.descubrir()
    ing.servicio.tick(T)
    assert ing.latir().status_code == 200
    id_ = ing.post("/v1/trabajos/tomar", {"retailer": HD}).json()["crawlJobId"]
    r = ing.entregar(id_, "ERROR", accessMode="api", errorCode=codigo)
    assert r.status_code == 200
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.FALLIDO
    ing.servicio.tick(T + MIN)
    assert ing.tracks() == []  # hoy ya se pidió
    ing.servicio.tick(T + dt.timedelta(days=1))
    assert [t.objetivo for t in ing.tracks()] == [CANONICA.format("100000001")]


def test_orden_de_design_13_5_y_sin_categoria_no_hay_track():
    cfg = _config(**{"acquisition__tracking__sources": {
        HD: {"via": "serpapi", "daily_cap": 4, "store_codes": ["1034"]}}}).contenido  # fmt: skip
    ahora = T.astimezone(dt.UTC)
    viejo = ahora - dt.timedelta(hours=48)
    reciente = ahora - dt.timedelta(hours=30)
    catalogo = Catalogo(
        publicaciones=(
            PublicacionSeguida(HD, CANONICA.format("300000001"), reciente, "1034", "tools"),
            PublicacionSeguida(HD, CANONICA.format("300000002"), viejo, "1034", "tools"),
            PublicacionSeguida(HD, CANONICA.format("300000003"), reciente, "1034", "tools", True),
            PublicacionSeguida(HD, CANONICA.format("300000004"), viejo, "1034", None),
            PublicacionSeguida(HD, CANONICA.format("300000005"), ahora, "1034", "tools", True),
        ),
        descubiertos=(DescubiertoPendiente(HD, CANONICA.format("300000009"), "tools",
                                           Decimal("45")),),
    )  # fmt: skip
    nuevos = planificar(catalogo, (), {}, ahora, cfg, consultas_hoy={})
    assert [(n.tipo, n.objetivo[-9:]) for n in nuevos if n.comercio == HD] == [
        (TipoTrabajo.TRACK, "300000009"),  # (1) descubierto nuevo
        (TipoTrabajo.TRACK, "300000003"),  # (2) oportunidad abierta con dato de 24 h o más
        (TipoTrabajo.TRACK, "300000002"),  # (3) las demás, la de dato más viejo primero
        (TipoTrabajo.TRACK, "300000001"),
    ]  # 300000004 sin category; 300000005 con dato de hoy


def test_client_reserve_aparta_busquedas_que_el_seguimiento_no_gasta():
    """T76: con ``daily_cap`` 8 y ``client_reserve`` 3, el seguimiento pide 5 al día."""
    ing = Ingesta77(_config(**{"acquisition__tracking__sources": {
        HD: {"via": "serpapi", "daily_cap": 8, "client_reserve": 3,
             "store_codes": ["1034"]}}}))  # fmt: skip
    _diez(ing)
    ing.servicio.tick(T)
    assert len(ing.tracks()) == 5
    ing.servicio.tick(T + MIN)
    assert len(ing.tracks()) == 5  # la reserva no se libera en el día


@pytest.mark.parametrize(("pedidos", "tracks"), [(0, 5), (2, 5), (3, 5), (4, 4), (8, 0)])
def test_los_request_gastan_primero_la_reserva(pedidos, tracks):
    cfg = _config(**{"acquisition__tracking__sources": {
        HD: {"via": "serpapi", "daily_cap": 8, "client_reserve": 3,
             "store_codes": ["1034"]}}}).contenido  # fmt: skip
    ahora = T.astimezone(dt.UTC)
    catalogo = Catalogo(
        descubiertos=tuple(
            DescubiertoPendiente(HD, CANONICA.format(f"40000000{n}"), "tools", Decimal(50 - n))
            for n in range(10)
        )
    )
    hechos = [
        Trabajo(
            id=f"pedido-{n}",
            comercio=HD,
            tipo=TipoTrabajo.REQUEST,
            objetivo=f"ZX{n}",
            estado=EstadoTrabajo.HECHO,
            creado_en=ahora,
            busqueda=1,
            consulta=f"ZX{n}",
        )
        for n in range(pedidos)
    ]
    nuevos = planificar(catalogo, hechos, {}, ahora, cfg, consultas_hoy={})
    assert len([n for n in nuevos if n.tipo is TipoTrabajo.TRACK]) == tracks


@pytest.mark.parametrize("reserva", [8, 9, -1, "3"])
def test_client_reserve_invalida(reserva):
    with pytest.raises(ValueError, match="client_reserve"):
        _config(**{"acquisition__tracking__sources": {
            HD: {"via": "serpapi", "daily_cap": 8, "client_reserve": reserva,
                 "store_codes": ["1034"]}}})  # fmt: skip


# --- Observación de SerpApi por el cargador y enlace (77.2) ----------------------------------


def _obs_serpapi(item: str, **cambios: Any) -> dict[str, Any]:
    """Observación 3.1 como la arma el Worker desde ``home_depot_product`` (design.md §13.4)."""
    datos = t22._obs(
        HD,
        CANONICA.format(item),
        "98.88",
        (T - MIN).isoformat(),
        {"title": f"Taladro sintetico {item}", "brand": "MarcaT77", "model": f"MOD-{item[-3:]}"},
        t22.GTIN_TALADRO,
        price={"current": "98.88", "was": "249.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 5, "scope": "store"},
        purchaseMode="tienda",
        storeCode="1034",
        extractionMethod="serpapi:home_depot_product",
        idempotencyKey=f"t77-{item}",
    )
    datos.update(cambios)
    return datos


@pytest.mark.scenario("A8")
def test_a8_la_observacion_de_serpapi_pasa_por_el_cargador_y_enlaza_el_descubierto(ing):
    ing.descubrir()
    ing.servicio.tick(T)
    assert ing.latir().status_code == 200
    id_ = ing.post("/v1/trabajos/tomar", {"retailer": HD}).json()["crawlJobId"]
    r = ing.entregar(id_, "OK", [_obs_serpapi("100000001")], accessMode="api")
    assert r.status_code == 200, r.text
    assert r.json() == {"accepted": 1, "rejected": []}
    (publicacion,) = ing.base.filas(t66.tablas_b.listing)
    # B guarda la URL canónica sin "www." (url_canonica); el enlace las compara canonizadas
    assert (publicacion["canonical_url"], publicacion["store_code"]) == (
        "https://homedepot.com/p/100000001",
        "1034",
    )
    (disponible,) = ing.base.filas(t66.tablas_b.availability_observation)
    assert disponible["state"] == "in_stock"
    assert ing.items()["100000001"]["listing_id"] == publicacion["id"]
    assert ing.adq.leer_trabajo(id_).estado is EstadoTrabajo.HECHO
    assert ing.adq.descubiertos_pendientes() == ()
    # el producto ya se sigue como publicación: el siguiente día va por (2) o (3), no por (1)
    ing.servicio.tick(T + dt.timedelta(days=1))
    (track,) = ing.tracks()
    assert (track.objetivo, track.categoria) == ("https://homedepot.com/p/100000001", "tools")


def test_no_encontrada_no_se_vuelve_a_pedir(ing):
    ing.descubrir()
    ing.servicio.tick(T)
    assert ing.latir().status_code == 200
    id_ = ing.post("/v1/trabajos/tomar", {"retailer": HD}).json()["crawlJobId"]
    ing.entregar(id_, "OK", [], accessMode="api", errorCode="NO_ENCONTRADA")
    ing.servicio.tick(T + dt.timedelta(days=1))
    assert ing.tracks() == []


# --- Aviso 🛑 y tablero (77.2) ----------------------------------------------------------------


def test_mensaje_del_descubrimiento_detenido():
    texto = mensaje_operativo(
        AvisoOperativo("DESCUBRIMIENTO_ALTO", comercio=HD, motivo="CAPTCHA"),
        url_tablero="https://oip.ejemplo.test",
    )
    assert texto.splitlines()[0] == "🛑 <b>Descubrimiento detenido</b> · Home Depot"
    assert "no soy un robot" in texto
    assert "oip-worker descubrimiento reanudar --por &lt;nombre&gt;" in texto
    with pytest.raises(ValueError):
        mensaje_operativo(
            AvisoOperativo("DESCUBRIMIENTO_ALTO", comercio=HD),
            url_tablero="https://oip.ejemplo.test",
        )


def test_oip_avisos_manda_el_alto_como_operativo(ing):
    ing.descubrir(estado="ALTO", motivo="TIENDA_DISTINTA")
    (pendiente,) = ing.adq.avisos(pendientes=True)
    assert pendiente.clase is ClaseAvisoAdquisicion.DESCUBRIMIENTO_ALTO
    assert pendiente.motivo == "TIENDA_DISTINTA"


def test_lista_descubiertos_en_la_lectura_y_la_api(ing):
    ing.descubrir(
        productos=[
            _producto("100000001", "249.00", "98.88"),
            _producto("100000002", "100.00", "70.00"),
        ]
    )
    ing.descubrir(
        categoria_oip=None,
        nao=24,
        productos=[_producto("100000003", None, "9.97"), _producto("100000004", "90.00", "9.00")],
    )
    ing.servicio.tick(T)
    lectura = ConsultasLecturaMemoria(ing.base, ing.config, "America/Tijuana", adquisicion=ing.adq)
    assert {d.item_id for d in lectura.descubiertos(T)} == {"100000001", "100000004"}
    filas = {d.item_id: d for d in lectura.descubiertos(T, todos=True)}
    assert filas["100000001"].seguimiento.texto == "En seguimiento"
    assert filas["100000001"].descuento.texto.startswith("60.3")
    assert filas["100000002"].seguimiento.texto == "No llega al descuento mínimo"
    assert filas["100000004"].seguimiento.texto == "Sin categoría de OIP: no se evalúa"
    assert filas["100000003"].descuento is None
    assert lectura.descubiertos(T - dt.timedelta(hours=1)) == ()
    assert ConsultasLecturaMemoria(ing.base, ing.config, "America/Tijuana").descubiertos(T) == ()


def _fila(comercio: str, n: int, visto: dt.datetime) -> dict[str, Any]:
    return {
        "retailer": comercio, "item_id": str(100000000 + n), "store_code": "1", "url": "https://x",
        "model": None, "name": f"Artículo {n}", "price_was": Decimal("99.70"),
        "price_current": Decimal("9.97"),
        "category": "x", "oip_category": None, "passes_prefilter": False, "first_seen_at": visto,
        "last_seen_at": visto, "times_seen": 1, "listing_id": None,
    }  # fmt: skip


def test_el_comercio_que_mas_lee_no_saca_a_los_demas(monkeypatch):
    from oip.persistencia.lectura import _descubiertos

    monkeypatch.setattr(_descubiertos, "MAX_DESCUBIERTOS", 3)
    filas = [_fila(HD, n, T - n * MIN) for n in range(5)]
    filas += [_fila("target", 50 + n, T - (60 + n) * MIN) for n in range(2)]
    lista = _descubiertos.armar(
        filas, (), lambda m: Momento.desde(m, "UTC", T), _dos_comercios().contenido
    )
    assert [d.item_id for d in lista] == [
        "100000000", "100000001", "100000002", "100000050", "100000051",
    ]  # fmt: skip


def test_pantalla_y_api_descubiertos(ing, tmp_path):
    from oip.web.acceso import Acceso, generar_token, linea_usuario
    from oip.web.ajustes import AjustesWeb
    from oip.web.app import crear_app as crear_web
    from test_t42_api import ENTORNO, secretos_en

    ing.descubrir()
    lectura = ConsultasLecturaMemoria(ing.base, ing.config, "America/Tijuana", adquisicion=ing.adq)
    token, linea_token = generar_token("lector")
    secretos_en(tmp_path, (linea_usuario("ana", "clave-sintetica-9f3"), token, linea_token))
    ajustes = AjustesWeb.desde_entorno(ENTORNO)
    reloj = lambda: T  # noqa: E731
    acceso = Acceso.desde_archivos(tmp_path, ajustes, reloj)
    zona = ZoneInfo("America/Tijuana")
    web = crear_web(lectura, ajustes, acceso, reloj, zona=zona, dominio_amazon="tienda.example")
    cliente = TestClient(web, headers={"Authorization": f"Bearer {token}"})
    api = cliente.get("/api/v1/descubiertos")
    assert api.status_code == 200, api.text
    (fila,) = api.json()["filas"]
    assert (fila["item_id"], fila["precio_actual"]["texto"]) == ("100000001", "$98.88")
    html = cliente.get("/descubiertos")
    assert html.status_code == 200
    assert 'data-item="100000001"' in html.text
    # Google y Amazon a la vista en cada producto (DEC-390), por modelo.
    buscado = quote_plus(fila["modelo"] or fila["nombre"])
    assert f'href="https://www.google.com/search?q={buscado}"' in html.text
    assert f'href="https://www.tienda.example/s?k={buscado}"' in html.text


# --- PostgreSQL (integración) -----------------------------------------------------------------


@pytest.mark.integracion
def test_postgres_guarda_repite_enlaza_y_lista_igual_que_memoria(motor):
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
    from oip.persistencia.repositorios import RepositorioPostgres

    ti._alembic(motor, ti.command.upgrade, "head")
    base = RepositorioPostgres(motor)
    adq = RepositorioAdquisicionPostgres(motor)
    pg = t66.Ingesta(_config(), base=base, adq=adq)
    pg.__class__ = Ingesta77
    assert pg.descubrir().json() == {"aceptados": 1, "nuevos": 1, "aTrack": 1, "rejected": []}
    assert pg.descubrir().json()["nuevos"] == 1  # repetida: la misma respuesta
    pg.descubrir(productos=[_producto("100000001", "249.00", "89.00")], nao=24,
                 visto=T - MIN)  # fmt: skip
    pg.descubrir(estado="ALTO", motivo="CAPTCHA", nao=48)
    (pendiente,) = adq.descubiertos_pendientes()
    assert pendiente.url == CANONICA.format("100000001")
    assert pendiente.descuento == descuento_anunciado(Decimal("249.00"), Decimal("89.00"))
    assert adq.consultas(HD, T - 60 * MIN, T + MIN) == ()
    pg.servicio.tick(T)
    assert pg.latir().status_code == 200
    trabajo = pg.post("/v1/trabajos/tomar", {"retailer": HD}).json()
    assert trabajo["prefilter"]["categories"] == ["tools"]
    r = pg.entregar(trabajo["crawlJobId"], "OK", [_obs_serpapi("100000001")], accessMode="api")
    assert r.json() == {"accepted": 1, "rejected": []}, r.text
    assert adq.descubiertos_pendientes() == ()
    lectura = ConsultasLecturaPostgres(motor, pg.config, "America/Tijuana")
    (fila,) = lectura.descubiertos(T + MIN)
    assert (fila.veces, fila.seguimiento.texto, fila.precio_actual.valor) == (
        2,
        "Con observación",
        Decimal("89.00"),
    )
    (aviso,) = adq.avisos(clase=ClaseAvisoAdquisicion.DESCUBRIMIENTO_ALTO)
    assert aviso.motivo == "CAPTCHA"


@pytest.mark.integracion
def test_postgres_aplica_el_tope_por_comercio(motor, monkeypatch):
    from oip.persistencia.lectura import _descubiertos
    from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres

    ti._alembic(motor, ti.command.upgrade, "head")
    pagina = UUID(int=7)
    filas = [_fila(HD, n, T - n * MIN) for n in range(5)]
    filas += [_fila("target", 50 + n, T - (60 + n) * MIN) for n in range(2)]
    with motor.begin() as c:
        c.execute(
            tablas.discovery_page.insert().values(
                id=pagina, retailer=HD, category="x", url="https://x", nao=0, store_code="1",
                seen_at=T, state="OK", source="navegador", idempotency_key="x", received_at=T,
                accepted=0, new_items=0, to_track=0, rejected=[],
            )
        )  # fmt: skip
        c.execute(tablas.discovered_item.insert(), [{**f, "last_page_id": pagina} for f in filas])
    monkeypatch.setattr(_descubiertos, "MAX_DESCUBIERTOS", 3)
    lista = ConsultasLecturaPostgres(motor, _dos_comercios(), "America/Tijuana").descubiertos(T)
    assert [d.item_id for d in lista] == [
        "100000000", "100000001", "100000002", "100000050", "100000051",
    ]  # fmt: skip


def test_resultado_tipos_siguen_en_el_contrato():
    assert {r.value for r in Resultado} == {"OK", "ERROR", "BLOQUEADA"}
    assert UUID(int=1)  # sin red ni comercios
