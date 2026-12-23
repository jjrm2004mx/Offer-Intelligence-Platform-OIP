"""T79: las pantallas de Configuración (CMP-96; DEC-361, DEC-362).

Un navegador de mentira (``Pagina``) lee el HTML como lo haría el de verdad: junta los campos que
mandaría el formulario, escribe en ellos por su nombre y envía. Así las pruebas recorren lo que
Jesús hace, con el catálogo, el motor y los repositorios de verdad. Nada consulta comercios.
"""

from __future__ import annotations

import datetime as dt
import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from config_v4 import configuracion_v4
from configurable_datos import AL, Tablero
from oip.configurable.catalogo import secciones
from oip.configurable.recalculo import Recalculador
from oip.configurable.servicio import Configurador
from oip.persistencia.configurable import Avance, RepositorioCambiosMemoria
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.repositorios import RepositorioMemoria
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from pantalla import activa, menu
from test_t42_api import ENTORNO, secretos_en

MIN = dt.timedelta(minutes=1)
CLAVE = "clave-sintetica-t79"
HTMX = {"HX-Request": "true"}
SLUGS = [s.slug for s in secciones(configuracion_v4().contenido)]
MUY = "levels.thresholds.MUY_RECOMENDABLE.min_real_discount_pct"
COMPRAR_YA = "levels.thresholds.COMPRAR_YA.min_real_discount_pct"
MINIMO = "levels.min_per_unit.amount"
#: Lo que nunca se enseña: el chat de Telegram y el equipo que puede consultar comercios.
PRIVADO = {
    "alerts__telegram__chat_id": 7300079,
    "acquisition__authorized_host": "EQUIPO-SINTETICO-79",
}


class Pagina(HTMLParser):
    """Los formularios de una página: ``acciones`` y, de cada una, lo que el navegador mandaría."""

    def __init__(self, texto: str) -> None:
        super().__init__(convert_charrefs=True)
        self.texto = texto
        self.formularios: dict[str, dict[str, list[str]]] = {}
        self.ids: set[str] = set()
        self._formulario: dict[str, list[str]] | None = None
        self._apagado = 0
        self._lista: tuple[str, list[str]] | None = None
        self._area: tuple[str, list[str]] | None = None
        self.feed(texto)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if a.get("id"):
            assert a["id"] not in self.ids, f"id repetido: {a['id']}"
            self.ids.add(a["id"])
        if tag == "form":
            self._formulario = self.formularios.setdefault(a.get("action") or "", {})
        elif tag == "fieldset" and "disabled" in a:
            self._apagado += 1
        if self._formulario is None or self._apagado or "disabled" in a:
            return
        nombre = a.get("name")
        if tag == "input" and nombre:
            if a.get("type") in ("checkbox", "radio") and "checked" not in a:
                return
            self._formulario.setdefault(nombre, []).append(a.get("value") or "")
        elif tag == "select" and nombre:
            self._lista = (nombre, [])
        elif tag == "option" and self._lista is not None:
            valor = a.get("value") or ""
            if "selected" in a or not self._lista[1]:
                self._lista[1][:] = [valor]
        elif tag == "textarea" and nombre:
            self._area = (nombre, [])

    def handle_data(self, data: str) -> None:
        if self._area is not None:
            self._area[1].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._formulario = None
        elif tag == "fieldset" and self._apagado:
            self._apagado -= 1
        elif tag == "select" and self._lista is not None and self._formulario is not None:
            self._formulario.setdefault(self._lista[0], []).append(self._lista[1][0])
            self._lista = None
        elif tag == "textarea" and self._area is not None and self._formulario is not None:
            escrito = "".join(self._area[1])
            # El navegador quita el primer salto de línea de un textarea.
            self._formulario.setdefault(self._area[0], []).append(escrito.removeprefix("\n"))
            self._area = None


@pytest.fixture(scope="module")
def credenciales():
    token, linea_token = generar_token("lector")
    return linea_usuario("jesus", CLAVE), token, linea_token


class Sitio:
    """El tablero web sobre las ofertas de ``configurable_datos``, con la sesión de Jesús."""

    def __init__(self, directorio, credenciales, *, t=None, cambios=None, entrar=True) -> None:
        secretos_en(directorio, credenciales)
        self.t = t if t is not None else Tablero(configuracion_v4(**PRIVADO))
        self.ahora = AL
        self.token = credenciales[1]
        ajustes = AjustesWeb.desde_entorno(ENTORNO)

        def reloj() -> dt.datetime:
            # Cada consulta al reloj es un poco después, como en un servidor de verdad.
            self.ahora += dt.timedelta(milliseconds=1)
            return self.ahora

        self.consultas = ConsultasLecturaMemoria(
            self.t.repo, self.t.version.configuracion, "America/Tijuana"
        )
        self.app = crear_app(
            self.consultas,
            ajustes,
            Acceso.desde_archivos(directorio, ajustes, reloj),
            reloj,
            zona="America/Tijuana",
            configurador=Configurador(
                cambios if cambios is not None else self.t.cambios,
                al_guardar=self.consultas.usar_configuracion,
            ),
        )
        self.cliente = TestClient(self.app, follow_redirects=False)
        if entrar:
            datos = {"usuario": "jesus", "contrasena": CLAVE}
            assert self.cliente.post("/entrar", data=datos).status_code == 303

    def abrir(self, ruta: str, estado: int = 200, **cabeceras: str) -> str:
        r = self.cliente.get(ruta, headers=cabeceras)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:300])
        return r.text

    def llenar(self, slug: str, **cambios: str | list[str]) -> dict[str, list[str]]:
        """Abre una sección y escribe en sus campos (``__`` en lugar de punto)."""
        pagina = Pagina(self.abrir(f"/configuracion/{slug}"))
        formulario = dict(pagina.formularios[f"/configuracion/{slug}"])
        for clave, valor in cambios.items():
            nombre = clave.replace("__", ".")
            assert nombre in formulario or nombre.endswith(".quitar"), nombre
            formulario[nombre] = valor if isinstance(valor, list) else [valor]
        return formulario

    def enviar(self, ruta: str, formulario, estado: int, **cabeceras: str):
        r = self.cliente.post(ruta, data=formulario, headers=cabeceras)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:400])
        return r

    def guardar(self, slug: str, **cambios: str) -> str:
        """Llena, guarda y sigue la redirección. Devuelve la página."""
        r = self.enviar(f"/configuracion/{slug}", self.llenar(slug, **cambios), 303)
        return self.abrir(r.headers["location"])


@pytest.fixture
def sitio(tmp_path, credenciales):
    return Sitio(tmp_path, credenciales)


def _llano(html: str) -> str:
    """El texto de la página en una línea, sin etiquetas."""
    texto = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    texto = re.sub(r"<[^>]+>", " ", texto)
    return " ".join(texto.replace("&nbsp;", " ").replace("\u00a0", " ").split())


# --- Todas las rutas -------------------------------------------------------------------------

RUTAS = [
    "/configuracion",
    "/configuracion?q=ganancia",
    *[f"/configuracion/{slug}" for slug in SLUGS],
    "/configuracion/historial",
    "/configuracion/historial/1",
    "/configuracion/avance",
]


@pytest.mark.scenario("C12")
@pytest.mark.parametrize("ruta", RUTAS)
def test_cada_pantalla_abre_y_no_lleva_nada_en_linea(sitio, ruta):
    pagina = sitio.abrir(ruta)
    Pagina(pagina)  # ningún id repetido
    assert not re.search(r"\sstyle=|\son\w+=|hx-on|javascript:", pagina)
    assert not re.search(r"<script(?![^>]*\bsrc=)", pagina)
    for privado in PRIVADO.values():
        assert str(privado) not in pagina
    if ruta != "/configuracion/avance":
        assert activa(pagina) == "Configuración"


@pytest.mark.parametrize("ruta", RUTAS)
def test_sin_entrar_no_se_ve_nada(tmp_path, credenciales, ruta):
    sitio = Sitio(tmp_path, credenciales, entrar=False)
    r = sitio.cliente.get(ruta, headers={"Accept": "text/html"})
    assert (r.status_code, r.headers["location"]) == (303, "/entrar")
    r = sitio.cliente.get(ruta, headers=HTMX)
    assert r.status_code == 401 and r.headers["hx-redirect"] == "/entrar"


def test_configuracion_esta_en_el_menu(sitio):
    assert ("/configuracion", "Configuración") in menu(sitio.abrir("/oportunidades"))


# --- El índice -------------------------------------------------------------------------------


def test_el_indice_ensena_las_doce_secciones_con_sus_valores(sitio):
    pagina = sitio.abrir("/configuracion")
    for slug in SLUGS:
        assert f'href="/configuracion/{slug}"' in pagina
    texto = _llano(pagina)
    assert "Se cargó desde un archivo" in texto
    assert "Comercios encendidos Ninguno" in texto  # lo que no se cambia aquí
    assert "Qué comprar" in texto and "Descuentos y precios" in texto


def test_buscar_un_valor_lleva_a_su_campo(sitio):
    pagina = sitio.abrir("/configuracion?q=descuento+comprar+ya")
    enlace = re.search(r'class="renglon" href="([^"]+)"', pagina)[1]
    assert enlace.startswith("/configuracion/compra#c-levels-thresholds-COMPRAR_YA")
    ruta, _, id_ = enlace.partition("#")
    assert id_ in Pagina(sitio.abrir(ruta)).ids
    fragmento = sitio.abrir("/configuracion?q=descuento", **HTMX)
    assert "<html" not in fragmento and "<nav" not in fragmento and "renglon" in fragmento
    assert "Ningún valor con esas palabras" in sitio.abrir("/configuracion?q=xyzzy")


# --- Ver una sección -------------------------------------------------------------------------


@pytest.mark.parametrize("slug", SLUGS)
def test_guardar_sin_tocar_nada_no_cambia_nada(sitio, slug):
    """Lo que el navegador manda de una página sin cambios vuelve a los mismos valores."""
    formulario = sitio.llenar(slug)
    r = sitio.enviar(f"/configuracion/{slug}", formulario, 303)
    assert r.headers["location"] == f"/configuracion/{slug}?sin_cambios=1"
    assert "No había nada que guardar" in sitio.abrir(r.headers["location"])
    assert len(sitio.t.cambios.historial(AL, 9)) == 1


@pytest.mark.parametrize("slug", SLUGS)
def test_cada_campo_tiene_su_control_su_nombre_y_su_ayuda(sitio, slug):
    texto = sitio.abrir(f"/configuracion/{slug}")
    pagina = Pagina(texto)
    enviados = pagina.formularios[f"/configuracion/{slug}"]
    contenido = sitio.t.version.configuracion.contenido
    seccion = next(s for s in secciones(contenido) if s.slug == slug)
    for campo in seccion.campos():
        nombres = {n for n in enviados if n == campo.clave or n.startswith(f"{campo.clave}.")}
        assert nombres, campo.clave
        id_ = "c-" + campo.clave.replace(".", "-")
        assert id_ in pagina.ids and f"{id_}-estado" in pagina.ids
    # Cada referencia de accesibilidad apunta a algo que existe.
    for ids in re.findall(r'(?:aria-describedby|aria-labelledby|for)="([^"]+)"', texto):
        for id_ in ids.split():
            assert id_ in pagina.ids, id_


def test_una_seccion_o_una_version_que_no_existen(sitio):
    assert "Esa sección de Configuración no existe." in sitio.abrir("/configuracion/nada", 404)
    for numero in ("99", "abc", "0", "1" * 30, "%D9%A3", "-1"):
        assert "Esa versión no existe." in sitio.abrir(f"/configuracion/historial/{numero}", 404)
    sitio.abrir("/configuracion/compra?otro=1", 400)


# --- Ver qué pasaría -------------------------------------------------------------------------


def test_la_vista_previa_dice_que_ofertas_cambian_antes_de_guardar(sitio):
    formulario = sitio.llenar("compra", **{MUY.replace(".", "__"): "60 %"})
    r = sitio.enviar("/configuracion/compra/vista-previa", formulario, 200, **HTMX)
    texto = _llano(r.text)
    assert "1 cambio sin guardar. De tus 5 ofertas, 1 sube de nivel." in texto
    assert "1 te llegaría como aviso." in texto
    assert "MarcaT T-79B" in texto and "Antes: 70 %" in texto
    assert "Guardar 1 cambio" in texto
    assert "<html" not in r.text and r.text.count('hx-swap-oob="true"') > 5
    assert " disabled" not in r.text
    assert len(sitio.t.cambios.historial(AL, 9)) == 1  # no guardó nada


def test_la_vista_previa_con_un_error_lo_dice_en_su_campo(sitio):
    formulario = sitio.llenar("compra", **{MUY.replace(".", "__"): "90"})
    r = sitio.enviar("/configuracion/compra/vista-previa", formulario, 200, **HTMX)
    texto = _llano(r.text)
    assert "Corrige 1 valor para guardar." in texto
    assert "No puede pedir más que Comprar ya (80 %)." in texto
    assert f'href="#c-{MUY.replace(".", "-")}"' in r.text
    assert re.search(r'id="guardar"[^>]* disabled', r.text)


@pytest.mark.parametrize(
    ("slug", "cambio", "frase"),
    [
        ("avisos", {"alerts__no_repeat_hours": "48"}, "Se usa desde el próximo aviso"),
        ("viajes", {"trips__call__min_profit": "90"}, "Los viajes se vuelven a calcular"),
        ("clientes", {"client_search__max_age_minutes": "90"}, "Se usa desde la próxima búsqueda"),
        (
            "busqueda",
            {"acquisition__tracking__every_hours": "12"},
            "Se usa desde la siguiente vuelta",
        ),
        ("costos", {"shipping__unknown_weight__packaging": "2.5"}, "Ninguna de tus 5 ofertas"),
    ],
)
def test_cada_seccion_dice_cuando_se_nota_el_cambio(sitio, slug, cambio, frase):
    formulario = sitio.llenar(slug, **cambio)
    r = sitio.enviar(f"/configuracion/{slug}/vista-previa", formulario, 200, **HTMX)
    assert "1 cambio sin guardar." in _llano(r.text) and frase in _llano(r.text)


# --- Guardar y deshacer ----------------------------------------------------------------------


@pytest.mark.scenario("C12")
def test_guardar_y_deshacer(sitio):
    pagina = sitio.guardar("compra", **{MUY.replace(".", "__"): "60"}, nota="Quiero  más ofertas ")
    texto = _llano(pagina)
    assert "Listo, 1 cambio guardado." in texto and "70 % 60 %" in texto
    assert "Tus ofertas se vuelven a calcular en menos de un minuto." in texto
    cambio = sitio.t.cambios.cambio(2)
    assert (cambio.autor, cambio.nota) == ("jesus", "Quiero más ofertas")
    # El campo ya enseña el valor nuevo, sin "Antes".
    assert Pagina(pagina).formularios["/configuracion/compra"][MUY] == ["60"]
    assert "Antes:" not in texto
    # Deshacer es un clic: regresa a la versión de antes y lo dice en la misma sección.
    deshacer = Pagina(pagina).formularios["/configuracion/regresar"]
    assert deshacer == {"version": ["1"], "base": ["2"], "seccion": ["compra"]}
    r = sitio.enviar("/configuracion/regresar", deshacer, 303)
    assert r.headers["location"] == "/configuracion/compra?guardado=3"
    pagina = sitio.abrir(r.headers["location"])
    assert "Listo, volviste a los valores de antes." in _llano(pagina)
    assert Pagina(pagina).formularios["/configuracion/compra"][MUY] == ["70"]


def test_las_demas_pantallas_usan_el_valor_nuevo_de_inmediato(sitio):
    """La lectura del tablero (umbrales de Oportunidades, comercios de los filtros) toma la
    configuración que se acaba de guardar."""
    sitio.guardar("compra", **{COMPRAR_YA.replace(".", "__"): "77"})
    umbral = sitio.consultas._config.contenido.levels.thresholds["COMPRAR_YA"]
    assert umbral.min_real_discount_pct == 77


def test_con_un_error_la_pagina_vuelve_con_lo_escrito(sitio):
    formulario = sitio.llenar(
        "compra", **{MUY.replace(".", "__"): "setenta", MINIMO.replace(".", "__"): "12"}
    )
    formulario["nota"] = ["mi nota"]
    r = sitio.enviar("/configuracion/compra", formulario, 422)
    pagina = Pagina(r.text)
    escrito = pagina.formularios["/configuracion/compra"]
    assert escrito[MUY] == ["setenta"] and escrito[MINIMO] == ["12"]
    assert escrito["nota"] == ["mi nota"]
    assert "Escribe un número." in _llano(r.text) and 'aria-invalid="true"' in r.text
    # Sin scripts hay que poder corregir y enviar otra vez.
    assert not re.search(r'id="guardar"[^>]* disabled', r.text)
    assert len(sitio.t.cambios.historial(AL, 9)) == 1


def test_una_nota_muy_larga_no_pierde_los_cambios(sitio):
    formulario = sitio.llenar("compra", **{MINIMO.replace(".", "__"): "12"})
    formulario["nota"] = ["x" * 501]
    r = sitio.enviar("/configuracion/compra", formulario, 422)
    assert "La nota es muy larga" in _llano(r.text)
    assert Pagina(r.text).formularios["/configuracion/compra"][MINIMO] == ["12"]


def test_si_otra_pestana_guardo_primero_vuelve_con_los_cambios_para_revisar(sitio):
    formulario = sitio.llenar("compra", **{MINIMO.replace(".", "__"): "12"})
    sitio.guardar("compra", **{MUY.replace(".", "__"): "60"})
    r = sitio.enviar("/configuracion/compra", formulario, 409)
    texto = _llano(r.text)
    assert "Alguien guardó otros valores mientras editabas." in texto
    nuevo = Pagina(r.text).formularios["/configuracion/compra"]
    assert nuevo["base"] == ["2"] and nuevo[MINIMO] == ["12"] and nuevo[MUY] == ["60"]
    assert not re.search(r'id="guardar"[^>]* disabled', r.text)
    assert "1 cambio sin guardar." in texto
    # Al volver a guardar desde ahí, entra con los dos cambios.
    r = sitio.enviar("/configuracion/compra", nuevo, 303)
    guardado = sitio.t.cambios.activa(AL + MIN).configuracion.contenido.levels
    assert guardado.min_per_unit.amount == 12
    assert guardado.thresholds["MUY_RECOMENDABLE"].min_real_discount_pct == 60


def test_se_agrega_y_se_quita_una_tienda(sitio):
    formulario = sitio.llenar("tiendas")
    formulario |= {
        "stores.+1.clave": ["hd-1034"],
        "stores.+1.retailer": ["homedepot"],
        "stores.tp-cv.quitar": ["si"],
    }
    r = sitio.enviar("/configuracion/tiendas", formulario, 303)
    texto = _llano(sitio.abrir(r.headers["location"]))
    assert "Listo, 2 cambios guardados." in texto
    assert "hd-1034: No estaba Se agregó" in texto and "tp-cv: En la lista Se quitó" in texto
    tiendas = sitio.t.cambios.activa(AL + MIN).configuracion.contenido.stores
    assert "hd-1034" in tiendas and "tp-cv" not in tiendas


# --- El recálculo a la vista -----------------------------------------------------------------


def test_la_banda_cuenta_el_avance_hasta_terminar(sitio):
    sitio.guardar("compra", **{MUY.replace(".", "__"): "60"})
    assert 'hx-trigger="every 3s"' in sitio.abrir("/configuracion/avance", **HTMX)
    sitio.t.cambios.anotar_avance(2, Avance(5, 2, 1))
    banda = sitio.abrir("/configuracion/avance", **HTMX)
    assert "Recalculando tus ofertas: 2 de 5" in _llano(banda) and "hx-get" in banda
    sitio.t.cambios.anotar_avance(2, Avance(5, 5, 1, AL + MIN))
    banda = sitio.abrir("/configuracion/avance", **HTMX)
    assert "Tus ofertas ya usan los valores nuevos: 1 cambió de nivel" in _llano(banda)
    assert "hx-get" not in banda  # ya no se vuelve a pedir
    # Terminado, el índice no la enseña más.
    assert "ya usan los valores nuevos" not in sitio.abrir("/configuracion")


def test_si_la_ingesta_no_esta_corriendo_lo_dice(sitio):
    sitio.guardar("compra", **{MUY.replace(".", "__"): "60"})
    sitio.ahora = AL + 11 * MIN
    banda = sitio.abrir("/configuracion/avance", **HTMX)
    assert "Revisa que oip-ingesta esté encendido." in _llano(banda)
    assert 'hx-trigger="every 15s"' in banda


def test_un_cambio_que_no_mueve_ofertas_no_tiene_banda(sitio):
    pagina = sitio.guardar("avisos", alerts__no_repeat_hours="48")
    assert "Listo, 1 cambio guardado." in _llano(pagina) and 'id="avance"' not in pagina


def test_despues_del_recalculo_oportunidades_ensena_el_nivel_nuevo(sitio):
    sitio.guardar("compra", **{MUY.replace(".", "__"): "60"})
    Recalculador(sitio.t.repo, sitio.t.cambios, nuevo_id=sitio.t.ids).tick(AL + MIN)
    sitio.ahora = AL + 2 * MIN
    lista = _llano(sitio.abrir("/oportunidades?nivel=MUY_RECOMENDABLE"))
    assert "T-79A" in lista and "T-79B" in lista and "T-79C" not in lista


# --- El historial ----------------------------------------------------------------------------


def test_el_historial_cuenta_cada_version_y_deja_volver(sitio):
    sitio.guardar("compra", **{MINIMO.replace(".", "__"): "12"})
    sitio.ahora += MIN
    sitio.guardar("avisos", alerts__no_repeat_hours="48", nota="Muchos avisos")
    pagina = sitio.abrir("/configuracion/historial")
    texto = _llano(pagina)
    assert texto.count("Cambiaste 1 valor") == 2 and "Se cargó desde un archivo" in texto
    assert "Ganancia mínima en dólares: $10.00 $12.00" in texto and "Muchos avisos" in texto
    assert 'href="/configuracion/historial/1"' in pagina
    assert 'href="/configuracion/historial/3"' not in pagina  # la que ya se usa
    # Ver qué cambiaría antes de volver.
    version = sitio.abrir("/configuracion/historial/1")
    texto = _llano(version)
    assert "2 valores cambian" in texto and "$12.00 $10.00" in texto
    formulario = Pagina(version).formularios["/configuracion/regresar"]
    r = sitio.enviar("/configuracion/regresar", formulario, 303)
    assert r.headers["location"] == "/configuracion/historial?guardado=4"
    texto = _llano(sitio.abrir(r.headers["location"]))
    assert "Listo, volviste a los valores de antes." in texto
    assert "Volviste a valores anteriores" in texto
    assert "Son los mismos valores que usas ahora" in _llano(
        sitio.abrir("/configuracion/historial/1")
    )


def test_volver_con_una_pagina_vieja_primero_ensena_que_cambiaria(sitio):
    sitio.guardar("compra", **{MINIMO.replace(".", "__"): "12"})
    sitio.guardar("avisos", alerts__no_repeat_hours="48")
    viejo = {"version": ["1"], "base": ["2"], "seccion": ["compra"]}
    r = sitio.enviar("/configuracion/regresar", viejo, 303)
    assert r.headers["location"] == "/configuracion/historial/1"
    assert len(sitio.t.cambios.historial(AL + MIN, 9)) == 3


def test_un_autor_distinto_y_un_archivo_se_nombran(sitio):
    sitio.t.guardar("compra", AL, autor="maria", levels__min_per_unit__amount="12")
    texto = _llano(sitio.abrir("/configuracion"))
    assert "maria cambió 1 valor" in texto


# --- Quién puede guardar ---------------------------------------------------------------------


def test_un_token_lee_pero_no_guarda(sitio):
    formulario = sitio.llenar("compra", **{MINIMO.replace(".", "__"): "12"})
    con_token = TestClient(
        sitio.app, headers={"Authorization": f"Bearer {sitio.token}"}, follow_redirects=False
    )
    assert con_token.get("/configuracion/compra").status_code == 200
    for ruta in ("/configuracion/compra", "/configuracion/compra/vista-previa"):
        assert con_token.post(ruta, data=formulario).status_code == 403
    datos = {"version": "1", "base": "1"}
    assert con_token.post("/configuracion/regresar", data=datos).status_code == 403
    assert len(sitio.t.cambios.historial(AL, 9)) == 1


def test_sin_sesion_o_desde_otro_sitio_no_se_guarda(sitio):
    formulario = sitio.llenar("compra", **{MINIMO.replace(".", "__"): "12"})
    ajeno = sitio.cliente.post(
        "/configuracion/compra", data=formulario, headers={"Origin": "https://otro.example.com"}
    )
    assert ajeno.status_code == 403
    sin_sesion = TestClient(sitio.app, follow_redirects=False)
    assert sin_sesion.post("/configuracion/compra", data=formulario).status_code in (303, 401)
    assert len(sitio.t.cambios.historial(AL, 9)) == 1


@pytest.mark.parametrize(
    "malo", [{}, {"base": ""}, {"base": "x"}, {"base": "1" * 19}, {"base": "-1"}, {"base": "٣"}]
)
def test_un_formulario_sin_su_version_se_rechaza(sitio, malo):
    r = sitio.enviar("/configuracion/compra", {**malo, MINIMO: "12"}, 400)
    assert "El formulario no está completo." in _llano(r.text)


def test_un_formulario_enorme_se_rechaza(sitio):
    formulario = sitio.llenar("listas", lists__luxury_brands="x" * 600_000)
    r = sitio.cliente.post("/configuracion/listas", data=formulario)
    assert r.status_code in (400, 413)


def test_sin_permiso_de_guardar_se_ve_y_no_se_cambia(tmp_path, credenciales):
    t = Tablero()
    solo_lee = RepositorioCambiosMemoria(t.repo, puede_guardar=False)
    sitio = Sitio(tmp_path, credenciales, t=t, cambios=solo_lee)
    pagina = sitio.abrir("/configuracion/compra")
    assert "Aquí solo puedes ver los valores." in _llano(pagina)
    assert "<fieldset" in pagina and re.search(r"<fieldset[^>]* disabled", pagina)
    assert 'id="guardar"' not in pagina and "hx-post" not in pagina
    assert "Aquí solo puedes ver los valores." in _llano(sitio.abrir("/configuracion"))
    formulario = {"base": ["1"], MINIMO: ["12"]}
    r = sitio.enviar("/configuracion/compra", formulario, 403)
    assert "no tiene permiso de guardar" in _llano(r.text)


def test_sin_configuracion_en_la_base_explica_que_hacer(tmp_path, credenciales):
    vacio = RepositorioCambiosMemoria(RepositorioMemoria())
    sitio = Sitio(tmp_path, credenciales, cambios=vacio)
    for ruta in ("/configuracion", "/configuracion/compra", "/configuracion/historial"):
        assert "oip config cargar" in sitio.abrir(ruta, 503)


def test_sin_configurador_las_pantallas_no_truenan(tmp_path, credenciales):
    sitio = Sitio(tmp_path, credenciales)
    sitio.app.state.configurador = None
    assert "La base todavía no tiene una configuración." in sitio.abrir("/configuracion", 503)
