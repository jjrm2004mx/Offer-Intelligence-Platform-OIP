"""Pruebas de T28: entradas, CLI y regla de cadena (DEC-288, DEC-292, DEC-293).

Una prueba (o un grupo parametrizado) por punto, como pide ``tasks.md`` (T28):

- DEC-288: ``oip config cargar --instante`` sobre una versión ya registrada, con el mismo
  ``loaded_at`` (sale con 0) y con otro (avisa, sale con 1 y la salida lleva ``loadedAt``).
- DEC-292 punto 1: ``amazonListing.buyBoxPrice`` en ``0.00`` y negativo da ``PRECIO
  INVÁLIDO`` al leer, por JSON Lines y por CSV.
- DEC-292 punto 2: un ``taxLocation`` que viene y no está en PAR-07 usa la tasa de respaldo
  (DEC-220) y el reporte de carga (CTR-05) lo avisa con el código.
- DEC-293: en la liquidación en sucursal, la publicación en línea de la misma cadena en
  liquidación no cuenta para el mercado hoy; con su precio normal, sí.

Sin escenarios propios: B14, B31 y B32 siguen en sus pruebas. Fixtures sintéticos: las URL
son de example.com (``tienda-prueba``); ninguna prueba abre una URL y el instante siempre es
explícito.
"""

from __future__ import annotations

import datetime as dt
import io
import json
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

import test_t16_referencias as t16
from config_tienda_prueba import (
    BASE,
    SUCURSAL_PRUEBA,
    TIENDA_PRUEBA,
    con_sucursales_prueba,
    configuracion_con_sucursales_prueba,
)
from oip import cli
from oip.catalogos import Resultado, TipoRegistro
from oip.entradas.cargador import cargar
from oip.entradas.contrato import leer_observacion
from oip.entradas.validacion import motivo_de_rechazo, validar
from oip.evaluacion import referencias
from oip.evaluacion.canales._compra import tasa_impuesto
from oip.persistencia.repositorios import RepositorioMemoria

D = Decimal
CONFIG = configuracion_con_sucursales_prueba()
CONTENIDO = CONFIG.contenido

#: Instante de la carga: 2026-11-18 10:00 en Tijuana (PAR-01).
INSTANTE = dt.datetime(2026, 11, 18, 18, 0, tzinfo=dt.UTC)
CONFIG_EN = dt.datetime(2026, 11, 1, tzinfo=dt.UTC)
PRECIO_INVALIDO = "PRECIO INVÁLIDO"


class Ids:
    """Identificadores deterministas (``UUID(int=n)``)."""

    def __init__(self) -> None:
        self.siguiente = 1

    def __call__(self) -> UUID:
        nuevo = UUID(int=self.siguiente)
        self.siguiente += 1
        return nuevo


def _cargar(repo: RepositorioMemoria, nombre: str, contenido: bytes):
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    return cargar(nombre, contenido, repo, version, INSTANTE, nuevo_id=Ids())


def _jsonl(*renglones: dict[str, Any]) -> bytes:
    return ("\n".join(json.dumps(r, ensure_ascii=False) for r in renglones) + "\n").encode()


def _observacion(**cambios: Any) -> dict[str, Any]:
    """Observación de ``tienda-prueba`` (example.com), en línea, hace 2 h."""
    datos: dict[str, Any] = {
        "retailerCode": TIENDA_PRUEBA,
        "productUrl": "https://example.com/p/t28",
        "title": "Taladro de prueba",
        "brand": "MarcaT",
        "model": "T-28",
        "category": "tools",
        "price": {"current": "50.00", "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": "2026-11-18T08:00:00-08:00",
        "blocked": False,
    }
    datos.update(cambios)
    return datos


def _ficha(boton: str | None, **cambios: Any) -> dict[str, Any]:
    """Ficha de Amazon sintética (``amazonListing``), con la URL de example.com."""
    datos: dict[str, Any] = {
        "productUrl": "https://example.com/dp/t28",
        "amazonListing": {"buyBoxPrice": boton, "sellersNew": 3},
    }
    return _observacion(**{**datos, **cambios})


# =========================================================================================
# DEC-288: oip config cargar --instante sobre una versión ya registrada
# =========================================================================================


def _yaml(tmp_path):
    ruta = tmp_path / "oip-config.yaml"
    ruta.write_text(con_sucursales_prueba(BASE.read_text(encoding="utf-8")), encoding="utf-8")
    return str(ruta)


def _sin_reloj() -> dt.datetime:
    raise AssertionError("con --instante no se lee el reloj")


def _cli(argv, repo, reloj=_sin_reloj) -> tuple[int, str, str]:
    salida, errores = io.StringIO(), io.StringIO()
    codigo = cli.main(argv, repositorio=lambda: repo, reloj=reloj, salida=salida, errores=errores)
    return codigo, salida.getvalue(), errores.getvalue()


PRIMERO = "2026-11-10T00:00:00Z"
PRIMERO_UTC = dt.datetime(2026, 11, 10, tzinfo=dt.UTC)


def test_dec_288_la_salida_lleva_loaded_at_al_registrar(tmp_path):
    repo = RepositorioMemoria()
    codigo, salida, errores = _cli(
        ["config", "cargar", _yaml(tmp_path), "--instante", "2026-11-09T16:00:00-08:00"], repo
    )
    resultado = json.loads(salida)
    assert codigo == 0 and errores == ""
    assert resultado["created"] is True
    assert dt.datetime.fromisoformat(resultado["loadedAt"]) == PRIMERO_UTC


@pytest.mark.parametrize(
    "mismo", [PRIMERO, "2026-11-09T16:00:00-08:00", "2026-11-10T09:00:00+09:00"]
)
def test_dec_288_misma_version_y_mismo_loaded_at_sale_bien(tmp_path, mismo):
    """El mismo instante, aunque con otro desfase, es el mismo ``loaded_at``: idempotente
    por ``sha256`` (CTR-07), sin aviso."""
    repo = RepositorioMemoria()
    ruta = _yaml(tmp_path)
    primera = json.loads(_cli(["config", "cargar", ruta, "--instante", PRIMERO], repo)[1])
    codigo, salida, errores = _cli(["config", "cargar", ruta, "--instante", mismo], repo)
    segunda = json.loads(salida)
    assert codigo == 0 and errores == ""
    assert segunda["created"] is False
    assert segunda["configVersionId"] == primera["configVersionId"]
    assert dt.datetime.fromisoformat(segunda["loadedAt"]) == PRIMERO_UTC


@pytest.mark.parametrize("otro", ["2026-11-01T00:00:00Z", "2026-11-20T00:00:00-08:00"])
def test_dec_288_misma_version_con_otro_loaded_at_avisa_y_sale_con_error(tmp_path, otro):
    """Antes o después del registrado: avisa, sale con 1, la salida trae el ``loadedAt``
    guardado y ``loaded_at`` no se mueve (RNF-3)."""
    repo = RepositorioMemoria()
    ruta = _yaml(tmp_path)
    primera = json.loads(_cli(["config", "cargar", ruta, "--instante", PRIMERO], repo)[1])
    codigo, salida, errores = _cli(["config", "cargar", ruta, "--instante", otro], repo)
    assert codigo != 0
    assert "loaded_at" in errores and "loadedAt" in errores
    resultado = json.loads(salida)
    assert resultado["created"] is False
    assert resultado["configVersionId"] == primera["configVersionId"]
    assert dt.datetime.fromisoformat(resultado["loadedAt"]) == PRIMERO_UTC
    # Sin mover loaded_at: antes del primero no hay configuración; desde él, la misma.
    assert repo.version_configuracion_activa(PRIMERO_UTC - dt.timedelta(microseconds=1)) is None
    activa = repo.version_configuracion_activa(dt.datetime(2026, 12, 1, tzinfo=dt.UTC))
    assert activa.cargada_en == PRIMERO_UTC


def test_dec_288_registrada_por_el_reloj_y_despues_con_instante(tmp_path):
    repo = RepositorioMemoria()
    ruta = _yaml(tmp_path)
    hoy = dt.datetime(2026, 11, 25, 12, tzinfo=dt.UTC)
    assert _cli(["config", "cargar", ruta], repo, lambda: hoy)[0] == 0
    codigo, salida, _ = _cli(["config", "cargar", ruta, "--instante", PRIMERO], repo)
    assert codigo != 0
    assert dt.datetime.fromisoformat(json.loads(salida)["loadedAt"]) == hoy


def test_dec_288_sin_instante_una_version_registrada_sale_bien(tmp_path):
    """Sin ``--instante`` no se pidió un ``loaded_at``: la versión ya registrada se devuelve
    sin aviso (idempotencia de CTR-07)."""
    repo = RepositorioMemoria()
    ruta = _yaml(tmp_path)
    assert _cli(["config", "cargar", ruta, "--instante", PRIMERO], repo)[0] == 0
    otro_dia = dt.datetime(2026, 11, 25, 12, tzinfo=dt.UTC)
    codigo, salida, errores = _cli(["config", "cargar", ruta], repo, lambda: otro_dia)
    assert codigo == 0 and errores == ""
    assert dt.datetime.fromisoformat(json.loads(salida)["loadedAt"]) == PRIMERO_UTC


# =========================================================================================
# DEC-292 punto 1: buyBoxPrice ≤ 0 → PRECIO INVÁLIDO al leer
# =========================================================================================

_NO_POSITIVOS = ["0.00", "0", "-5.00", "-0.01"]


@pytest.mark.parametrize("boton", _NO_POSITIVOS)
def test_dec_292_boton_no_positivo_en_la_validacion(boton):
    validacion = validar(_ficha(boton), CONTENIDO)
    assert validacion.rechazada
    assert validacion.motivo_rechazo == PRECIO_INVALIDO
    assert validacion.campo is None  # el motivo no lleva el valor (R-20)
    assert validacion.resultado is Resultado.RECHAZADA_VALIDACION


@pytest.mark.parametrize("boton", [None, "0.01", "119.00"])
def test_dec_292_boton_nulo_o_positivo_sigue_valiendo(boton):
    """``null`` es "sin oferta hoy" (S-02), no un precio inválido."""
    assert not validar(_ficha(boton), CONTENIDO).rechazada


def test_dec_292_boton_no_positivo_va_en_el_lugar_del_precio():
    """Orden de design.md §6: después de los obligatorios y antes del dominio."""
    sin_titulo = _ficha("0.00")
    del sin_titulo["title"]
    assert validar(sin_titulo, CONTENIDO).motivo_rechazo == "CAMPO OBLIGATORIO FALTANTE (title)"
    otro_dominio = _ficha("-1.00", productUrl="https://example.org/dp/t28")
    assert validar(otro_dominio, CONTENIDO).motivo_rechazo == PRECIO_INVALIDO
    # Con más de 2 decimales sigue siendo un valor no válido del campo (DEC-257).
    assert (
        validar(_ficha("-0.001"), CONTENIDO).motivo_rechazo
        == "CAMPO OBLIGATORIO FALTANTE (amazonListing.buyBoxPrice)"
    )


def test_dec_292_motivo_de_rechazo_del_motor_tambien_lo_ve():
    observacion = leer_observacion(_ficha("0.00"))
    assert motivo_de_rechazo(observacion, CONTENIDO) == PRECIO_INVALIDO


def _reporte_sin_guardar(repo, reporte, renglones):
    assert reporte.cargados == 0 and reporte.rechazados == len(renglones)
    assert [(r.renglon, r.motivo) for r in reporte.rechazos] == [
        (n, PRECIO_INVALIDO) for n in renglones
    ]
    assert reporte.a_json()["rejectedByReason"] == {PRECIO_INVALIDO: len(renglones)}
    assert reporte.evaluaciones == () and reporte.reevaluaciones == ()
    # Ninguna ficha llega al historial (RNF-7).
    assert repo.buscar_publicacion(TIENDA_PRUEBA, "https://example.com/dp/t28", None) is None


def test_dec_292_boton_no_positivo_por_json_lines():
    repo = RepositorioMemoria()
    contenido = _jsonl(
        *(
            {"recordType": "observation", **_ficha(b, extractedAt=f"2026-11-18T0{i}:00:00-08:00")}
            for i, b in enumerate(("0.00", "-5.00"), start=1)
        )
    )
    reporte = _cargar(repo, "fichas.jsonl", contenido)
    _reporte_sin_guardar(repo, reporte, [1, 2])
    assert all(r.tipo_registro is TipoRegistro.OBSERVATION for r in reporte.rechazos)


def test_dec_292_boton_no_positivo_por_csv():
    repo = RepositorioMemoria()
    encabezado = (
        "retailerCode,productUrl,title,category,price.current,seller,availability.state,"
        "purchaseMode,extractedAt,blocked,amazonListing.buyBoxPrice"
    )
    renglon = (
        f"{TIENDA_PRUEBA},https://example.com/dp/t28,Taladro de prueba,tools,50.00,comercio,"
        "in_stock_confirmed,envio,2026-11-18T0{h}:00:00-08:00,false,{boton}"
    )
    lineas = [encabezado] + [
        renglon.format(h=h, boton=b) for h, b in ((1, "0.00"), (2, "-5.00"), (3, "0"))
    ]
    reporte = _cargar(repo, "observation__fichas.csv", ("\n".join(lineas) + "\n").encode())
    # El encabezado es el renglón 1 del CSV.
    _reporte_sin_guardar(repo, reporte, [2, 3, 4])


def test_dec_292_boton_positivo_por_csv_se_carga():
    repo = RepositorioMemoria()
    texto = (
        "retailerCode,productUrl,title,category,price.current,seller,availability.state,"
        "purchaseMode,extractedAt,blocked,amazonListing.buyBoxPrice\n"
        f"{TIENDA_PRUEBA},https://example.com/dp/t28,Taladro de prueba,tools,50.00,comercio,"
        "in_stock_confirmed,envio,2026-11-18T01:00:00-08:00,false,0.01\n"
    )
    reporte = _cargar(repo, "observation__fichas.csv", texto.encode())
    assert (reporte.cargados, reporte.rechazados) == (1, 0)


# =========================================================================================
# DEC-292 punto 2: taxLocation fuera de PAR-07 → respaldo y aviso en el reporte
# =========================================================================================


def test_dec_292_ubicacion_desconocida_usa_el_respaldo():
    impuestos = CONTENIDO.taxes
    desconocida = leer_observacion(_observacion(taxLocation="chula_vsta"))
    sin_ubicacion = leer_observacion(_observacion())
    conocida = leer_observacion(_observacion(taxLocation="chula_vista"))
    assert tasa_impuesto(desconocida, impuestos) == impuestos.fallback_rate_pct == D("7.75")
    assert tasa_impuesto(sin_ubicacion, impuestos) == impuestos.fallback_rate_pct
    assert tasa_impuesto(conocida, impuestos) == D("8.75")


def test_dec_292_el_reporte_avisa_la_ubicacion_desconocida():
    repo = RepositorioMemoria()
    renglones = [
        _observacion(taxLocation="tienda_prueba", productUrl="https://example.com/p/1"),
        _observacion(taxLocation="chula_vsta", productUrl="https://example.com/p/2"),
        _observacion(productUrl="https://example.com/p/3"),  # sin ubicación: sin aviso
        _observacion(taxLocation=" zona_x ", productUrl="https://example.com/p/4"),
        # Rechazada: un motivo por renglón, sin aviso.
        _observacion(taxLocation="otra_mal", productUrl="https://example.org/p/5"),
        _observacion(taxLocation="", productUrl="https://example.com/p/6"),  # vacío = ausente
    ]
    contenido = _jsonl(*({"recordType": "observation", **r} for r in renglones))
    reporte = _cargar(repo, "ofertas.jsonl", contenido)
    assert (reporte.cargados, reporte.rechazados) == (5, 1)
    salida = reporte.a_json()
    assert salida["unknownTaxLocations"] == [
        {"line": 2, "taxLocation": "chula_vsta"},
        {"line": 4, "taxLocation": "zona_x"},
    ]
    assert salida["citiesToRegister"] == []
    json.dumps(salida)  # serializable tal cual


def test_dec_292_un_duplicado_no_repite_el_aviso():
    repo = RepositorioMemoria()
    renglon = {"recordType": "observation", **_observacion(taxLocation="chula_vsta")}
    reporte = _cargar(repo, "ofertas.jsonl", _jsonl(renglon, renglon))
    assert (reporte.cargados, reporte.duplicados) == (1, 1)
    assert reporte.a_json()["unknownTaxLocations"] == [{"line": 1, "taxLocation": "chula_vsta"}]


def test_dec_292_sin_ubicaciones_desconocidas_la_lista_va_vacia():
    repo = RepositorioMemoria()
    renglon = {
        "recordType": "observation",
        **_observacion(
            purchaseMode="tienda", storeCode=SUCURSAL_PRUEBA, taxLocation="tienda_prueba"
        ),
    }
    reporte = _cargar(repo, "ofertas.jsonl", _jsonl(renglon))
    assert reporte.a_json()["unknownTaxLocations"] == []


# =========================================================================================
# DEC-293: en la liquidación en sucursal, solo el precio normal en línea de la misma cadena
# =========================================================================================


def _mercado_con(*en_linea):
    """B32 (Amazon $119, Walmart $124) con publicaciones en línea de la misma cadena."""
    contexto = t16._contexto(historial=[*t16._historial_b1(), *en_linea])
    assert referencias.liquidacion_en_sucursal(contexto.oferta.observacion) is True
    return referencias.mercado_hoy(contexto)


def test_dec_293_la_liquidacion_en_linea_de_la_misma_cadena_no_cuenta():
    hoy = _mercado_con(t16._hd_en_linea("105.00", isClearance=True))
    assert hoy.precio == D("119.00")
    assert hoy.otras_cadenas == frozenset({"amazon", "cadena-b"})


@pytest.mark.parametrize("cambios", [{"isClearance": False}, {}])
def test_dec_293_el_precio_normal_en_linea_si_cuenta(cambios):
    """Con ``isClearance: false`` o sin el campo (no está en liquidación)."""
    hoy = _mercado_con(t16._hd_en_linea("115.00", **cambios))
    assert hoy.precio == D("115.00")
    assert hoy.otras_cadenas == frozenset({"amazon", "cadena-b"})


def test_dec_293_una_observacion_anterior_no_sustituye_a_la_liquidacion():
    """La más reciente de la publicación en línea (hace 1 h) está en liquidación: la
    publicación sale, aunque la anterior (hace 3 h) tuviera el precio normal (DEC-261)."""
    normal = t16._hd_en_linea("115.00")
    liquidacion = t16._obs(
        "105.00",
        comercio=TIENDA_PRUEBA,
        publicacion=t16.PUB_HD_LINEA,
        momento=t16._momento(horas_antes=1),
        isClearance=True,
    )
    assert _mercado_con(normal, liquidacion).precio == D("119.00")


def test_dec_293_la_liquidacion_de_otra_cadena_sigue_contando():
    walmart = t16._obs(
        "100.00",
        comercio="tienda-b",
        publicacion=t16.PUB_WALMART,
        momento=t16._momento(horas_antes=1),
        isClearance=True,
    )
    assert _mercado_con(walmart).precio == D("100.00")
