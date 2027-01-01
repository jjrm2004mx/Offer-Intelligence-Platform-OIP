"""T81: Target y Walmart listos y apagados (DEC-365; CTR-35 §1; design.md §15 de la parte A).

La configuración de producción, el ``DISCOVER`` por SerpApi dentro del tope del día, la recepción de
lo descubierto con el ID de cada comercio, el tablero y MIG-0015. Datos sintéticos, sin red.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import test_migraciones as tm
import test_migraciones_integracion as ti
import test_t77_descubiertos as t77
from oip.adquisicion.planificador import (
    Catalogo,
    DescubiertoPendiente,
    Trabajo,
    TrabajoNuevo,
    planificar,
)
from oip.adquisicion.tipos import EstadoTrabajo, TipoTrabajo
from oip.configurable.catalogo import secciones
from oip.configuracion import ErrorConfiguracion, ModoAcceso, cargar_configuracion
from oip.persistencia.lectura._hoy import _consultas
from test_t64_configuracion import PRODUCCION

T, MIN, HOY = t77.T, t77.MIN, t77.HOY
AHORA = T.astimezone(dt.UTC)
NUEVOS = ("target", "walmart", "bestbuy")
CANONICA = {
    "target": "https://www.target.com/p/-/A-{}",
    "walmart": "https://www.walmart.com/ip/{}",
    "bestbuy": "https://www.bestbuy.com/product/marca-audifonos/ABC123/sku/{}",
}
SUBIR = "0014_solicitud_en_tablero:0015_descubiertos_comercios"
PAGINA = UUID(int=81)
motor = ti.motor


def _config(comercio: str = "target", *, reserva: int = 2, tope: int = 8, **cambios: Any):
    """Con ``comercio`` encendido, como quedaría tras el G5 de Jesús."""
    return t77._config(
        **{
            f"acquisition__discovery__{comercio}": {
                "categories": ["tools", "home_lighting"],
                "prefilter_min_discount_pct": 40,
                "urls": {},
                "source": "serpapi",
            },
            "acquisition__tracking__sources": {
                t77.HD: {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034"]},
                comercio: {
                    "via": "serpapi",
                    "daily_cap": tope,
                    "client_reserve": reserva,
                    "store_codes": ["1815"],
                },
            },
            f"retailers__{comercio}__active": True,
            f"retailers__{comercio}__terms_reviewed_on": HOY,
            f"retailers__{comercio}__access_mode": "api",
            **cambios,
        }
    )


def _doc(comercio: str, item: str = "90000001", **cambios: Any) -> dict[str, Any]:
    url = f"https://www.{comercio}.com/s?q=tools"
    canonica = CANONICA[comercio].format(item)
    producto = t77._producto(item, "249.00", "98.88", url=canonica, urlCanonica=canonica)
    datos = t77._doc([{**producto, **cambios}], fuente="api", comercio=comercio)
    datos["pagina"] |= {"url": url, "categoria": "tools", "tienda": "1815"}
    datos["idempotencyKey"] = f"{comercio}|{url}|2026-12-16T09:58-08:00"
    return datos


# --- Configuración --------------------------------------------------------------------------


def test_en_produccion_estan_listos_y_apagados():
    c = cargar_configuracion(PRODUCCION).contenido
    assert [k for k, r in c.retailers.items() if r.active] == [t77.HD]
    for comercio in NUEVOS:
        assert c.retailers[comercio].terms_reviewed_on is None
        # Target y Best Buy se descubren primero con su tarea de Chrome (DEC-379, DEC-380).
        esperada = "serpapi" if comercio == "walmart" else "external"
        assert c.acquisition.discovery[comercio].source == esperada
        assert c.acquisition.tracking.sources[comercio].store_codes
    vacio = planificar(Catalogo(), (), {}, AHORA, c, consultas_hoy={})
    assert not [n for n in vacio if n.comercio in NUEVOS]
    assert [x.comercio.codigo for x in _consultas((), c)] == [t77.HD]


def test_encenderlo_exige_el_modo_de_servicio_de_terceros():
    with pytest.raises(ErrorConfiguracion, match="retailers.target.access_mode"):
        _config(retailers__target__access_mode="http")


def test_descubrir_por_serpapi_exige_su_fuente():
    with pytest.raises(ErrorConfiguracion, match="acquisition.discovery.target.source"):
        _config(
            acquisition__tracking__sources={
                t77.HD: {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034"]}
            },
            retailers__target__active=False,
            retailers__target__access_mode="http",
        )


def test_el_tablero_dice_que_estan_apagados():
    c = cargar_configuracion(PRODUCCION).contenido
    seccion = next(s for s in secciones(c) if s.slug == "busqueda")
    textos = {g.titulo: g.texto for g in seccion.grupos}
    assert "La tarea de Chrome" in textos["Descubrir ofertas en Home Depot"]
    assert "encendido" not in textos["Descubrir ofertas en Home Depot"]
    assert "La tarea de Chrome" in textos["Descubrir ofertas en Target"]
    assert "Se usa cuando el comercio esté encendido." in textos["Descubrir ofertas en Walmart"]


# --- Planificador ---------------------------------------------------------------------------


def _hecho(tipo: TipoTrabajo, objetivo: str, creado: dt.datetime = AHORA) -> Trabajo:
    return Trabajo(
        id=f"{tipo.value}-{objetivo}",
        comercio="target",
        tipo=tipo,
        objetivo=objetivo,
        estado=EstadoTrabajo.HECHO,
        creado_en=creado,
        consulta=objetivo if tipo is TipoTrabajo.REQUEST else None,
    )


def _plan(cfg: Any, hechos: Any = (), descubiertos: int = 20) -> list[TrabajoNuevo]:
    catalogo = Catalogo(
        descubiertos=tuple(
            DescubiertoPendiente(
                "target", CANONICA["target"].format(90000001 + n), "tools", Decimal(90 - n)
            )
            for n in range(descubiertos)
        )
    )
    nuevos = planificar(catalogo, hechos, {}, AHORA, cfg.contenido, consultas_hoy={})
    return [n for n in nuevos if n.comercio == "target"]


def test_descubre_una_vez_al_dia_por_categoria_dentro_del_tope():
    cfg = _config()  # 8 al día, 2 para clientes
    nuevos = _plan(cfg)
    descubrir = [n for n in nuevos if n.tipo is TipoTrabajo.DISCOVER]
    assert [(n.objetivo, n.sucursal) for n in descubrir] == [
        ("tools", "1815"),
        ("home_lighting", "1815"),
    ]
    assert len([n for n in nuevos if n.tipo is TipoTrabajo.TRACK]) == 4
    # Lo ya pedido hoy cuenta y no se repite.
    hechos = [_hecho(TipoTrabajo.DISCOVER, c) for c in ("tools", "home_lighting")]
    otra = _plan(cfg, hechos)
    assert {n.tipo for n in otra} == {TipoTrabajo.TRACK} and len(otra) == 4
    ayer = [_hecho(TipoTrabajo.DISCOVER, "tools", AHORA - dt.timedelta(days=1))]
    assert len([n for n in _plan(cfg, ayer) if n.tipo is TipoTrabajo.DISCOVER]) == 2


def test_sin_cupo_no_descubre():
    hechos = [_hecho(TipoTrabajo.REQUEST, f"ZX{n}") for n in range(7)]
    assert [n.tipo for n in _plan(_config(), hechos)] == [TipoTrabajo.DISCOVER]
    assert _plan(_config(), [*hechos, _hecho(TipoTrabajo.REQUEST, "ZX8")]) == []


def test_inicio_cuenta_lo_descubierto():
    filas = [
        {"retailer": "target", "kind": k, "query": None, "target": "x", "extra": False}
        for k in ("DISCOVER", "TRACK", "RECHECK")
    ]
    hoy = {c.comercio.codigo: (c.usadas, c.tope) for c in _consultas(filas, _config().contenido)}
    assert hoy == {t77.HD: (0, 8), "target": (2, 8)}


def test_sin_consultas_en_uno_se_acaban_en_todos_los_del_mismo_servicio():
    """Comparten la cuenta de SerpApi (DEC-369)."""
    cfg = _config().contenido
    assert not any(c.agotadas for c in _consultas([], cfg))
    assert all(c.agotadas for c in _consultas([], cfg, {t77.HD}))
    assert not any(c.agotadas for c in _consultas([], cfg, {"amazon"}))  # Keepa es otra cuenta


# --- Recepción ------------------------------------------------------------------------------


@pytest.mark.parametrize("comercio", NUEVOS)
def test_lo_descubierto_pasa_a_seguimiento(comercio):
    ing = t77.Ingesta77(_config(comercio))
    r = ing.descubrir(_doc(comercio))
    assert (r.status_code, r.json()["aceptados"], r.json()["aTrack"]) == (200, 1, 1)
    assert ing.items()["90000001"]["url"] == CANONICA[comercio].format("90000001")
    ing.servicio.tick(T)
    (track,) = ing.tracks()
    assert (track.comercio, track.sucursal, track.categoria) == (comercio, "1815", "tools")


def test_el_discover_lleva_tienda_filtro_y_modo():
    ing = t77.Ingesta77(_config())
    ing.servicio.tick(T)
    assert ing.latir().status_code == 200
    trabajo = ing.post("/v1/trabajos/tomar", {"retailer": "target"}).json()
    assert (trabajo["kind"], trabajo["target"], trabajo["storeCode"], trabajo["accessMode"]) == (
        "DISCOVER",
        "tools",
        "1815",
        ModoAcceso.API.value,
    )
    assert trabajo["prefilter"]["minDiscountPct"] == 40


def test_apagado_en_la_configuracion_sin_fuente_no_se_recibe():
    assert t77.Ingesta77().descubrir(_doc("target")).status_code == 422


@pytest.mark.parametrize("item", ["1234", "1234567890123456", "A-90000001"])
def test_item_que_no_es_del_comercio_422(item):
    assert t77.Ingesta77(_config()).descubrir(_doc("target", item)).status_code == 422


def test_fuente_que_no_es_api_422():
    datos = _doc("target") | {"fuente": "navegador"}
    assert t77.Ingesta77(_config()).descubrir(datos).status_code == 422


def test_enlace_de_target_sin_su_prefijo_se_rechaza_solo():
    url = "https://www.target.com/p/90000001"
    r = t77.Ingesta77(_config()).descubrir(_doc("target", url=url))
    assert r.json()["aceptados"] == 0 and len(r.json()["rejected"]) == 1


def test_home_depot_sigue_con_nueve_digitos():
    producto = t77._producto("90000001", "249.00", "98.88")
    assert t77.Ingesta77().descubrir(productos=[producto]).status_code == 422


# --- MIG-0015 -------------------------------------------------------------------------------


def test_0015_solo_cambia_el_check_del_item():
    nuevo = "ADD CONSTRAINT ck_discovered_item_item_id_digitos CHECK (item_id ~ '^[0-9]{5,15}$')"
    viejo = "ADD CONSTRAINT ck_discovered_item_item_id_9_digitos CHECK (item_id ~ '^[0-9]{9}$')"

    def alter(sql: str) -> list[str]:
        return [s for s in tm._sentencias(sql) if s.startswith(("ALTER", "DELETE", "CREATE"))]

    assert alter(tm._sql(command.upgrade, SUBIR)) == [
        "ALTER TABLE discovered_item DROP CONSTRAINT ck_discovered_item_item_id_9_digitos",
        f"ALTER TABLE discovered_item {nuevo}",
    ]
    baja = alter(tm._sql(command.downgrade, ":".join(reversed(SUBIR.split(":")))))
    assert baja[0].startswith("DELETE FROM discovered_item WHERE item_id !~")
    assert baja[-1] == f"ALTER TABLE discovered_item {viejo}"


@pytest.mark.integracion
def test_0015_sube_baja_y_conserva_lo_de_home_depot(motor):
    ti._con_timescale(motor)
    ti._alembic(motor, command.upgrade, "head")
    pagina = text(
        "INSERT INTO discovery_page (id, idempotency_key, retailer, source, category, url, nao,"
        " store_code, seen_at, state, received_at, accepted, new_items, to_track, rejected)"
        " VALUES (:p, 'k', 'target', 'api', 'tools', 'u', 0, '1', now(), 'OK', now(), 2, 2, 0,"
        " '{}')"
    )
    producto = text(
        "INSERT INTO discovered_item (retailer, item_id, store_code, url, name, price_current,"
        " category, passes_prefilter, first_seen_at, last_seen_at, times_seen, last_page_id)"
        " VALUES (:c, :i, '1', 'u', 'n', 1, 'tools', false, now(), now(), 1, :p)"
    )
    with motor.begin() as c:
        c.execute(pagina, {"p": PAGINA})
        c.execute(
            producto,
            [
                {"c": "target", "i": "90000001", "p": PAGINA},
                {"c": "homedepot", "i": "1" * 9, "p": PAGINA},
            ],
        )
    ti._alembic(motor, command.downgrade, "0014_solicitud_en_tablero")
    with motor.connect() as c:
        assert c.execute(text("SELECT item_id FROM discovered_item")).scalars().all() == ["1" * 9]
    with pytest.raises(IntegrityError), motor.begin() as c:
        c.execute(producto, {"c": "target", "i": "90000001", "p": PAGINA})
    ti._alembic(motor, command.upgrade, "head")
