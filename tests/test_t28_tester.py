"""Pruebas independientes del tester para T28 (DEC-288, DEC-292, DEC-293).

Escritas sin mirar las pruebas del developer como fuente de los esperados: los esperados
salen de DEC-288, DEC-292, DEC-293, DEC-216, DEC-220, CTR-05 y CTR-07 (design.md) y RN-002
§4.1 ("el precio normal en línea").

T28 no tiene escenarios propios; B14, B31 y B32 siguen en sus pruebas. Fixtures sintéticos
(example.com y sus subdominios); ninguna prueba abre una URL; reloj e instantes explícitos.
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
from oip.entradas.cargador import cargar
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import referencias
from oip.evaluacion.canales._compra import tasa_impuesto
from oip.persistencia.repositorios import RepositorioMemoria

D = Decimal
CONFIG = configuracion_con_sucursales_prueba()
CONTENIDO = CONFIG.contenido
PRECIO_INVALIDO = "PRECIO INVÁLIDO"
FALTANTE_BOTON = "CAMPO OBLIGATORIO FALTANTE (amazonListing.buyBoxPrice)"

#: 2026-11-18 10:00 en Tijuana (PAR-01).
INSTANTE = dt.datetime(2026, 11, 18, 18, 0, tzinfo=dt.UTC)
CONFIG_EN = dt.datetime(2026, 11, 1, tzinfo=dt.UTC)


class _Ids:
    def __init__(self) -> None:
        self.n = 28_000

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=self.n)


_IDS = _Ids()


def _cargar(repo: RepositorioMemoria, nombre: str, contenido: bytes):
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    return cargar(nombre, contenido, repo, version, INSTANTE, nuevo_id=_IDS)


def _jsonl_crudo(*renglones: str) -> bytes:
    """Renglones JSON escritos a mano (para números JSON reales, no textos)."""
    return ("\n".join(renglones) + "\n").encode()


def _jsonl(*renglones: dict[str, Any]) -> bytes:
    return _jsonl_crudo(*(json.dumps(r, ensure_ascii=False) for r in renglones))


def _obs(n: int = 1, **cambios: Any) -> dict[str, Any]:
    """Observación sintética de ``tienda-prueba`` (example.com), en línea."""
    datos: dict[str, Any] = {
        "recordType": "observation",
        "retailerCode": TIENDA_PRUEBA,
        "productUrl": f"https://example.com/p/tester-{n}",
        "title": f"Producto sintetico {n}",
        "category": "tools",
        "price": {"current": "40.00", "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": f"2026-11-18T0{n % 9}:1{n % 6}:00-08:00",
        "blocked": False,
    }
    datos.update(cambios)
    return datos


def _ficha(n: int, boton: Any) -> dict[str, Any]:
    return _obs(
        n,
        productUrl=f"https://example.com/dp/tester-{n}",
        amazonListing={"buyBoxPrice": boton, "sellersNew": 2},
    )


def _motivos(reporte) -> list[tuple[int, str]]:
    return [(r.renglon, r.motivo) for r in reporte.rechazos]


# =========================================================================================
# DEC-288 por la CLI: --instante sobre una versión ya registrada
# =========================================================================================


def _yaml(tmp_path, extra: str = "") -> str:
    ruta = tmp_path / "config-tester.yaml"
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8")) + extra
    ruta.write_text(texto, encoding="utf-8")
    return str(ruta)


def _sin_reloj() -> dt.datetime:
    raise AssertionError("con --instante no se lee el reloj")


def _cli(argv, repo, reloj=_sin_reloj) -> tuple[int, str, str]:
    salida, errores = io.StringIO(), io.StringIO()
    codigo = cli.main(argv, repositorio=lambda: repo, reloj=reloj, salida=salida, errores=errores)
    return codigo, salida.getvalue(), errores.getvalue()


RELOJ = dt.datetime(2026, 11, 20, 15, 30, 12, 345678, tzinfo=dt.UTC)


def test_dec_288_reloj_y_despues_el_mismo_instante_con_otro_desfase_sale_con_0(tmp_path):
    """Registrada por el reloj; ``--instante`` con el mismo instante (otro desfase, con
    microsegundos) es el mismo ``loaded_at``: 0, sin aviso, ``created: false``."""
    repo = RepositorioMemoria()
    ruta = _yaml(tmp_path)
    codigo, salida, errores = _cli(["config", "cargar", ruta], repo, lambda: RELOJ)
    assert (codigo, errores) == (0, "")
    primera = json.loads(salida)
    assert primera["created"] is True
    assert dt.datetime.fromisoformat(primera["loadedAt"]) == RELOJ
    mismo = "2026-11-20T07:30:12.345678-08:00"
    codigo, salida, errores = _cli(["config", "cargar", ruta, "--instante", mismo], repo)
    assert (codigo, errores) == (0, "")
    segunda = json.loads(salida)
    assert segunda["created"] is False
    assert segunda["configVersionId"] == primera["configVersionId"]
    assert segunda["loadedAt"] == primera["loadedAt"]


@pytest.mark.parametrize(
    "otro",
    [
        "2026-11-01T00:00:00Z",  # antes: movería loaded_at hacia atrás
        "2026-11-20T15:30:12.345677Z",  # 1 µs antes
        "2026-11-20T15:30:12.345679Z",  # 1 µs después
        "2026-12-31T23:59:59-08:00",  # después
    ],
)
def test_dec_288_reloj_y_despues_otro_instante_avisa_sale_con_1_y_no_mueve(tmp_path, otro):
    repo = RepositorioMemoria()
    ruta = _yaml(tmp_path)
    primera = json.loads(_cli(["config", "cargar", ruta], repo, lambda: RELOJ)[1])
    codigo, salida, errores = _cli(["config", "cargar", ruta, "--instante", otro], repo)
    assert codigo != 0
    assert errores.strip() != ""
    assert ruta not in errores  # sin la ruta del archivo en el aviso
    # stdout: un único JSON con loadedAt (el guardado), en UTC.
    resultado = json.loads(salida)
    assert resultado["created"] is False
    assert resultado["configVersionId"] == primera["configVersionId"]
    guardado = dt.datetime.fromisoformat(resultado["loadedAt"])
    assert guardado == RELOJ and guardado.utcoffset() == dt.timedelta(0)
    # loaded_at no se movió (RNF-3): antes del reloj no hay versión activa.
    assert repo.version_configuracion_activa(RELOJ - dt.timedelta(microseconds=1)) is None
    assert repo.version_configuracion_activa(RELOJ).cargada_en == RELOJ


def test_dec_288_tras_el_aviso_una_carga_anterior_sigue_sin_configuracion(tmp_path):
    """El aviso no cambia nada: ``oip cargar --instante`` anterior al ``loaded_at`` sigue
    dando "no hay configuración activa" (DEC-288 descarta mover ``loaded_at``)."""
    repo = RepositorioMemoria()
    ruta = _yaml(tmp_path)
    assert _cli(["config", "cargar", ruta], repo, lambda: RELOJ)[0] == 0
    assert _cli(["config", "cargar", ruta, "--instante", "2026-11-18T00:00:00Z"], repo)[0] == 1
    archivo = tmp_path / "ofertas.jsonl"
    archivo.write_bytes(_jsonl(_obs(1)))
    codigo, salida, errores = _cli(
        ["cargar", str(archivo), "--instante", "2026-11-18T10:00:00-08:00"], repo
    )
    assert codigo == 1 and salida == ""
    assert "no hay configuración activa" in errores


def test_dec_288_version_nueva_con_instante_y_otra_version_independiente(tmp_path):
    """``--instante`` sí fija ``loaded_at`` en una versión que no está (DEC-288 a), aunque
    otra versión ya esté registrada."""
    repo = RepositorioMemoria()
    assert _cli(["config", "cargar", _yaml(tmp_path)], repo, lambda: RELOJ)[0] == 0
    otra = tmp_path / "otra"
    otra.mkdir()
    texto = (tmp_path / "config-tester.yaml").read_text(encoding="utf-8")
    texto = texto.replace("\nversion:", "\n# otra versión\nversion:", 1)
    texto = texto.replace(texto.split("\nversion:", 1)[1].split("\n", 1)[0], ' "tester-t28-b"', 1)
    (otra / "c.yaml").write_text(texto, encoding="utf-8")
    codigo, salida, errores = _cli(
        ["config", "cargar", str(otra / "c.yaml"), "--instante", "2026-11-02T08:00:00Z"], repo
    )
    assert (codigo, errores) == (0, ""), errores
    resultado = json.loads(salida)
    assert resultado["created"] is True
    assert resultado["version"] == "tester-t28-b"
    assert dt.datetime.fromisoformat(resultado["loadedAt"]) == dt.datetime(
        2026, 11, 2, 8, tzinfo=dt.UTC
    )


def test_dec_288_instante_sin_desfase_sigue_siendo_argumento_invalido(tmp_path):
    repo = RepositorioMemoria()
    codigo, salida, _ = _cli(
        ["config", "cargar", _yaml(tmp_path), "--instante", "2026-11-18T10:00:00"], repo
    )
    assert codigo == 2 and salida == ""


# =========================================================================================
# DEC-292 punto 1: buyBoxPrice ≤ 0 → PRECIO INVÁLIDO (JSON Lines y CSV)
# =========================================================================================


@pytest.mark.parametrize(
    ("literal", "motivo"),
    [
        ('"0.00"', PRECIO_INVALIDO),
        ('"-0.00"', PRECIO_INVALIDO),
        ("0", PRECIO_INVALIDO),  # número JSON entero
        ("0.00", PRECIO_INVALIDO),  # número JSON decimal
        ("-0.0", PRECIO_INVALIDO),
        ("0e0", PRECIO_INVALIDO),
        ("-119.00", PRECIO_INVALIDO),
        ('"  0.00  "', PRECIO_INVALIDO),
        # Más de 2 decimales: valor no válido del campo (lectura del developer para G4).
        ('"0.001"', FALTANTE_BOTON),
        ("null", None),  # sin oferta hoy (S-02)
        ("0.01", None),
        ('"999999.99"', None),
    ],
)
def test_dec_292_1_boton_por_json_lines_con_numeros_reales(literal, motivo):
    repo = RepositorioMemoria()
    base = json.dumps(_ficha(1, "__BOTON__"), ensure_ascii=False)
    renglon = base.replace('"__BOTON__"', literal)
    reporte = _cargar(repo, "fichas.jsonl", _jsonl_crudo(renglon))
    if motivo is None:
        assert (reporte.cargados, reporte.rechazados) == (1, 0)
    else:
        assert (reporte.cargados, reporte.rechazados) == (0, 1)
        assert _motivos(reporte) == [(1, motivo)]
        # El rechazo solo lleva renglón, tipo y motivo (R-20), no el valor.
        assert reporte.a_json()["rejections"] == [
            {"line": 1, "recordType": "observation", "reason": motivo}
        ]


def test_dec_292_1_boton_no_positivo_va_antes_del_dominio_y_es_un_solo_motivo():
    """Orden de design.md §6: precio (paso 3) antes del dominio (paso 4); un solo motivo
    aunque también ``price.current`` sea inválido."""
    repo = RepositorioMemoria()
    fuera = _ficha(1, "0.00")
    fuera["productUrl"] = "https://example.org/dp/x"
    doble = _ficha(2, "-1.00")
    doble["price"] = {"current": "0.00", "currency": "USD"}
    reporte = _cargar(repo, "fichas.jsonl", _jsonl(fuera, doble))
    assert _motivos(reporte) == [(1, PRECIO_INVALIDO), (2, PRECIO_INVALIDO)]
    assert reporte.a_json()["rejectedByReason"] == {PRECIO_INVALIDO: 2}


def test_dec_292_1_boton_por_csv():
    encabezado = (
        "retailerCode,productUrl,title,category,price.current,seller,availability.state,"
        "purchaseMode,extractedAt,blocked,amazonListing.buyBoxPrice"
    )
    botones = ["-0.00", "0.000", "-25", "", "0.01", "0.001"]
    renglones = [
        f"{TIENDA_PRUEBA},https://example.com/dp/csv-{i},Producto sintetico,tools,40.00,"
        f"comercio,in_stock_confirmed,envio,2026-11-18T0{i}:00:00-08:00,false,{b}"
        for i, b in enumerate(botones, start=1)
    ]
    repo = RepositorioMemoria()
    contenido = ("\n".join([encabezado, *renglones]) + "\n").encode()
    reporte = _cargar(repo, "observation__fichas.csv", contenido)
    # El encabezado es el renglón 1: "-0.00" → 2, "0.000" → 3, "-25" → 4, "" → 5 (null),
    # "0.01" → 6, "0.001" → 7.
    assert _motivos(reporte) == [
        (2, PRECIO_INVALIDO),
        (3, PRECIO_INVALIDO),  # vale 0: ≤ 0 (DEC-292 1; DEC-257 compara el valor)
        (4, PRECIO_INVALIDO),
        (7, FALTANTE_BOTON),
    ]
    assert reporte.cargados == 2


def test_dec_292_1_por_la_cli(tmp_path):
    repo = RepositorioMemoria()
    assert (
        _cli(["config", "cargar", _yaml(tmp_path), "--instante", "2026-11-01T00:00:00Z"], repo)[0]
        == 0
    )
    archivo = tmp_path / "fichas.jsonl"
    archivo.write_bytes(_jsonl(_ficha(1, "0.00"), _ficha(2, "15.00")))
    codigo, salida, errores = _cli(
        ["cargar", str(archivo), "--instante", "2026-11-18T10:00:00-08:00"], repo
    )
    assert (codigo, errores) == (0, "")
    reporte = json.loads(salida)
    assert reporte["rejections"] == [
        {"line": 1, "recordType": "observation", "reason": PRECIO_INVALIDO}
    ]
    assert reporte["loaded"] == 1


# =========================================================================================
# DEC-292 punto 2: taxLocation fuera de PAR-07 → respaldo y aviso en CTR-05
# =========================================================================================


def test_dec_292_2_el_aviso_coincide_con_la_tasa_que_se_usa():
    """Invariante: una observación guardada con ``taxLocation`` se avisa si y solo si su
    tasa es la de respaldo por no estar en PAR-07 (con espacios, mayúsculas, guiones)."""
    impuestos = CONTENIDO.taxes
    codigos = [
        "chula_vista",
        " chula_vista ",
        "CHULA_VISTA",
        "chula-vista",
        "national_city",
        "zona_inexistente",
        "tienda_prueba",
    ]
    repo = RepositorioMemoria()
    renglones = [_obs(i, taxLocation=c) for i, c in enumerate(codigos, start=1)]
    reporte = _cargar(repo, "ofertas.jsonl", _jsonl(*renglones))
    assert reporte.cargados == len(codigos)
    avisadas = {a["line"]: a["taxLocation"] for a in reporte.a_json()["unknownTaxLocations"]}
    for i, renglon in enumerate(renglones, start=1):
        datos = {k: v for k, v in renglon.items() if k != "recordType"}
        tasa = tasa_impuesto(leer_observacion(datos), impuestos)
        en_par07 = datos["taxLocation"].strip() in impuestos.locations
        assert (i in avisadas) is (not en_par07), datos["taxLocation"]
        if i in avisadas:
            assert tasa == impuestos.fallback_rate_pct == D("7.75")
    # DEC-303 (T30): "CHULA_VISTA" no es un código válido; se avisa el renglón sin el código.
    assert avisadas == {3: None, 4: "chula-vista", 6: "zona_inexistente"}


def test_dec_292_2_por_csv_y_por_la_cli(tmp_path):
    repo = RepositorioMemoria()
    assert (
        _cli(["config", "cargar", _yaml(tmp_path), "--instante", "2026-11-01T00:00:00Z"], repo)[0]
        == 0
    )
    texto = (
        "retailerCode,productUrl,title,category,price.current,seller,availability.state,"
        "purchaseMode,extractedAt,blocked,taxLocation\n"
        f"{TIENDA_PRUEBA},https://example.com/p/c1,Producto sintetico,tools,40.00,comercio,"
        "in_stock_confirmed,envio,2026-11-18T01:00:00-08:00,false,zona_x\n"
        f"{TIENDA_PRUEBA},https://example.com/p/c2,Producto sintetico,tools,40.00,comercio,"
        "in_stock_confirmed,envio,2026-11-18T02:00:00-08:00,false,\n"
        f"{TIENDA_PRUEBA},https://example.com/p/c3,Producto sintetico,tools,40.00,comercio,"
        "in_stock_confirmed,envio,2026-11-18T03:00:00-08:00,false,chula_vista\n"
    )
    archivo = tmp_path / "observation__ofertas.csv"
    archivo.write_text(texto, encoding="utf-8")
    codigo, salida, errores = _cli(
        ["cargar", str(archivo), "--instante", "2026-11-18T10:00:00-08:00"], repo
    )
    assert (codigo, errores) == (0, "")
    reporte = json.loads(salida)
    assert reporte["loaded"] == 3
    assert reporte["unknownTaxLocations"] == [{"line": 2, "taxLocation": "zona_x"}]


def test_dec_292_2_rechazo_y_duplicado_de_otra_carga_no_avisan():
    """Solo observaciones guardadas: un rechazo (no llega al cálculo) y un duplicado de
    una carga anterior (no se vuelve a guardar) no avisan."""
    repo = RepositorioMemoria()
    guardada = _obs(1, taxLocation="zona_x")
    primera = _cargar(repo, "a.jsonl", _jsonl(guardada))
    assert primera.a_json()["unknownTaxLocations"] == [{"line": 1, "taxLocation": "zona_x"}]
    rechazada = _obs(2, taxLocation="zona_y", price={"current": "0.00", "currency": "USD"})
    segunda = _cargar(repo, "b.jsonl", _jsonl(guardada, rechazada))
    assert (segunda.cargados, segunda.duplicados, segunda.rechazados) == (0, 1, 1)
    assert segunda.a_json()["unknownTaxLocations"] == []


def test_dec_292_2_el_reporte_solo_expone_el_codigo(tmp_path):
    """R-20: con el aviso, el reporte no lleva título, URL, alias ni otro contenido del
    renglón; solo ``line`` y ``taxLocation``."""
    repo = RepositorioMemoria()
    alias = "ALIAS-SECRETO-T28"
    cliente = {
        "recordType": "client_request",
        "clientAlias": alias,
        "items": ["X"],
        "quantity": 1,
        "modality": "link_only",
        "date": "2026-11-18",
    }
    oferta = _obs(
        1,
        taxLocation="zona_x",
        title="TITULO-SECRETO-T28",
        productUrl="https://example.com/p/url-secreta-t28",
    )
    reporte = _cargar(repo, "mezcla.jsonl", _jsonl(cliente, oferta))
    salida = reporte.a_json()
    assert salida["unknownTaxLocations"] == [{"line": 2, "taxLocation": "zona_x"}]
    for aviso in salida["unknownTaxLocations"]:
        assert set(aviso) == {"line", "taxLocation"}
    texto = json.dumps(salida, ensure_ascii=False) + repr(repo.leer_carga(reporte.id_carga))
    for secreto in (alias, "TITULO-SECRETO-T28", "url-secreta-t28"):
        assert secreto not in texto


def test_dec_292_2_sucursal_con_ubicacion_conocida_no_avisa():
    repo = RepositorioMemoria()
    renglon = _obs(1, purchaseMode="tienda", storeCode=SUCURSAL_PRUEBA, taxLocation="chula_vista")
    reporte = _cargar(repo, "ofertas.jsonl", _jsonl(renglon))
    assert reporte.cargados == 1
    assert reporte.a_json()["unknownTaxLocations"] == []


# =========================================================================================
# DEC-293: en la liquidación en sucursal, solo el precio normal en línea de la misma cadena
# =========================================================================================

#: Publicación en línea de la misma cadena con otro código de comercio (tienda-prueba-linea,
#: cadena tienda-prueba, en linea.example.com).
PUB_LINEA_2 = UUID(int=28_293)


def _linea_2(precio: str, horas_antes: int, **cambios):
    return t16._obs(
        precio,
        comercio="tienda-prueba-linea",
        publicacion=PUB_LINEA_2,
        momento=t16._momento(horas_antes=horas_antes),
        **cambios,
    )


def _mercado(*extra, oferta=None):
    contexto = t16._contexto(oferta=oferta, historial=[*t16._historial_b1(), *extra])
    return contexto, referencias.mercado_hoy(contexto)


def test_dec_293_otra_tienda_en_linea_de_la_misma_cadena_en_liquidacion_no_cuenta():
    """La regla es por cadena (DEC-216), no por código de comercio."""
    contexto, hoy = _mercado(_linea_2("90.00", 1, isClearance=True))
    assert referencias.liquidacion_en_sucursal(contexto.oferta.observacion)
    assert hoy.precio == D("119.00")  # Amazon $119 (B32 sin la de la cadena)
    assert hoy.otras_cadenas == frozenset({"amazon", "cadena-b"})


def test_dec_293_otra_tienda_en_linea_de_la_misma_cadena_normal_si_cuenta():
    _, hoy = _mercado(_linea_2("100.00", 1, isClearance=False))
    assert hoy.precio == D("100.00")
    assert "tienda-prueba" not in hoy.otras_cadenas  # RN-012: no es otro comercio


def test_dec_293_la_mas_reciente_normal_cuenta_aunque_antes_estuviera_en_liquidacion():
    _, hoy = _mercado(_linea_2("80.00", 5, isClearance=True), _linea_2("110.00", 1))
    assert hoy.precio == D("110.00")


def test_dec_293_la_mas_reciente_en_liquidacion_saca_la_publicacion():
    _, hoy = _mercado(_linea_2("110.00", 5), _linea_2("80.00", 1, isClearance=True))
    assert hoy.precio == D("119.00")


def test_dec_293_la_liquidacion_en_linea_de_otra_cadena_sigue_contando():
    walmart = t16._obs(
        "95.00",
        comercio="tienda-b",
        publicacion=t16.PUB_WALMART,
        momento=t16._momento(horas_antes=1),
        isClearance=True,
    )
    _, hoy = _mercado(walmart)
    assert hoy.precio == D("95.00")
    assert "cadena-b" in hoy.otras_cadenas


def test_dec_293_sin_liquidacion_en_sucursal_la_cadena_no_cuenta_ni_con_precio_normal():
    """DEC-216 no cambia: si la oferta no es una liquidación en sucursal, la tienda en línea
    de su cadena no cuenta, esté o no en liquidación."""
    oferta = t16._oferta_b1(isClearance=False)
    contexto, hoy = _mercado(_linea_2("100.00", 1), oferta=oferta)
    assert not referencias.liquidacion_en_sucursal(contexto.oferta.observacion)
    assert hoy.precio == D("119.00")


def test_dec_293_otra_sucursal_de_la_cadena_nunca_cuenta():
    sucursal = t16._obs(
        "100.00",
        comercio=TIENDA_PRUEBA,
        publicacion=t16.PUB_HD_OTRA_SUCURSAL,
        momento=t16._momento(horas_antes=1),
        purchaseMode="tienda",
        storeCode="hd-chula-vista",
    )
    _, hoy = _mercado(sucursal)
    assert hoy.precio == D("119.00")
