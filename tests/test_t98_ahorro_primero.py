"""T98 (DEC-383): SerpApi confirma primero lo que más dólares ahorra, sin importar el comercio."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import pytest

import test_t77_descubiertos as t77
import test_t81_otros_comercios as t81
from oip.adquisicion.planificador import (
    Catalogo,
    DescubiertoPendiente,
    PublicacionSeguida,
    planificar,
)
from oip.adquisicion.servicio import ServicioAdquisicion
from oip.adquisicion.tipos import TipoTrabajo
from oip.persistencia.adquisicion._catalogo import pendientes
from oip.persistencia.adquisicion.memoria import RepositorioAdquisicionMemoria

HD, TARGET, AHORA = t77.HD, "target", t81.AHORA


def _hd(item: str, ahorro: int, descuento: int) -> DescubiertoPendiente:
    url = t77.CANONICA.format(item)
    return DescubiertoPendiente(HD, url, "tools", Decimal(descuento), Decimal(ahorro))


def _target(item: str, ahorro: int, descuento: int) -> DescubiertoPendiente:
    url = t81.CANONICA[TARGET].format(item)
    return DescubiertoPendiente(TARGET, url, "beauty", Decimal(descuento), Decimal(ahorro))


CATALOGO = Catalogo(
    publicaciones=(
        PublicacionSeguida(HD, t77.CANONICA.format("300000001"), None, "1034", "tools", True),
    ),
    descubiertos=(
        _target("90000001", 5, 50),
        _target("90000002", 30, 45),
        _hd("300000002", 200, 41),
        _hd("300000003", 10, 60),
        _hd("300000004", 10, 70),
    ),
)
ESPERADO = ["300000002", "90000002", "300000004", "300000003", "90000001", "300000001"]


def _final(url: str) -> str:
    return url.rsplit("/", 1)[-1].removeprefix("A-")


def _tracks(cfg, catalogo=CATALOGO) -> list[str]:
    nuevos = planificar(catalogo, (), {}, AHORA, cfg.contenido, consultas_hoy={})
    return [_final(n.objetivo) for n in nuevos if n.tipo is TipoTrabajo.TRACK]


def test_primero_el_mayor_ahorro_entre_todos_los_comercios():
    # A igual ahorro, el mayor porcentaje; lo ya seguido va después de los descubiertos.
    assert _tracks(t81._config()) == ESPERADO


def test_con_el_tope_lleno_quedan_fuera_los_de_menor_ahorro():
    # Target: 5 de tope, 2 de reserva y 2 búsquedas por categoría dejan 1 consulta.
    assert _tracks(t81._config(tope=5)) == [i for i in ESPERADO if i != "90000001"]


class _Repo(RepositorioAdquisicionMemoria):
    def catalogo(self, ahora: dt.datetime) -> Catalogo:
        return CATALOGO


@pytest.mark.parametrize("creciente", [True, False])
def test_la_cola_conserva_el_orden_aunque_el_id_diga_otra_cosa(creciente):
    ids = iter(uuid.UUID(int=n if creciente else 1000 - n) for n in range(1, 100))
    repo = _Repo()
    cfg = t81._config()
    ServicioAdquisicion(repo, cfg, nuevo_id=lambda: next(ids)).tick(AHORA)
    assert {t.creado_en for t in repo.trabajos_abiertos()} == {AHORA}
    tomados = []
    while (t := repo.tomar([HD, TARGET], AHORA, AHORA + t81.MIN)) is not None:
        tomados.append(t)
    assert [_final(t.objetivo) for t in tomados if t.tipo is TipoTrabajo.TRACK] == ESPERADO


def test_el_ahorro_sale_del_ultimo_precio_visto():
    fila = {
        "retailer": HD,
        "url": "https://x",
        "oip_category": None,
        "price_was": Decimal("418.00"),
        "price_current": Decimal("199.00"),
        "listing_id": None,
        "last_seen_at": AHORA,
        "category": "tools",
    }
    assert [p.ahorro for p in pendientes([fila], [])] == [Decimal("219.00")]
