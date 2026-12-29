"""DEC-358, con la forma de DEC-360: color de la interfaz, filtros en menús y listas a todo lo
ancho; Descubiertos con lo más reciente arriba, orden por columna y filtros (categoría, página,
comercio, seguimiento)."""

from __future__ import annotations

import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from test_t77_descubiertos import MIN, Ingesta77, T, _con_minimo, _producto

WEB = Path(__file__).parent.parent / "src" / "oip" / "web"


@pytest.fixture
def cliente(tmp_path) -> TestClient:
    from oip.web.acceso import Acceso, generar_token, linea_usuario
    from oip.web.ajustes import AjustesWeb
    from oip.web.app import crear_app as crear_web
    from test_t42_api import ENTORNO, secretos_en

    ing = Ingesta77(_con_minimo(5))
    # Página "tool-deals" (tools): tres productos vistos hace 2 minutos.
    ing.descubrir(
        productos=[
            _producto("100000001", "249.00", "98.88"),  # 60.3 %
            _producto("100000002", "100.00", "70.00"),  # 30 %
            _producto("100000003", None, "9.97"),  # sin descuento anunciado
        ]
    )
    # Otra página, sin categoría de OIP, vista un minuto después: va arriba por omisión. El mínimo
    # es 5 % (la configuración de abajo).
    ing.descubrir(
        categoria_oip=None,
        nao=24,
        visto=T - MIN,
        productos=[_producto("100000004", "50.00", "45.00")],  # 10 %
    )
    lectura = ConsultasLecturaMemoria(ing.base, ing.config, "America/Tijuana", adquisicion=ing.adq)
    token, linea_token = generar_token("lector")
    secretos_en(tmp_path, (linea_usuario("ana", "clave-sintetica-9f3"), token, linea_token))
    ajustes = AjustesWeb.desde_entorno(ENTORNO)
    reloj = lambda: T  # noqa: E731
    acceso = Acceso.desde_archivos(tmp_path, ajustes, reloj)
    web = crear_web(lectura, ajustes, acceso, reloj, zona=ZoneInfo("America/Tijuana"))
    return TestClient(web, headers={"Authorization": f"Bearer {token}"})


def _items(html: str) -> list[str]:
    return re.findall(r'data-item="([0-9]+)"', html)


@pytest.mark.scenario("C12")
def test_por_omision_lo_visto_mas_reciente_va_arriba(cliente):
    html = cliente.get("/descubiertos").text
    assert _items(html)[0] == "100000004"
    assert 'data-clave="visto" aria-sort="descending"' in html
    assert "3 de 3 descubiertos" in html  # el que no trae descuento no se muestra


@pytest.mark.scenario("C12")
def test_orden_por_descuento_mayor_y_menor(cliente):
    mayor = _items(cliente.get("/descubiertos?orden=-descuento").text)
    menor = _items(cliente.get("/descubiertos?orden=descuento").text)
    assert mayor == ["100000001", "100000002", "100000004"]
    assert menor == ["100000004", "100000002", "100000001"]


@pytest.mark.scenario("C12")
def test_cada_encabezado_ordena_y_el_activo_invierte(cliente):
    html = cliente.get("/descubiertos?orden=-descuento&pagina=tool-deals").text
    encabezados = dict(
        re.findall(r'data-clave="([a-z]+)"[^>]*><a class="ordenar" href="([^"]+)"', html)
    )
    # El comercio y el modelo van bajo el producto, el precio de antes bajo el actual, la página
    # bajo la categoría y las veces bajo "Visto" (DEC-360).
    assert set(encabezados) == {
        "producto", "ahora", "descuento", "categoria", "seguimiento", "visto",
    }  # fmt: skip
    # El activo pasa a menor primero; los demás conservan el filtro.
    assert encabezados["descuento"] == "/descubiertos?pagina=tool-deals&amp;orden=descuento"
    assert encabezados["producto"] == "/descubiertos?pagina=tool-deals&amp;orden=producto"
    assert encabezados["ahora"] == "/descubiertos?pagina=tool-deals&amp;orden=-ahora"
    assert _items(cliente.get("/descubiertos?orden=ahora").text)[0] == "100000004"


@pytest.mark.scenario("C12")
def test_filtros_por_categoria_pagina_y_busqueda(cliente):
    sin = _items(cliente.get("/descubiertos?categoria=ninguna").text)
    herramientas = _items(cliente.get("/descubiertos?categoria=tools&orden=-descuento").text)
    assert sin == ["100000004"]
    assert herramientas == ["100000001", "100000002"]
    assert _items(cliente.get("/descubiertos?q=mod-002").text) == ["100000002"]
    vacio = cliente.get("/descubiertos?seguimiento=CON_OBSERVACION")
    assert _items(vacio.text) == [] and "Sin descubiertos con estos filtros" in vacio.text
    # Un campo vacío del formulario es un campo sin usar.
    assert len(_items(cliente.get("/descubiertos?categoria=&pagina=&orden=").text)) == 3


@pytest.mark.scenario("C12")
def test_htmx_recibe_solo_la_tabla_y_un_orden_desconocido_es_400(cliente):
    fragmento = cliente.get("/descubiertos?orden=-veces", headers={"HX-Request": "true"})
    assert "<nav" not in fragmento.text and 'id="tabla-descubiertos"' in fragmento.text
    assert cliente.get("/descubiertos?orden=precio").status_code == 400
    assert cliente.get("/descubiertos?otro=1").status_code == 400


@pytest.mark.scenario("C12")
def test_los_filtros_van_en_menus_que_no_estorban_a_la_lista(cliente):
    for ruta in ("/articulos", "/descubiertos"):
        html = cliente.get(ruta).text
        assert 'type="search" name="q"' in html, ruta
        assert 'class="contenedor contenedor-ancho"' in html, ruta
        # Cada botón abre su menú, que está cerrado mientras no se pide.
        botones = re.findall(r'popovertarget="(filtro-[a-z]+)"', html)
        assert botones and all(f'<div class="menu" id="{b}" popover>' in html for b in botones)
    # Lo elegido se ve arriba de la lista y se quita de uno en uno.
    filtrado = cliente.get("/descubiertos?categoria=tools&pagina=tool-deals").text
    assert re.findall(r'<a class="elegido" href="([^"]+)"[^>]*>([^<]+)<', filtrado) == [
        ("/descubiertos?pagina=tool-deals", "Herramientas"),
        ("/descubiertos?categoria=tools", "tool-deals"),
    ]


def test_la_interfaz_tiene_color_de_marca_en_ambos_temas():
    css = (WEB / "estaticos" / "oip.css").read_text("utf-8")
    (raiz,) = re.findall(r":root\s*\{[^}]*\}", css)
    for token in ("--primary", "--marca-suave", "--encabezado", "--encabezado-texto"):
        colores = re.search(rf"{token}:\s*light-dark\(hsl\(([^()]+)\), hsl\(([^()]+)\)\);", raiz)
        assert colores, token
    # La marca ya no es gris: tiene matiz y saturación, en claro y en oscuro.
    primario = re.search(r"--primary:\s*light-dark\(hsl\(([^()]+)\), hsl\(([^()]+)\)\);", raiz)
    for color in primario.groups():
        tono, saturacion, _ = color.split()
        assert tono == "226" and int(saturacion.rstrip("%")) >= 50


@pytest.mark.scenario("C12")
def test_ver_mas_alarga_la_misma_lista(cliente):
    """DEC-360: la lista se pinta por partes; los demás siguen contados."""
    html = cliente.get("/descubiertos?limite=2&orden=-descuento").text
    assert _items(html) == ["100000001", "100000002"]
    assert "Se ven 2 de 3 descubiertos" in html
    assert "Ver 1 más" in html
    enlace = re.search(r'id="ver-mas" href="([^"]+)"', html).group(1).replace("&amp;", "&")
    mas = cliente.get(enlace).text
    assert _items(mas) == ["100000001", "100000002", "100000004"]
    assert "ver-mas" not in mas and "3 de 3 descubiertos" in mas


@pytest.mark.parametrize("limite", ["0", "-1", "x", "99999", "٥"])
def test_un_limite_que_no_es_un_numero_es_400(cliente, limite):
    assert cliente.get("/descubiertos", params={"limite": limite}).status_code == 400
