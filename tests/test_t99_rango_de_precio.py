"""T99 (DEC-384): precio mínimo y máximo por pieza de cada comercio."""

from __future__ import annotations

from decimal import Decimal

import pytest

import test_t77_descubiertos as t77
import test_t98_ahorro_primero as t98
from oip.adquisicion.filtro import cumple_filtro_previo
from oip.configurable.catalogo import secciones
from oip.configurable.edicion import editar
from oip.configuracion import ErrorConfiguracion

HD = t77.HD
MIN_PRICE = "acquisition__discovery__homedepot__min_price"
MAX_PRICE = "acquisition__discovery__homedepot__max_price"


def _cfg(**cambios):
    return t77._config(**cambios).contenido


@pytest.mark.parametrize(
    ("precio", "pasa"),
    [("19.99", False), ("20.00", True), ("300.00", True), ("300.01", False)],
)
def test_el_rango_incluye_sus_extremos(precio, pasa):
    cfg = _cfg(**{MIN_PRICE: 20, MAX_PRICE: 300})
    assert cumple_filtro_previo(cfg, HD, Decimal(90), Decimal(precio)) is pasa


def test_sin_valores_no_hay_limite_y_cada_comercio_tiene_el_suyo():
    assert cumple_filtro_previo(_cfg(), HD, Decimal(90), Decimal(99_000))
    cfg = t98.t81._config(**{MAX_PRICE: 300}).contenido
    assert not cumple_filtro_previo(cfg, HD, Decimal(90), Decimal(500))
    assert cumple_filtro_previo(cfg, "target", Decimal(90), Decimal(500))


def test_el_minimo_no_pasa_del_maximo():
    with pytest.raises(ErrorConfiguracion, match="max_price"):
        _cfg(**{MIN_PRICE: 301, MAX_PRICE: 300})


def test_fuera_del_rango_no_se_confirma():
    # 100.00 → 59.00 … 50.00: con máximo 55 quedan 6 de 10, y el tope de 8 no estorba.
    ing = t77.Ingesta77(t77._config(**{MAX_PRICE: 55}))
    t77._diez(ing)
    ing.servicio.tick(t77.T)
    assert len(ing.tracks()) == 6


def test_el_tablero_tiene_los_dos_campos_aunque_esten_vacios():
    busqueda = next(s for s in secciones(_cfg()) if s.slug == "busqueda")
    campos = {c.clave: c for c in busqueda.campos()}
    for nombre in ("min_price", "max_price"):
        campo = campos[f"acquisition.discovery.{HD}.{nombre}"]
        assert campo.opcional


def test_se_guarda_y_se_borra_desde_el_tablero():
    base = t77._config().contenido
    seccion = next(s for s in secciones(base) if s.slug == "busqueda")
    minimo, maximo = (f"acquisition.discovery.{HD}.{n}" for n in ("min_price", "max_price"))

    def guardar(cfg, **escrito):
        formulario = {k: [v] for k, v in escrito["v"].items()}
        return editar(seccion, cfg, formulario, "2026-12-30.T2", "tablero")

    nueva = guardar(base, v={minimo: "20", maximo: "300"})
    assert nueva.valida, nueva.errores
    propio = nueva.configuracion.contenido.acquisition.discovery[HD]
    assert (propio.min_price, propio.max_price) == (Decimal(20), Decimal(300))
    al_reves = guardar(base, v={minimo: "300", maximo: "20"})
    assert not al_reves.valida and list(al_reves.errores) == [maximo]
    vacia = guardar(nueva.configuracion.contenido, v={maximo: ""})
    assert vacia.valida, vacia.errores
    assert vacia.configuracion.contenido.acquisition.discovery[HD].max_price is None
