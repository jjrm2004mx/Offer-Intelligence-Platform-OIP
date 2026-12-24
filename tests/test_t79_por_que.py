"""T79: el tablero explica por qué no conviene una oferta y qué le falta (CMP-85; DEC-360).

Inicio y Oportunidades juntan los motivos de las vigentes cuando ninguna conviene; Oportunidades
tiene su pestaña y el Detalle los dice con las cifras de esa oferta. Las pantallas corren con
``TestClient`` sobre ofertas ya evaluadas por el motor. Datos sintéticos; nada abre la red.
"""

from __future__ import annotations

import html
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from config_v4 import configuracion_v4
from configurable_datos import AL, OFERTAS, producto
from oip.catalogos import Motivo, Resultado
from oip.configurable.catalogo import secciones
from oip.lectura.formato import Codigo, Monto, Porcentaje
from oip.lectura.modelos import NoConvienen
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from oip.web.vistas import _motivos
from test_t42_api import ENTORNO, secretos_en
from test_t79_lectura import SIN_HISTORIAL, Lado

CLAVE = "clave-sintetica-t79"
HTML = {"Accept": "text/html,application/xhtml+xml"}
CSS = Path(__file__).resolve().parent.parent / "src" / "oip" / "web" / "estaticos" / "oip.css"
EN_CONTRA = "resultado=DESCARTADA&resultado=SIN_NIVEL&resultado=SOLO_REFERENCIA"
#: Lo que hay en producción hoy: ningún precio de venta y pocas lecturas.
SIN_CANAL = (
    OFERTAS[4],
    producto("T-79F", "Cepillo sintético", "55.00", "95.00", None),
)
#: Perdería dinero y le faltan lecturas: solo trae el precio de Amazon de hoy y el de ayer.
CON_PERDIDA = producto("T-79G", "Prensa sintética", "140.00", "150.00", "130.00")[:3]
#: Cuesta más que de costumbre.
CARA = producto("T-79H", "Nivel sintético", "147.00", "150.00", "140.00")


def _llano(texto: str) -> str:
    texto = html.unescape(re.sub(r"<[^>]+>", " ", texto)).replace("\u00a0", " ")
    return re.sub(r"\s+([.,])", r"\1", " ".join(texto.split()))


def _bloque(pagina: str, id_: str) -> str:
    return pagina.split(f'id="{id_}"', 1)[1].split("</section>", 1)[0]


def _filtros_puestos(pagina: str) -> list[str]:
    return re.findall(r'<a class="elegido"[^>]*>([^<]+)<', pagina)


@pytest.fixture
def abrir(tmp_path):
    """Un cliente con sesión sobre la lectura de un ``Lado``."""
    secretos_en(tmp_path, (linea_usuario("jesus", CLAVE), *generar_token("lector")))
    ajustes = AjustesWeb.desde_entorno(ENTORNO)

    def _abrir(*ofertas: list[dict]) -> TestClient:
        lado = Lado(ofertas=ofertas)
        acceso = Acceso.desde_archivos(tmp_path, ajustes, lambda: AL)
        app = crear_app(lado.lectura, ajustes, acceso, lambda: AL, zona="America/Tijuana")
        cliente = TestClient(app, follow_redirects=False, headers=HTML)
        datos = {"usuario": "jesus", "contrasena": CLAVE}
        assert cliente.post("/entrar", data=datos).status_code == 303
        cliente.lado = lado
        return cliente

    return _abrir


def _detalle(cliente: TestClient, modelo: str) -> str:
    id_ = cliente.lado.filas()[f"MarcaT {modelo}"].id
    r = cliente.get(f"/evaluaciones/{id_}")
    assert r.status_code == 200
    return r.text


# --- Inicio y Oportunidades ------------------------------------------------------------------


@pytest.mark.scenario("C12")
@pytest.mark.parametrize("ruta", ["/", "/oportunidades"])
def test_sin_ninguna_que_convenga_dicen_por_que(abrir, ruta):
    cliente = abrir(*SIN_CANAL, OFERTAS[3], CON_PERDIDA)
    pagina = cliente.get(ruta).text
    bloque = _bloque(pagina, "por-que-no")
    assert _llano(bloque.split("<ul", 1)[0]).endswith("Por qué ninguna conviene Ver las 4")
    renglones = [_llano(li) for li in re.findall(r"<li>(.*?)</li>", bloque, re.S)]
    # De la más común a la menos, con lo que quiere decir y cuántas la tienen.
    assert renglones == [
        "Sin historial suficiente Faltan lecturas de su precio para saber si el descuento es "
        "real. 3",
        "Sin canal disponible Falta su precio de venta en Amazon o local, o ese canal no lo "
        "admite. 2",
        "Margen negativo Se perdería dinero: comprarlo y venderlo cuesta más de lo que te "
        "pagarían. 1",
        "Sin nivel No llega al mínimo de ningún nivel. 1",
    ]
    assert re.findall(r'<progress value="(\d+)" max="(\d+)"', bloque) == [
        ("3", "4"), ("2", "4"), ("1", "4"), ("1", "4"),
    ]  # fmt: skip
    assert "Una oferta puede tener varios motivos." in _llano(bloque)
    assert 'href="/configuracion"' in bloque
    # Cada renglón abre justo las ofertas que cuenta.
    enlaces = [html.unescape(h) for h in re.findall(r'href="(/oportunidades[^"]*)"', bloque)]
    assert enlaces[0] == f"/oportunidades?{EN_CONTRA}" and len(enlaces) == 5
    for enlace, cuantas in zip(enlaces, (4, 3, 2, 1, 1), strict=True):
        lista = cliente.get(enlace).text
        assert lista.count('<tr class="abre">') == cuantas, enlace


def test_una_sola_oferta_con_un_solo_motivo_se_dice_en_singular(abrir):
    bloque = _llano(_bloque(abrir(OFERTAS[3]).get("/").text, "por-que-no"))
    assert "Ver la oferta" in bloque and "Una oferta puede tener" not in bloque
    assert "Sin nivel No llega al mínimo de ningún nivel. 1" in bloque


@pytest.mark.parametrize("ofertas", [OFERTAS, (), (SIN_HISTORIAL,)], ids=["hay", "nada", "espera"])
def test_con_alguna_que_conviene_o_sin_ninguna_en_contra_no_hay_nada_que_explicar(abrir, ofertas):
    cliente = abrir(*ofertas)
    for ruta in ("/", "/oportunidades"):
        assert "por-que-no" not in cliente.get(ruta).text


@pytest.mark.parametrize("consulta", ["comercio=homedepot", "vista=historial", "nivel=VIGILAR"])
def test_con_un_filtro_o_en_el_historial_oportunidades_no_lo_explica(abrir, consulta):
    """Ahí la lista está vacía por el filtro, no porque ninguna convenga."""
    pagina = abrir(*SIN_CANAL).get(f"/oportunidades?{consulta}").text
    assert "por-que-no" not in pagina and '<div class="vacio">' in pagina


def test_la_pestana_no_convienen_junta_las_descartadas_y_las_que_no_llegan(abrir):
    cliente = abrir(*OFERTAS, *SIN_CANAL[1:])

    def pestana(pagina: str) -> tuple[str, bool]:
        (marca, texto), = re.findall(
            r'<a href="[^"]*"( aria-current="[a-z]+")?[^>]*>(No convienen.*?)</a>', pagina
        )  # fmt: skip
        return _llano(texto), bool(marca)

    todas = cliente.get("/oportunidades").text
    assert pestana(todas) == ("No convienen 3", False)
    enlace = re.search(r'<a href="([^"]*)"[^>]*>No convienen', todas)[1]
    pagina = cliente.get(html.unescape(enlace)).text
    assert pestana(pagina) == ("No convienen 3", True)
    assert re.findall(r"T-79[A-F]", _llano(pagina.split("<tbody>")[1])) == [
        "T-79D", "T-79E", "T-79F",
    ]  # fmt: skip
    # La pestaña ya dice qué se ve: sus resultados no se repiten como filtros puestos.
    assert _filtros_puestos(pagina) == []
    con_motivo = cliente.get(f"/oportunidades?{EN_CONTRA}&motivo=SIN CANAL DISPONIBLE").text
    assert pestana(con_motivo) == ("No convienen", True)  # con un filtro, sin cuenta
    assert _filtros_puestos(con_motivo) == ["Sin canal disponible"]
    # Con uno solo de sus resultados sigue en la pestaña, y el filtro dice cuál.
    for resultado, filtro in (("DESCARTADA", "Descartada"), ("SOLO_REFERENCIA", "Solo referencia")):
        una = cliente.get(f"/oportunidades?resultado={resultado}").text
        assert pestana(una)[1] is True and _filtros_puestos(una) == [filtro]
    # Lo que espera revisión manual todavía puede convenir: no es de esta pestaña.
    revision = cliente.get("/oportunidades?resultado=REVISION_MANUAL").text
    assert pestana(revision)[1] is False


# --- Detalle ---------------------------------------------------------------------------------


@pytest.mark.scenario("C12")
def test_el_detalle_dice_que_le_falta_para_convenir(abrir):
    pagina = _detalle(abrir(*SIN_CANAL), "T-79E")
    frase = _llano(re.search(r'<p class="frase">(.*?)</p>', pagina, re.S)[1])
    assert frase == (
        "No se recomienda por ahora: sin canal disponible. Amazon: sin precio de venta, demanda "
        "desconocida. Venta local: sin precio local."
    )
    motivos = [_llano(li) for li in re.findall(r"<li>(.*?)</li>", _bloque(pagina, "motivos"), re.S)]
    assert motivos == [
        "Motivo principal: Sin canal disponible Falta su precio de venta en Amazon o local, o ese "
        "canal no lo admite. Poner en cuánto se vende cerca",
        "Sin historial suficiente Faltan lecturas de su precio para saber si el descuento es "
        "real. Cambiar cuántos se piden Precios de días anteriores 0 de 5 En días distintos 0 de 3",
    ]
    assert 'href="/configuracion/descuentos"' in _bloque(pagina, "motivos")


def test_el_detalle_dice_cuanto_se_perderia_y_cuanto_historial_lleva(abrir):
    cliente = abrir(CON_PERDIDA, CARA)
    pagina = _detalle(cliente, "T-79G")
    assert (
        "margen negativo. Amazon: pierdes $60.90 por unidad. Venta local: pierdes $60.90 por "
        in (_llano(pagina))
    )
    bloque = _bloque(pagina, "motivos")
    assert "Precios de días anteriores 1 de 5 En días distintos 1 de 3" in _llano(bloque)
    assert re.findall(r'<progress value="(\d+)" max="(\d+)"', bloque) == [("1", "5"), ("1", "3")]
    # Con el historial completo se compara contra lo de siempre.
    cara = _llano(_detalle(cliente, "T-79H"))
    assert (
        "mercado ya barato. Precio habitual $140.00 y hoy $147.00: 5.0 % más caro que de " in cara
    )
    assert "Precios de días anteriores" not in cara


def test_un_minimo_que_ya_se_cumplio_se_dice_sin_que_parezca_un_error(abrir):
    """Cuatro precios en cuatro días: falta uno de cinco, y para los días bastaban tres."""
    casi = producto("T-79J", "Garlopa sintética", "140.00", "150.00", "130.00")[:6]
    bloque = _bloque(_detalle(abrir(casi), "T-79J"), "motivos")
    assert "Precios de días anteriores 4 de 5 En días distintos 4 (bastan 3)" in _llano(bloque)
    assert re.findall(r'<progress value="(\d+)" max="(\d+)"', bloque) == [("4", "5"), ("3", "3")]


def test_lo_que_espera_revision_dice_que_la_resolveria_y_cuanto_lleva(abrir):
    pagina = _detalle(abrir(SIN_HISTORIAL), "T-79R")
    assert "sin historial suficiente. Qué la resolvería: más días de precios" in _llano(pagina)
    assert "Precios de días anteriores 0 de 5" in _llano(_bloque(pagina, "motivos"))


def test_una_que_conviene_no_lleva_motivos_en_contra(abrir):
    pagina = _detalle(abrir(*OFERTAS), "T-79A")
    assert "Pasa todas las reglas" in _llano(_bloque(pagina, "motivos"))
    assert "No se recomienda" not in pagina and "Motivo principal" not in pagina


HABITUAL = "Precio habitual $100.00 y hoy"


def _falsa(motivo: Motivo, descuento: str | None = None, *canales) -> SimpleNamespace:
    """Lo que ``en_concreto`` mira de un Detalle: habitual de $100.00 y precio según descuento."""
    porcentaje = None if descuento is None else Porcentaje.de(Decimal(descuento))
    return SimpleNamespace(
        motivo_principal=Codigo.de(motivo),
        canales=canales,
        referencias=SimpleNamespace(precio_habitual=Monto.de(Decimal("100"))),
        precio=Monto.de(Decimal("100") - (porcentaje.valor if porcentaje else 0)),
        descuento_real=porcentaje,
    )


@pytest.mark.parametrize(
    ("motivo", "descuento", "esperado"),
    [
        ("MERCADO_YA_BARATO", "4.5", f"{HABITUAL} $95.50: solo 4.5 % abajo de verdad"),
        ("SOLO_REFERENCIA", "20", f"{HABITUAL} $80.00: solo 20.0 % abajo de verdad"),
        ("MERCADO_YA_BARATO", "0.04", f"{HABITUAL} $99.96: cuesta lo de siempre"),
        ("MERCADO_YA_BARATO", "0", f"{HABITUAL} $100.00: cuesta lo de siempre"),
        ("MERCADO_YA_BARATO", "-60.52", f"{HABITUAL} $160.52: 60.5 % más caro que de costumbre"),
        # Un usado no guarda precio habitual ni, sin él, descuento: queda lo que quiere decir.
        ("MERCADO_YA_BARATO", None, "Su descuento real es muy bajo: ya se vende casi a ese precio"),
        ("EVITAR", None, "Está en tu lista de productos que no se compran nunca"),
        # Sin canales no hay causas ni pérdidas que contar.
        ("MARGEN_NEGATIVO", None, _motivos.textos.por_que_no("MARGEN NEGATIVO")),
        ("SIN_CANAL_DISPONIBLE", None, _motivos.textos.por_que_no("SIN CANAL DISPONIBLE")),
    ],
)  # fmt: skip
def test_la_frase_del_motivo_lleva_las_cifras_que_haya(motivo, descuento, esperado):
    frase = _motivos.en_concreto(_falsa(Motivo[motivo], descuento))
    assert frase.replace("\u00a0", " ") == esperado


def test_solo_cuenta_las_perdidas_de_los_canales_que_pierden():
    canales = [
        SimpleNamespace(canal=Codigo.de(c), margen_ajustado=m and Monto.de(Decimal(m)), causas=())
        for c, m in (("amazon", "-34.34"), ("local", None))
    ]
    frase = _motivos.en_concreto(_falsa(Motivo.MARGEN_NEGATIVO, None, *canales))
    assert frase == "Amazon: pierdes $34.34 por unidad"


# --- Las tablas de motivos -------------------------------------------------------------------


def test_cada_motivo_tiene_su_icono_y_cada_ajuste_una_seccion():
    codigos = {m.value for m in Motivo} | {Resultado.SIN_NIVEL.value}
    assert set(_motivos._ICONOS) == codigos
    clases = set(re.findall(r"\.i-([a-z-]+)", CSS.read_text("utf-8")))
    assert set(_motivos._ICONOS.values()) <= clases
    assert len(set(_motivos._ICONOS.values())) == len(codigos)
    assert _motivos.icono_del_motivo("OTRO") in clases
    slugs = {f"/configuracion/{s.slug}" for s in secciones(configuracion_v4().contenido)}
    assert {ruta for ruta, _ in _motivos._AJUSTES.values()} <= slugs
    # Un dato que falta, o quién lo vende, no se arregla con un valor.
    assert not _motivos._AJUSTES.keys() & {
        Motivo.SIN_CANAL_DISPONIBLE, Motivo.SIN_REFERENCIA_DE_USADOS, Motivo.VENDEDOR_EXTERNO,
        Motivo.COINCIDENCIA_NO_CONFIRMADA, Motivo.PARTICULAR, Motivo.DEMANDA_DESCONOCIDA,
    }  # fmt: skip


def test_sin_ninguna_en_contra_no_hay_bloque():
    assert _motivos.por_que_no(NoConvienen(0, ())) is None
