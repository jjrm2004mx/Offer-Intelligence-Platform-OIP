"""Pruebas de T43 de req-2026-0001-c-tablero: base visual, Oportunidades y Detalle (CMP-38).

Con ``ConsultasLectura`` en memoria o un doble escrito aquí, que devuelve filas y detalles armados
a mano. Datos sintéticos; nada consulta comercios y ningún secreto sale en una aserción.
"""

import datetime as dt
import hashlib
import html
import re
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from lectura_datos import AL
from oip.catalogos import CalidadPrecio, Canal, Confianza, Nivel, Resultado
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import (
    CanalLeido,
    DetalleEvaluacion,
    FilaEvaluacion,
    NoConvienen,
    Pagina,
    Resumen,
    Viajes,
)
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from test_t42_api import CLAVE, ENTORNO, secretos_en

ZONA = "America/Tijuana"
AL_TEXTO = "2026-11-18T17:00:00Z"
ID_A = UUID(int=0xA001)
ID_B = UUID(int=0xA002)
WEB = Path(__file__).resolve().parent.parent / "src" / "oip" / "web"
HTMX = {"HX-Request": "true"}


def _momento(horas: int = 2) -> Momento:
    return Momento.desde(AL - dt.timedelta(hours=horas), ZONA, AL)


def _monto(valor: str) -> Monto:
    return Monto.de(Decimal(valor))


def _canal(canal: Canal, *, elegido: bool = False, nivel: Nivel = Nivel.COMPRAR_YA) -> CanalLeido:
    return CanalLeido(
        canal=Codigo.de(canal),
        estado=Codigo.de("DISPONIBLE"),
        causas=(),
        precio_venta=_monto("119.00"),
        costo_venta=_monto("33.85"),
        margen_neto=_monto("61.44"),
        margen_ajustado=_monto("52.27"),
        margen_neto_pct=Porcentaje.de(Decimal("172.5")),
        margen_ajustado_pct=Porcentaje.de(Decimal("143.1")),
        rendimiento_mensual=Porcentaje.de(Decimal("61.2")),
        devoluciones=_monto("4.17"),
        castigo=_monto("5.00"),
        ganancia_total=_monto("134.19"),
        unidades=3,
        dias_para_recuperar=37,
        nivel=Codigo.de(nivel),
        nivel_calculado=Codigo.de(nivel),
        marcas=(),
        elegido=elegido,
    )


def _fila(**cambios) -> FilaEvaluacion:
    datos = {
        "id": ID_A,
        "producto": "Sierra circular (demo)",
        "comercio": Codigo.de_comercio("homedepot"),
        "sucursal": "hd-01",
        "precio": _monto("22.00"),
        "descuento_real": Porcentaje.de(Decimal("81.5")),
        "resultado": Codigo.de(Resultado.NIVEL_ASIGNADO),
        "nivel": Codigo.de(Nivel.COMPRAR_YA),
        "canal_del_nivel": Codigo.de(Canal.AMAZON),
        "canal_elegido": Codigo.de(Canal.AMAZON),
        "amazon": _canal(Canal.AMAZON, elegido=True),
        "local": None,
        "calidad_precio": Codigo.de(CalidadPrecio.BUENA_OFERTA),
        "confianza": Codigo.de(Confianza.ALTA),
        "motivo_principal": None,
        "marcas": (),
        "ya_no_recomendada": False,
        "observada": _momento(2),
        "evaluada": _momento(1),
        "enlace_comercio": "https://tienda.example.com/p/1",
    }
    return FilaEvaluacion(**{**datos, **cambios})


def _detalle(**cambios) -> DetalleEvaluacion:
    datos = {
        "id": ID_A,
        "resultado": Codigo.de(Resultado.NIVEL_ASIGNADO),
        "evaluada": _momento(1),
        "producto": "Sierra circular (demo)",
        "comercio": Codigo.de_comercio("homedepot"),
        "sucursal": "hd-01",
        "precio": _monto("22.00"),
        "observada": _momento(2),
        "enlace_comercio": "https://tienda.example.com/p/1",
        "nivel": Codigo.de(Nivel.COMPRAR_YA),
        "canal_del_nivel": Codigo.de(Canal.AMAZON),
        "canal_elegido": Codigo.de(Canal.AMAZON),
        "calidad_precio": Codigo.de(CalidadPrecio.BUENA_OFERTA),
        "confianza": Codigo.de(Confianza.ALTA),
        "identificacion": None,
        "en_una_frase": None,
        "motivo_principal": None,
        "motivos": (),
        "marcas": (),
        "motivo_rechazo": None,
        "que_significa": None,
        "descuento_anunciado": None,
        "descuento_real": Porcentaje.de(Decimal("81.5")),
        "costo_compra": _monto("23.10"),
        "referencias": None,
        "canales": (_canal(Canal.AMAZON, elegido=True), _canal(Canal.LOCAL)),
        "observaciones_usadas": (),
        "configuracion": None,
        "versiones_rn": (("RN-005", 2),),
        "id_anterior": None,
        "id_siguiente": None,
        "referencias_cambiadas": (),
        "ya_no_recomendada": False,
        "id_carga": None,
        "renglon": None,
    }
    return DetalleEvaluacion(**{**datos, **cambios})


class Doble:
    """Un ``ConsultasLectura`` que devuelve lo que se arma a mano y anota los filtros."""

    def __init__(self, filas=(), detalles=(), siguiente=None):
        self.filas = tuple(filas)
        self.detalles = {d.id: d for d in detalles}
        self.siguiente = siguiente
        self.filtros = []

    def resumen(self, al):
        return Resumen(21, 4, 6, 2, _momento(2))

    def no_convienen(self, al):
        return NoConvienen(0, ())

    def comercios(self):
        return (Codigo.de_comercio("homedepot"), Codigo.de_comercio("particular"))

    def evaluaciones(self, filtro, orden, pagina, al):
        self.filtros.append(filtro)
        bloque = filtro.ya_no_recomendada is True
        return Pagina(
            filas=() if bloque else self.filas,
            al=Momento.desde(al, ZONA, al),
            siguiente=None if bloque else self.siguiente,
        )

    def evaluacion(self, id_, *, al=None):
        return self.detalles.get(id_)

    def entrada(self, id_):
        # T46: sin input_snapshot no hay desglose (DEC-340).
        return None

    def viajes(self, al):
        # T60: sin viajes ni esperas.
        return Viajes(viajes=(), en_espera=())

    def avisos_no_entregados(self, al):
        return ()


@pytest.fixture(scope="module")
def credenciales():
    token, linea_token = generar_token("lector")
    return linea_usuario("ana", CLAVE), token, linea_token


def _app(consultas, directorio, credenciales, zona=ZONA, dominio_amazon=None, **ajustes):
    secretos_en(directorio, credenciales)
    config = AjustesWeb.desde_entorno({**ENTORNO, **ajustes})
    reloj = lambda: AL  # noqa: E731
    acceso = Acceso.desde_archivos(directorio, config, reloj)
    return crear_app(consultas, config, acceso, reloj, zona=zona, dominio_amazon=dominio_amazon)


@pytest.fixture
def hacer(tmp_path, credenciales):
    def _hacer(doble, con_acceso=True, **kwargs):
        app = _app(doble, tmp_path, credenciales, **kwargs)
        cabeceras = {"Authorization": f"Bearer {credenciales[1]}"} if con_acceso else {}
        return TestClient(app, headers=cabeceras, follow_redirects=False)

    return _hacer


# --- Fragmento y página completa --------------------------------------------------------------


def test_con_hx_request_solo_el_fragmento_y_sin_el_la_pagina_completa(hacer):
    cliente = hacer(Doble([_fila()]))
    fragmento = cliente.get("/oportunidades", headers=HTMX).text
    assert "<table" in fragmento and "/evaluaciones/" in fragmento
    assert "<html" not in fragmento and "<nav" not in fragmento
    pagina = cliente.get("/oportunidades").text
    assert "<html" in pagina and "<nav" in pagina and 'id="resultados"' in pagina


def test_al_volver_atras_htmx_pide_la_pagina_completa_y_la_respuesta_varia(hacer):
    cliente = hacer(Doble([_fila()]))
    restaurar = {**HTMX, "HX-History-Restore-Request": "true"}
    pagina = cliente.get("/oportunidades", headers=restaurar)
    assert pagina.status_code == 200
    assert "<nav" in pagina.text and 'class="filtros"' in pagina.text and "<form" in pagina.text
    fragmento = cliente.get("/oportunidades", headers=HTMX)
    assert "<nav" not in fragmento.text
    for r in (pagina, fragmento, cliente.get("/oportunidades")):
        assert r.headers["vary"] == "HX-Request, HX-History-Restore-Request"


def test_el_filtro_por_omision_es_oportunidades_vigentes_y_el_bloque_ya_no_recomendadas(hacer):
    doble = Doble([_fila()])
    hacer(doble).get("/oportunidades")
    principal, ya_no = doble.filtros
    assert principal.vista == "vigentes"
    assert principal.resultados == frozenset({"NIVEL_ASIGNADO"})
    assert ya_no.ya_no_recomendada is True
    doble.filtros.clear()
    hacer(doble).get("/oportunidades", params={"resultado": "SOLO_REFERENCIA"})
    assert len(doble.filtros) == 1  # el bloque solo sale en la pestaña Oportunidades


def test_los_campos_vacios_del_formulario_no_filtran(hacer):
    doble = Doble([_fila()])
    r = hacer(doble).get(
        "/oportunidades", params={"vista": "historial", "desde": "", "hasta": "", "nivel": ""}
    )
    assert r.status_code == 200
    assert doble.filtros[0].desde is None and doble.filtros[0].niveles == frozenset()


def test_estado_vacio_segun_la_pestana(hacer):
    cliente = hacer(Doble())
    assert "Sin oportunidades hoy" in cliente.get("/oportunidades").text
    otra = cliente.get("/oportunidades", params={"resultado": "SOLO_REFERENCIA"}).text
    assert "Sin resultados con estos filtros" in otra


def test_aria_sort_solo_en_la_columna_de_la_primera_clave_del_orden(hacer):
    cliente = hacer(Doble([_fila()]))
    por_omision = cliente.get("/oportunidades").text
    assert re.findall(r'data-clave="(\w+)" aria-sort="(\w+)"', por_omision) == [
        ("nivel", "ascending")
    ]
    descuento = cliente.get("/oportunidades", params={"orden": "-descuento"}).text
    assert re.findall(r'data-clave="(\w+)" aria-sort="(\w+)"', descuento) == [
        ("descuento_real", "descending")
    ]
    for orden, columna in (("-ganancia", "ganancia_total"), ("-margen_pct", "margen_ajustado")):
        texto = cliente.get("/oportunidades", params={"orden": orden}).text
        assert re.findall(r'data-clave="(\w+)" aria-sort="(\w+)"', texto) == [
            (columna, "descending")
        ]
    # "Más reciente" no tiene columna propia: sin aria-sort.
    assert "aria-sort" not in cliente.get("/oportunidades", params={"orden": "-evaluada"}).text


def test_los_chips_son_casillas_marcadas_sin_aria_pressed(hacer):
    texto = hacer(Doble([_fila()])).get("/oportunidades", params={"nivel": "COMPRAR_YA"}).text
    assert '<input type="checkbox" name="nivel" value="COMPRAR_YA" checked>' in texto
    assert '<input type="checkbox" name="nivel" value="VIGILAR">' in texto
    assert 'name="comercio" value="homedepot"' in texto
    assert "aria-pressed" not in texto.split("<main")[1]  # el menú sí: los botones del tema
    assert 'hx-get="/oportunidades"' in texto and 'hx-target="#resultados"' in texto


def test_la_barra_de_aviso_sigue_la_configuracion(hacer):
    def pantalla(aviso: str) -> str:
        return hacer(Doble(), OIP_WEB_AVISO=aviso).get("/oportunidades").text

    assert "MODO DESARROLLO" in pantalla("desarrollo")
    assert "DATOS DE MUESTRA" in pantalla("muestra")
    assert 'class="aviso"' not in pantalla("ninguno")


# --- Seguridad del HTML -----------------------------------------------------------------------


def test_un_producto_con_script_sale_escapado_en_la_lista_y_en_el_detalle(hacer):
    malo = "<script>alert(1)</script>"
    cliente = hacer(Doble([_fila(producto=malo)], [_detalle(producto=malo)]))
    for ruta in ("/oportunidades", f"/evaluaciones/{ID_A}"):
        texto = cliente.get(ruta).text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in texto
        assert "<script>alert" not in texto


def test_un_enlace_que_no_es_http_no_se_pinta_como_enlace(hacer):
    for malo in ("javascript:alert(1)", "data:text/html,x", "//evil.example.com"):
        cliente = hacer(Doble([], [_detalle(enlace_comercio=malo)]))
        texto = cliente.get(f"/evaluaciones/{ID_A}").text
        assert "Ver en el comercio" not in texto and malo not in texto
    bueno = hacer(Doble([], [_detalle()])).get(f"/evaluaciones/{ID_A}").text
    assert (
        'href="https://tienda.example.com/p/1" rel="noopener noreferrer" target="_blank"' in bueno
    )


def test_sin_sesion_la_lista_y_el_detalle_redirigen_a_entrar(hacer):
    cliente = hacer(Doble([_fila()], [_detalle()]), con_acceso=False)
    for ruta in ("/", "/oportunidades", f"/evaluaciones/{ID_A}"):
        r = cliente.get(ruta)
        assert r.status_code == 303 and r.headers["location"] == "/entrar"


def test_ids_malos_o_inexistentes_dan_404_html_sin_eco(hacer):
    cliente = hacer(Doble([], [_detalle()]))
    for malo in ("no-es-un-uuid-ZZZ", str(ID_B)):
        r = cliente.get(f"/evaluaciones/{malo}")
        assert r.status_code == 404 and r.headers["content-type"].startswith("text/html")
        assert malo not in r.text and "No encontrado" in r.text


def test_parametro_ajeno_o_valor_invalido_dan_400_html_sin_eco(hacer):
    cliente = hacer(Doble([_fila()]))
    for params in (
        {"ajeno": "VALOR-SECRETO-1"},
        {"nivel": "VALOR-SECRETO-2"},
        {"formato": "csv"},  # el CSV sale de la API, no de la pantalla
        {"al": "VALOR-SECRETO-3"},
        {"orden": "VALOR-SECRETO-4"},
    ):
        r = cliente.get("/oportunidades", params=params)
        assert r.status_code == 400 and r.headers["content-type"].startswith("text/html")
        assert "VALOR-SECRETO" not in r.text and "csv" not in r.text.split("<main")[1]
    assert hacer(Doble()).get(f"/evaluaciones/{ID_A}", params={"x": "1"}).status_code == 400


def test_las_pantallas_llevan_las_cabeceras_de_seguridad_y_no_store(hacer):
    cliente = hacer(Doble([_fila()], [_detalle()]))
    for ruta in ("/oportunidades", f"/evaluaciones/{ID_A}", f"/evaluaciones/{ID_B}"):
        h = cliente.get(ruta).headers
        assert h["cache-control"] == "no-store"
        assert "script-src 'self'" in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "same-origin" and h["x-robots-tag"] == "noindex"


# --- Instante, enlaces y fechas ---------------------------------------------------------------


def _enlaces(texto: str, **atributos) -> list[str]:
    patron = re.compile(r'<a [^>]*?href="([^"]*)"[^>]*>')
    return [html.unescape(m.group(1)) for m in patron.finditer(texto)]


def test_exportar_csv_lleva_los_mismos_filtros_el_mismo_al_y_formato_csv(hacer):
    cliente = hacer(Doble([_fila()]))
    texto = cliente.get(
        "/oportunidades",
        params={"nivel": "COMPRAR_YA", "comercio": "homedepot", "orden": "-ganancia"},
    ).text
    (exportar,) = [e for e in _enlaces(texto) if "formato=csv" in e]
    partes = urlsplit(exportar)
    consulta = parse_qs(partes.query)
    assert partes.path == "/api/v1/evaluaciones"
    assert consulta == {
        "vista": ["vigentes"],
        "resultado": ["NIVEL_ASIGNADO"],
        "nivel": ["COMPRAR_YA"],
        "comercio": ["homedepot"],
        "orden": ["-ganancia"],
        "al": [AL_TEXTO],
        "formato": ["csv"],
    }


def test_el_al_va_en_el_campo_oculto_en_siguiente_y_en_las_pestanas(hacer):
    cliente = hacer(Doble([_fila()], siguiente="cursor-opaco"))
    texto = cliente.get("/oportunidades", params={"al": "2026-11-18T10:00:00-07:00"}).text
    assert f'<input type="hidden" name="al" value="{AL_TEXTO}">' in texto
    (siguiente,) = [e for e in _enlaces(texto) if "despues_de" in e]
    consulta = parse_qs(urlsplit(siguiente).query)
    assert consulta["despues_de"] == ["cursor-opaco"] and consulta["al"] == [AL_TEXTO]
    assert 'rel="next"' in texto and f'hx-get="{html.escape(siguiente)}"' in texto
    # "Actualizar" es el único que no lo lleva: pide lo de este momento (DEC-360).
    actualizar = re.search(
        r'<a class="boton boton-mini" href="([^"]*)"[^>]*>[^<]*<i[^>]*i-actualizar', texto
    )
    assert actualizar and "al=" not in html.unescape(actualizar.group(1))
    enlaces_de_vista = [
        e
        for e in _enlaces(texto)
        if e.startswith("/oportunidades?") and e != html.unescape(actualizar.group(1))
    ]
    assert len(enlaces_de_vista) >= 5
    assert all(parse_qs(urlsplit(e).query)["al"] == [AL_TEXTO] for e in enlaces_de_vista)
    # Una vista solo con ``resultado`` cambia de pestaña y conserva el resto.
    referencia = [e for e in enlaces_de_vista if "SOLO_REFERENCIA" in e]
    assert referencia and "orden=" in referencia[0]


def test_historial_con_fecha_sola_usa_el_dia_completo_en_la_zona(hacer):
    doble = Doble([_fila()])
    r = hacer(doble).get(
        "/oportunidades",
        params={"vista": "historial", "desde": "2026-11-17", "hasta": "2026-11-18"},
    )
    assert r.status_code == 200
    filtro = doble.filtros[0]
    zona = ZoneInfo(ZONA)
    assert filtro.desde == dt.datetime(2026, 11, 17, 0, 0, tzinfo=zona)
    assert filtro.hasta == dt.datetime(2026, 11, 18, 23, 59, 59, 999999, tzinfo=zona)
    assert 'type="date" name="desde" value="2026-11-17"' in r.text
    # La vista Vigentes no muestra los campos de fecha.
    assert 'type="date"' not in hacer(doble).get("/oportunidades").text


def test_historial_acepta_iso_con_desfase_y_sin_zona_rechaza_la_fecha_sola(hacer):
    doble = Doble([_fila()])
    cliente = hacer(doble)
    iso = "2026-11-17T00:00:00-08:00"
    assert (
        cliente.get("/oportunidades", params={"vista": "historial", "desde": iso}).status_code
        == 200
    )
    assert doble.filtros[0].desde.utcoffset() == dt.timedelta(hours=-8)
    sin_zona = hacer(Doble(), zona=None).get(
        "/oportunidades", params={"vista": "historial", "desde": "2026-11-17"}
    )
    assert sin_zona.status_code == 400 and "2026-11-17" not in sin_zona.text
    mala = cliente.get("/oportunidades", params={"vista": "historial", "desde": "2026-13-45"})
    assert mala.status_code == 400 and "2026-13-45" not in mala.text


# --- Ausentes y canales -----------------------------------------------------------------------


def test_un_dato_ausente_se_pinta_con_raya_larga(hacer):
    cliente = hacer(Doble([_fila(precio=None)], [_detalle(precio=None, observada=None)]))
    lista = cliente.get("/oportunidades").text
    assert re.search(
        r'data-encabezado="Precio" class="num[^"]*">\s*<span class="ausente">—</span>', lista
    )
    detalle = cliente.get(f"/evaluaciones/{ID_A}").text
    assert "<dt>Precio de oferta</dt><dd>—</dd>" in detalle
    assert "$0" not in detalle


@pytest.mark.parametrize(
    ("resultado", "se_ve"),
    [
        (Resultado.NIVEL_ASIGNADO, True),
        (Resultado.SIN_NIVEL, True),
        (Resultado.REVISION_MANUAL, False),
        (Resultado.SOLO_REFERENCIA, False),
        (Resultado.DESCARTADA, False),
    ],
)
def test_el_canal_elegido_solo_con_nivel_asignado_o_sin_nivel(hacer, resultado, se_ve):
    detalle = _detalle(resultado=Codigo.de(resultado))
    texto = hacer(Doble([], [detalle])).get(f"/evaluaciones/{ID_A}").text
    assert ("Canal elegido: Amazon" in texto) is se_ve
    assert ('<span class="ins nivel-3">Elegido</span>' in texto) is se_ve


def test_s33_con_dos_renglones_cuando_el_canal_del_nivel_y_el_elegido_difieren(hacer):
    distinto = _detalle(canal_del_nivel=Codigo.de(Canal.LOCAL))
    texto = hacer(Doble([], [distinto])).get(f"/evaluaciones/{ID_A}").text
    assert "Mejor ganancia total: Amazon" in texto and "Mejor nivel: Venta local" in texto
    igual = hacer(Doble([], [_detalle()])).get(f"/evaluaciones/{ID_A}").text
    assert "Mejor ganancia total" not in igual and "Mejor nivel" not in igual


def test_un_rechazo_de_validacion_solo_muestra_motivo_carga_y_renglon(hacer):
    rechazo = _detalle(
        resultado=Codigo.de(Resultado.RECHAZADA_VALIDACION),
        producto=None,
        precio=None,
        canales=(),
        canal_elegido=None,
        motivo_rechazo=Codigo.de("PRECIO INVÁLIDO"),
        que_significa="El precio es cero, negativo o no es un número",
        id_carga=UUID(int=0x38C1),
        renglon=7,
    )
    texto = hacer(Doble([], [rechazo])).get(f"/evaluaciones/{ID_A}").text
    assert "Precio inválido" in texto and "no es un número" in texto and "<dd>7</dd>" in texto
    assert "Los dos canales" not in texto and "¿Es buen precio?" not in texto


def test_el_detalle_enlaza_la_historia_y_la_entrada(hacer):
    detalle = _detalle(id_anterior=ID_B, id_siguiente=UUID(int=0xA003), ya_no_recomendada=True)
    texto = hacer(Doble([], [detalle])).get(f"/evaluaciones/{ID_A}", params={"al": AL_TEXTO}).text
    assert f'href="/evaluaciones/{ID_B}?al=2026-11-18T17%3A00%3A00Z"' in texto
    assert "Ya no recomendada" in texto
    assert f'href="/api/v1/evaluaciones/{ID_A}/entrada"' in texto


# --- Estáticos y lista de la guía §13 ---------------------------------------------------------


def test_los_estaticos_nuevos_se_sirven(hacer):
    cliente = hacer(Doble())
    for ruta, tipo in (
        ("/estaticos/htmx.min.js", "javascript"),
        ("/estaticos/oip.css", "css"),
        ("/estaticos/fuentes/InterVariable-subset.woff2", ""),
        ("/estaticos/fuentes/InterVariable-Italic-subset.woff2", ""),
        ("/estaticos/fuentes/LICENSE-OFL.txt", "text"),
    ):
        r = cliente.get(ruta)
        assert r.status_code == 200 and tipo in r.headers["content-type"], ruta
    assert "cache-control" not in cliente.get("/estaticos/htmx.min.js").headers


def test_las_huellas_de_los_archivos_de_terceros_son_las_de_vendor_md():
    estaticos = WEB / "estaticos"
    filas = re.findall(
        r"^\| `([^`]+)` \|.*`([0-9a-f]{64})`", (estaticos / "VENDOR.md").read_text("utf-8"), re.M
    )
    assert {nombre for nombre, _ in filas} == {
        "htmx.min.js",
        "fuentes/InterVariable-subset.woff2",
        "fuentes/InterVariable-Italic-subset.woff2",
        "fuentes/LICENSE-OFL.txt",
        "iconos.svg",
        "LICENSE-LUCIDE.txt",
    }
    for nombre, huella in filas:
        assert hashlib.sha256((estaticos / nombre).read_bytes()).hexdigest() == huella, nombre
    assert (estaticos / "htmx.min.js").stat().st_size == 52182


_COLOR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")


def _plantillas() -> list[Path]:
    return sorted((WEB / "plantillas").glob("*.html"))


def test_ningun_color_literal_fuera_de_los_tokens():
    fuentes = [*_plantillas(), *WEB.rglob("*.py")]
    assert len(fuentes) > 8
    for archivo in fuentes:
        assert not _COLOR.search(archivo.read_text("utf-8")), archivo.name
    css = (WEB / "estaticos" / "oip.css").read_text("utf-8")
    # Un solo bloque de tokens: cada color trae su par claro y oscuro (DEC-360).
    (tokens,) = re.findall(r":root\s*\{[^}]*\}", css)
    assert "color-scheme: light dark;" in tokens and tokens.count("light-dark(") > 40
    sueltos = re.sub(r"light-dark\((?:[^()]|\([^()]*\))*\)", "", tokens)
    assert not _COLOR.search(sueltos), "un color sin su par para el otro tema"
    assert not _COLOR.search(re.sub(r":root\s*\{[^}]*\}", "", css))
    assert "@import" not in css and "http" not in css


def test_las_plantillas_no_llevan_nada_que_la_csp_bloquee():
    prohibidos = {
        "style=": re.compile(r"\sstyle\s*=", re.I),
        "on*=": re.compile(r"\son[a-z]+\s*=", re.I),
        "hx-on": re.compile(r"\bhx-on"),
        "|safe": re.compile(r"\|\s*safe\b"),
        "|tojson": re.compile(r"\|\s*tojson\b"),
        "script en línea": re.compile(r"<script(?![^>]*\ssrc=)", re.I),
        "autoescape off": re.compile(r"autoescape\s+false", re.I),
    }
    for archivo in _plantillas():
        texto = archivo.read_text("utf-8")
        for nombre, patron in prohibidos.items():
            assert not patron.search(texto), f"{archivo.name}: {nombre}"


def test_la_pagina_completa_no_pide_nada_fuera_del_servicio(hacer):
    texto = hacer(Doble([_fila()])).get("/oportunidades").text
    assert "http://" not in texto.replace("https://tienda.example.com", "")
    assert '<script src="/estaticos/htmx.min.js" defer></script>' in texto
    assert '"selfRequestsOnly": true' in texto and '"allowEval": false' in texto


# --- Ajuste a la maqueta aprobada ("OIP — Maqueta: Oportunidades y Detalle") ------------------


def test_oportunidades_trae_filtros_en_menu_ya_no_recomendadas_y_leyenda(hacer):
    cliente = hacer(Doble([_fila()]))
    texto = cliente.get("/oportunidades").text
    menus = re.findall(
        r'<button class="boton-filtro[^"]*" type="button" popovertarget="([^"]+)"', texto
    )
    assert len(menus) == 8 and all(f'id="{m}" popover' in texto for m in menus)
    assert f'href="/evaluaciones/{ID_A}" title="Ver cómo se evaluó">' in texto
    assert "Ninguna por ahora" in texto and "Cómo se leen las insignias" in texto
    # Solo en la pestaña Oportunidades vigentes sale el bloque vacío.
    otra = cliente.get("/oportunidades", params={"resultado": "SOLO_REFERENCIA"}).text
    assert "Ninguna por ahora" not in otra


def test_el_detalle_pone_los_canales_lado_a_lado_y_pliega_datos_e_historia(hacer):
    texto = hacer(Doble([], [_detalle()])).get(f"/evaluaciones/{ID_A}").text
    assert '<table class="canales">' in texto
    assert '<details class="plegable">\n<summary><h2>Datos usados</h2>' in texto
    assert "<summary><h2>Historia y versión</h2>" in texto


def test_la_fila_enlaza_al_comercio_y_a_amazon_y_tacha_el_precio_antes(hacer):
    fila = _fila(
        antes=_monto("129.00"),
        enlace_comercio="https://tienda.example.com/p/1",
        enlace_amazon="https://tienda.example.com/dp/1",
    )
    texto = hacer(Doble([fila])).get("/oportunidades").text
    assert '<s class="antes">$129.00</s>' in texto
    assert (
        'href="https://tienda.example.com/p/1" rel="noopener noreferrer" target="_blank"' in texto
    )
    assert (
        'href="https://tienda.example.com/dp/1" rel="noopener noreferrer" target="_blank">Amazon ↗'
        in texto
    )
    # Un enlace que no es http(s) no se pinta.
    malo = _fila(enlace_comercio="javascript:alert(1)", enlace_amazon="ftp://x")
    texto = hacer(Doble([malo])).get("/oportunidades").text
    assert "javascript:" not in texto and "ftp://" not in texto
