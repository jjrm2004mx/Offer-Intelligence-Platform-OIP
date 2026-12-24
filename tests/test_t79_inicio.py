"""T79: la pantalla Inicio (CMP-85), las barras (CMP-86), el tema, los iconos y los errores del
tablero (DEC-360; DEC-188).

Las pantallas corren con ``TestClient`` sobre la lectura en memoria y ofertas ya evaluadas por el
motor. Datos sintéticos; ninguna prueba abre la red.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from configurable_datos import AL, HORA, MIN, OFERTAS
from oip.adquisicion.pausas import Pausa
from oip.lectura.formato import Monto
from oip.persistencia.adquisicion import Latido
from oip.web import barras
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from oip.web.vistas import _comun
from oip.web.vistas._comun import tiempo_de
from oip.web.vistas.cargas import _duracion
from pantalla import activa, menu
from test_t42_api import ENTORNO, secretos_en
from test_t79_lectura import HD, SIN_HISTORIAL, Lado

CLAVE = "clave-sintetica-t79"
WEB = Path(__file__).resolve().parent.parent / "src" / "oip" / "web"
HTML = {"Accept": "text/html,application/xhtml+xml"}


def _llano(html: str) -> str:
    texto = re.sub(r"<[^>]+>", " ", html)
    return " ".join(texto.replace("&nbsp;", " ").replace("\u00a0", " ").split())


@pytest.fixture(scope="module")
def credenciales():
    token, linea = generar_token("lector")
    return linea_usuario("jesus", CLAVE), token, linea


@pytest.fixture
def abrir(tmp_path, credenciales):
    """Un cliente con sesión sobre la lectura de un ``Lado``."""

    def _abrir(lado: Lado, *, entrar: bool = True) -> TestClient:
        secretos_en(tmp_path, credenciales)
        ajustes = AjustesWeb.desde_entorno(ENTORNO)
        reloj = lambda: AL  # noqa: E731
        app = crear_app(
            lado.lectura,
            ajustes,
            Acceso.desde_archivos(tmp_path, ajustes, reloj),
            reloj,
            zona="America/Tijuana",
        )
        cliente = TestClient(app, follow_redirects=False, headers=HTML)
        if entrar:
            datos = {"usuario": "jesus", "contrasena": CLAVE}
            r = cliente.post("/entrar", data=datos)
            assert (r.status_code, r.headers["location"]) == (303, "/")
        return cliente

    return _abrir


# --- Inicio ----------------------------------------------------------------------------------


@pytest.mark.scenario("C12")
def test_inicio_dice_que_conviene_hoy_y_cuanto_dejaria(abrir):
    pagina = abrir(Lado()).get("/").text
    texto = _llano(pagina)
    assert activa(pagina) == "Inicio" and menu(pagina)[0] == ("/", "Inicio")
    assert "Viernes 18 de diciembre Hoy hay 3 ofertas que convienen" in texto
    assert "Ganancia posible $435.01" in texto and "Precios al día hace 2 h" in texto
    # Cada nivel lleva a sus ofertas, también los que están en cero.
    for codigo, nombre, cuantas in (
        ("COMPRAR_YA", "Comprar ya", 0),
        ("MUY_RECOMENDABLE", "Muy recomendable", 1),
        ("VIGILAR", "Vigilar", 1),
    ):
        assert re.search(
            rf'<a href="/oportunidades\?nivel={codigo}"[^>]*>.*?{nombre}<strong>{cuantas}</strong>',
            pagina,
        )
    # Las mejores primero, cada una con su enlace al detalle.
    mejores = pagina.split('id="mejores"')[1].split("</section>")[0]
    assert re.findall(r"T-79[A-E]", _llano(mejores)) == ["T-79A", "T-79B", "T-79C"]
    assert mejores.count('href="/evaluaciones/') == 3
    assert "$49.73 $248.65 con 5" in _llano(mejores)


def test_inicio_con_una_sola_oferta_y_sin_ninguna(abrir):
    una = _llano(abrir(Lado(ofertas=OFERTAS[:1])).get("/").text)
    assert "Hoy hay 1 oferta que conviene" in una
    ninguna = abrir(Lado(ofertas=())).get("/").text
    texto = _llano(ninguna)
    assert "Hoy no hay ofertas que convengan" in texto and "Ganancia posible —" in texto
    assert "Sin ofertas que convengan por ahora" in texto
    assert 'href="/configuracion/compra"' in ninguna and 'class="r-vacio"' in ninguna


def test_inicio_dice_lo_que_le_toca_a_jesus(abrir):
    lado = Lado()
    lado.t.cargar(SIN_HISTORIAL, instante=AL - MIN)
    lado.adq.guardar_pausa(Pausa(HD, AL - HORA, AL + 5 * HORA, 1, 3, 10))
    lado.adq.guardar_pausa(Pausa("walmart", AL - HORA, None, 2, 3, 10))
    lado.adq.crear_trabajos([lado.trabajo(n, AL - HORA) for n in range(8)])
    lado.adq.latido(Latido(True, 1, AL - 3 * HORA))
    pagina = abrir(lado).get("/").text
    pendientes = pagina.split('id="pendientes"')[1].split("</section>")[0]
    assert re.findall(r"<strong>([^<]+)</strong>", pendientes) == [
        "Home Depot está en pausa",
        "Walmart está en pausa",
        "El Worker no da señal",
        "Home Depot llegó a su tope de hoy",
        "1 oferta por revisar",
    ]
    texto = _llano(pendientes)
    assert "Se reanuda el 18 dic 2026, 14:00. Puedes adelantarlo." in texto
    assert "No se consulta hasta que lo reanudes." in texto
    assert "Se reportó hace 3 h." in texto and "8 de 8 consultas" in texto
    assert re.findall(r'<a class="renglon" href="([^"]+)"', pendientes)[-2:] == [
        "/configuracion/busqueda",
        "/revision-manual",
    ]


def test_inicio_sin_pendientes_lo_dice(abrir):
    lado = Lado()
    lado.adq.latido(Latido(True, 1, AL - MIN))
    texto = _llano(abrir(lado).get("/").text)
    assert "Nada pendiente. OIP sigue trabajando solo." in texto
    assert "Worker Activo" in texto and "Consultas de Home Depot 0 de 8" in texto


def test_inicio_ensena_los_descuentos_mas_altos_por_evaluar(abrir):
    lado = Lado()
    lado.descubrir(1, AL - HORA, 7)
    pagina = abrir(lado).get("/").text
    bloque = pagina.split('id="descuentos"')[1].split("</section>")[0]
    assert bloque.count('<li><a class="renglon"') == 5
    assert "$40.00" in bloque and "60.0 % menos" in _llano(bloque)
    # El enlace al comercio lo abre la persona, en otra pestaña y sin decir de dónde viene.
    assert bloque.count('rel="noopener noreferrer" target="_blank"') == 5
    assert "Descubiertos hoy 7" in _llano(pagina)


def test_inicio_a_un_instante_y_sin_parametros_ajenos(abrir):
    cliente = abrir(Lado())
    ayer = _llano(cliente.get("/", params={"al": "2026-12-17T12:00:00-08:00"}).text)
    assert "Jueves 17 de diciembre Hoy no hay ofertas que convengan" in ayer
    r = cliente.get("/", params={"otro": "valor-malo-123"})
    assert r.status_code == 400 and "valor-malo-123" not in r.text


def test_inicio_no_lleva_nada_en_linea(abrir):
    pagina = abrir(Lado()).get("/").text
    assert not re.search(r"\sstyle=|\son\w+=|hx-on|javascript:", pagina)
    assert not re.search(r"<script(?![^>]*\bsrc=)", pagina)


# --- Barras ----------------------------------------------------------------------------------


def _monto(valor: str) -> Monto:
    return Monto.de(Decimal(valor))


def _margen(venta: str, costos: str, compra: str, queda: str, devoluciones="0", castigo="0"):
    return SimpleNamespace(
        precio_venta=_monto(venta),
        costo_venta=_monto(costos),
        costo_compra=_monto(compra),
        devoluciones=_monto(devoluciones),
        castigo=_monto(castigo),
        margen_ajustado=_monto(queda),
    )


def _lugares(filas) -> list[tuple[str, str, str, str, str]]:
    return [(b.concepto, b.cifra, b.clase, b.x, b.ancho) for b in filas]


def test_la_cascada_empieza_cada_resta_donde_termino_la_anterior():
    filas = barras.cascada(_margen("100", "20", "50", "25", devoluciones="5"))
    assert _lugares(filas) == [
        ("Se vende en", "$100.00", "es-foco", "0.00%", "100.00%"),
        ("− Costos de venta", "$20.00", "es-resta", "80.00%", "20.00%"),
        ("− Costo de compra", "$50.00", "es-resta", "30.00%", "50.00%"),
        ("− Devoluciones", "$5.00", "es-resta", "25.00%", "5.00%"),
        ("= Ganas por unidad", "$25.00", "es-ganancia", "0.00%", "25.00%"),
    ]  # el castigo en cero no ocupa renglón


def test_una_perdida_baja_de_cero_y_nada_se_sale_del_ancho():
    filas = barras.cascada(_margen("100", "20", "100", "-25", castigo="5"))
    assert [b.concepto for b in filas][3] == "− Castigo por baja"
    ultima = filas[-1]
    assert (ultima.cifra, ultima.clase) == ("−$25.00", "es-perdida")
    assert (ultima.x, ultima.ancho) == ("0.00%", "20.00%")  # de −25 a 0 en 125
    assert filas[0].x == "20.00%"  # el cero ya no está en la orilla
    for b in filas:
        x, ancho = (Decimal(v.rstrip("%")) for v in (b.x, b.ancho))
        assert 0 <= x and x + ancho <= Decimal("100.01")


def test_la_cascada_del_viaje():
    viaje = SimpleNamespace(
        ganancia_oportunidades=_monto("80"), costo=_monto("20"), ganancia=_monto("60")
    )
    assert _lugares(barras.cascada_de_viaje(viaje)) == [
        ("Dejan las ofertas", "$80.00", "es-foco", "0.00%", "100.00%"),
        ("− Costo del viaje", "$20.00", "es-resta", "75.00%", "25.00%"),
        ("= Te queda", "$60.00", "es-ganancia", "0.00%", "75.00%"),
    ]


def _detalle(precio, antes=None, **referencias):
    de = dict.fromkeys(
        (
            "precio_habitual",
            "precio_mercado_hoy",
            "msrp",
            "minimo_60_dias_amazon",
            "precio_venta_amazon",
            "valor_referencia_usados",
        )
    )
    de |= {k: _monto(v) for k, v in referencias.items()}
    return SimpleNamespace(
        precio=precio and _monto(precio),
        antes=antes and _monto(antes),
        referencias=SimpleNamespace(**de),
    )


def test_la_comparacion_va_de_menor_a_mayor_y_marca_la_oferta():
    filas = barras.comparacion_de_precios(
        _detalle("40", "160", precio_habitual="80", precio_venta_amazon="120")
    )
    assert [(b.concepto, b.clase, b.ancho) for b in filas] == [
        ("Precio de oferta", "es-foco", "25.00%"),
        ("Precio habitual", "", "50.00%"),
        ("Precio de venta en Amazon", "", "75.00%"),
        ("Precio “antes”", "", "100.00%"),
    ]
    assert barras.comparacion_de_precios(_detalle("40")) == ()
    assert barras.comparacion_de_precios(_detalle(None, "160")) == ()


def test_una_cascada_en_ceros_no_divide_entre_cero():
    filas = barras.cascada(_margen("0", "0", "0", "0"))
    assert {(b.x, b.ancho) for b in filas} == {("0%", "0%")}


@pytest.mark.parametrize(
    ("segundos", "texto"),
    [
        (None, None),
        (0, "menos de 1 s"),
        (59, "59 s"),
        (60, "1 min"),
        (3600, "1 h"),
        (3725, "1 h 2 min"),
    ],
)
def test_la_duracion_de_una_carga_se_lee_en_palabras(segundos, texto):
    assert _duracion(segundos) == texto


@pytest.mark.parametrize(
    ("horas", "texto"),
    [
        ("4.20", "4 h 12 min"),
        ("3.0", "3 h"),
        ("0.75", "45 min"),
        ("1.9999", "2 h"),
        ("0", "0 min"),
    ],
)
def test_el_tiempo_de_un_viaje_no_se_lee_como_hora(horas, texto):
    assert tiempo_de(Decimal(horas)) == texto


# --- Tema ------------------------------------------------------------------------------------


@pytest.mark.parametrize("tema", ["claro", "oscuro"])
def test_el_tema_elegido_se_queda_en_todas_las_pantallas(abrir, tema):
    cliente = abrir(Lado())
    assert "data-tema" not in cliente.get("/").text  # sin elegir manda el sistema
    r = cliente.post(
        "/tema", data={"tema": tema}, headers={"Referer": "http://testserver/viajes?al=x"}
    )
    assert (r.status_code, r.headers["location"]) == (303, "/viajes?al=x")
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=strict" in r.headers["set-cookie"]
    for ruta in ("/", "/oportunidades", "/entrar"):
        assert f'<html lang="es" data-tema="{tema}">' in cliente.get(ruta).text
    assert f'value="{tema}" aria-pressed="true"' in cliente.get("/").text
    cliente.post("/tema", data={"tema": "sistema"})
    assert "data-tema" not in cliente.get("/").text


def test_el_tema_no_acepta_otra_cosa_ni_otro_sitio(abrir):
    cliente = abrir(Lado())
    r = cliente.post("/tema", data={"tema": "rosa-123"})
    assert r.status_code == 400 and "rosa-123" not in r.text
    ajeno = {"Origin": "https://otro.example.com"}
    assert cliente.post("/tema", data={"tema": "claro"}, headers=ajeno).status_code == 403
    # Volver nunca lleva a otro sitio.
    for referer in ("https://otro.example.com/x", "http://testserver//otro.example.com/x", ""):
        r = cliente.post("/tema", data={"tema": "claro"}, headers={"Referer": referer})
        assert re.fullmatch(r"/(?!/).*|/", r.headers["location"]), referer


# --- Iconos y errores ------------------------------------------------------------------------


def _iconos_en_uso() -> set[str]:
    usados: set[str] = set()
    for archivo in (*(WEB / "plantillas").glob("*.html"), *WEB.rglob("*.py")):
        texto = archivo.read_text("utf-8")
        usados |= set(re.findall(r'\bicono\("([a-z-]+)"', texto))
        usados |= set(re.findall(r"\bicono i-([a-z-]+)", texto))
        usados |= set(re.findall(r'enlace_menu\("[^"]+", "[^"]+", "([a-z-]+)"\)', texto))
        usados |= set(re.findall(r'\bicono="([a-z-]+)"', texto))
    return usados | set(_comun._ICONO_DE_CATEGORIA.values())


def test_cada_icono_que_se_usa_existe_en_la_tira():
    css = (WEB / "estaticos" / "oip.css").read_text("utf-8")
    clases = set(re.findall(r"\.i-([a-z-]+)", css))
    usados = _iconos_en_uso()
    assert len(usados) > 40 and usados <= clases, usados - clases
    # Una celda de 24 por icono, y nada en la tira que pinte con color propio.
    tira = (WEB / "estaticos" / "iconos.svg").read_text("utf-8")
    ancho = int(re.search(r'viewBox="0 0 (\d+) 24"', tira)[1])
    assert ancho == 24 * len(clases)
    assert "<script" not in tira and "http" not in tira.replace("http://www.w3.org/2000/svg", "")


def test_cada_categoria_tiene_su_icono():
    from oip.catalogos import Categoria
    from oip.lectura.formato import Codigo

    iconos = [_comun.icono_de(Codigo.de(c)) for c in Categoria]
    assert "articulos" not in iconos and len(set(iconos)) == len(iconos)
    assert _comun.icono_de(None) == "articulos"


def test_un_error_en_el_navegador_es_una_pantalla_con_salida(abrir):
    cliente = abrir(Lado())
    r = cliente.get("/no-existe-123")
    assert r.status_code == 404 and r.headers["content-type"].startswith("text/html")
    assert "Esa dirección no existe." in r.text and menu(r.text) and "no-existe-123" not in r.text
    # La API sigue contestando en JSON y quien no ha entrado no ve el menú.
    api = cliente.get("/api/v1/no-existe", headers={"Accept": "text/html"})
    assert api.headers["content-type"].startswith("application/problem+json")
    sin_sesion = abrir(Lado(), entrar=False).get("/no-existe-123")
    assert "<nav" not in sin_sesion.text


def test_una_falla_inesperada_no_ensena_el_motivo(abrir, monkeypatch):
    lado = Lado()

    def truena(_al: dt.datetime):
        raise RuntimeError("secreto-123")

    monkeypatch.setattr(lado.lectura, "hoy", truena)
    cliente = abrir(lado)
    cliente = TestClient(
        cliente.app, follow_redirects=False, headers=HTML, cookies=cliente.cookies,
        raise_server_exceptions=False,
    )  # fmt: skip
    r = cliente.get("/")
    assert r.status_code == 500 and "secreto-123" not in r.text
    assert "Algo falló" in r.text and menu(r.text)
