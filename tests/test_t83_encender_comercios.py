"""T83: encender y apagar comercios desde Configuración, con candados (DEC-367; RN-010 §4.4).

Sobre la configuración del repo: Home Depot encendido; Target, Walmart y Amazon preparados y
apagados; GameStop y Nintendo Store sin preparar. Nada consulta comercios.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from config_v4 import configuracion_v4
from configurable_datos import AL, Tablero
from oip.adquisicion.planificador import puede_consultar
from oip.configurable.catalogo import esta_preparado, secciones
from oip.configurable.edicion import con_los_valores_de, editar
from oip.configurable.impacto import mueve_la_evaluacion
from oip.configuracion import ModoAcceso, cargar_configuracion, datos_de_configuracion
from test_t79_vistas_configuracion import HTMX, Sitio, _llano, credenciales  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
PRODUCCION = cargar_configuracion(RAIZ / "config" / "oip-config.yaml")
BASE = PRODUCCION.contenido
HOY = dt.date(2026, 12, 18)
PREPARADOS = {"homedepot", "target", "walmart", "bestbuy", "amazon"}
RUTA = "/configuracion/comercios"


def _seccion(configuracion=BASE):
    return next(s for s in secciones(configuracion) if s.slug == "comercios")


def _editar(comercio: str, base=BASE, *, activo: bool = True, fecha: str = "2026-12-18"):
    escrito = {
        f"retailers.{comercio}.active": ["", "si"] if activo else [""],
        f"retailers.{comercio}.terms_reviewed_on": [fecha],
    }
    return editar(_seccion(base), base, escrito, "v2", "tablero", hoy=HOY)


# --- Los candados ----------------------------------------------------------------------------


def test_solo_se_encienden_los_preparados():
    assert {k for k in BASE.retailers if esta_preparado(BASE, k)} == PREPARADOS
    claves = {c.clave for c in _seccion().campos()}
    assert claves == {
        f"retailers.{k}.{p}" for k in PREPARADOS for p in ("active", "terms_reviewed_on")
    }
    ultimo = _seccion().grupos[-1]
    assert ultimo.texto.startswith("GameStop, Nintendo")
    # Un formulario armado a mano tampoco enciende uno sin preparar.
    nueva = _editar("gamestop").configuracion.contenido
    assert nueva.retailers == BASE.retailers


@pytest.mark.parametrize("comercio", ["target", "walmart", "bestbuy", "amazon"])
def test_encender_lo_deja_consultado_por_el_servicio_y_nunca_directo(comercio):
    nueva = _editar(comercio).configuracion.contenido
    r = nueva.retailers[comercio]
    assert (r.active, r.terms_reviewed_on, r.access_mode) == (True, HOY, ModoAcceso.API)
    assert r.stealth is False and r.robots_exception is None
    assert puede_consultar(comercio, {}, {}, AL, nueva)
    assert not puede_consultar(comercio, {}, {}, AL, BASE)
    otros = [k for k in BASE.retailers if k != comercio]
    assert all(nueva.retailers[k] == BASE.retailers[k] for k in otros)


@pytest.mark.parametrize(
    ("fecha", "mensaje"),
    [
        ("", "Falta la fecha en que revisaste sus términos"),
        ("2026-12-19", "Esa fecha todavía no llega."),
        ("ayer", "Escribe una fecha válida."),
    ],
)
def test_sin_una_fecha_de_revision_valida_no_se_enciende(fecha, mensaje):
    edicion = _editar("target", fecha=fecha)
    assert edicion.configuracion is None
    assert list(edicion.errores) == ["retailers.target.terms_reviewed_on"]
    assert edicion.errores["retailers.target.terms_reviewed_on"].startswith(mensaje)


def test_apagar_conserva_la_fecha_y_a_un_encendido_no_se_le_quita():
    apagado = _editar("homedepot", activo=False, fecha="2026-12-16").configuracion.contenido
    r = apagado.retailers["homedepot"]
    assert (r.active, r.terms_reviewed_on) == (False, dt.date(2026, 12, 16))
    assert not puede_consultar("homedepot", {}, {}, AL, apagado)
    assert _editar("homedepot", fecha="").configuracion is None
    # Apagado sí se puede borrar la fecha, y la configuración sigue siendo válida.
    sin_fecha = _editar("homedepot", apagado, activo=False, fecha="").configuracion.contenido
    assert sin_fecha.retailers["homedepot"].terms_reviewed_on is None


def test_volver_a_otra_version_no_enciende_ni_apaga_comercios():
    nueva = _editar("target").configuracion.contenido
    assert con_los_valores_de(BASE, nueva, "v3", "tablero").contenido.retailers == nueva.retailers
    assert con_los_valores_de(nueva, BASE, "v3", "tablero").contenido.retailers == BASE.retailers


def test_encender_no_vuelve_a_calcular_las_ofertas():
    de_consulta = [f"retailers.target.{p}" for p in ("active", "access_mode", "terms_reviewed_on")]
    assert not mueve_la_evaluacion(de_consulta)
    assert mueve_la_evaluacion(["retailers.target.chain"])  # las referencias van por cadena


# --- La pantalla -----------------------------------------------------------------------------


@pytest.fixture
def sitio(tmp_path, credenciales):  # noqa: F811
    """Las ofertas de prueba, con los comercios preparados como en el repo."""
    crudo = datos_de_configuracion(BASE)
    preparados = {f"retailers__{k}": crudo["retailers"][k] for k in ("homedepot", "target")}
    configuracion = configuracion_v4(
        acquisition__tracking__sources={
            k: v
            for k, v in crudo["acquisition"]["tracking"]["sources"].items()
            if k in ("homedepot", "target")
        },
        acquisition__amazon__source=crudo["acquisition"]["amazon"]["source"],
        **preparados,
    )
    return Sitio(tmp_path, credenciales, t=Tablero(configuracion))


def _encender(sitio, comercio="target", fecha="2026-12-18"):
    return sitio.llenar(
        "comercios",
        **{
            f"retailers__{comercio}__active": ["", "si"],
            f"retailers__{comercio}__terms_reviewed_on": fecha,
        },
    )


def test_antes_de_guardar_dice_que_empieza_y_cuanto_gasta(sitio):
    r = sitio.enviar(f"{RUTA}/vista-previa", _encender(sitio), 200, **HTMX)
    texto = _llano(r.text)
    assert "Target se enciende: empieza a consultarse en un par de minutos." in texto
    assert "SerpApi: de 12 a 24 consultas al día como máximo, unas 720 al mes." in texto
    assert "El plan gratis trae 250" in texto
    assert "Keepa" not in texto
    r = sitio.enviar(f"{RUTA}/vista-previa", _encender(sitio, "amazon"), 200, **HTMX)
    assert "Sin el plan de Keepa y su llave en tu PC" in _llano(r.text)


def test_se_enciende_y_se_apaga_desde_la_pantalla(sitio):
    r = sitio.enviar(RUTA, _encender(sitio), 303)
    pagina = sitio.abrir(r.headers["location"])
    texto = _llano(pagina)
    assert "Target: encendido: No Sí" in texto
    assert "Deshacer" not in texto  # se deshace con su interruptor
    assert "Se están volviendo a calcular" not in texto
    activa = sitio.t.cambios.activa(sitio.ahora).configuracion.contenido
    assert activa.retailers["target"].active
    paso = _llano(sitio.abrir("/configuracion/historial"))
    assert "Target: encendido" in paso

    r = sitio.enviar(RUTA, sitio.llenar("comercios", retailers__target__active=[""]), 303)
    assert "Target: encendido: Sí No" in _llano(sitio.abrir(r.headers["location"]))
    activa = sitio.t.cambios.activa(sitio.ahora).configuracion.contenido
    assert not activa.retailers["target"].active
    assert activa.retailers["target"].terms_reviewed_on == HOY


def test_sin_la_fecha_vuelve_con_el_error_en_su_campo(sitio):
    r = sitio.enviar(RUTA, _encender(sitio, fecha=""), 422)
    assert "Falta la fecha en que revisaste sus términos" in _llano(r.text)
    assert (
        not sitio.t.cambios.activa(sitio.ahora).configuracion.contenido.retailers["target"].active
    )


def test_un_token_no_enciende_un_comercio(sitio):
    formulario = _encender(sitio)
    sitio.cliente.cookies.clear()
    r = sitio.cliente.post(
        RUTA, data=formulario, headers={"Authorization": f"Bearer {sitio.token}"}
    )
    assert r.status_code in (401, 403)
    assert (
        not sitio.t.cambios.activa(sitio.ahora).configuracion.contenido.retailers["target"].active
    )
