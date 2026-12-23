"""Pruebas de T60 de req-2026-0001-c-avisos-viajes: viajes y avisos en el tablero (CMP-56;
CTR-19).

La API (``/api/v1/viajes``, ``/api/v1/avisos?estado=no_entregado`` y ``/api/v1/tiendas/avisos``),
los bloques "En espera" y "Aviso no entregado" de Oportunidades, las pantallas Viajes y Tiendas,
y el viaje y el aviso de cada fila y del CSV. Datos sintéticos de ``lectura_datos`` (con
``sembrar_avisos``) sobre el adaptador en memoria, con la app de ``test_t43_vistas``. Nada
consulta comercios ni Telegram.
"""

import csv
import dataclasses
import html
import io
import re

import pytest
from fastapi.testclient import TestClient

import lectura_datos as datos
from lectura_datos import AL, B1, B2, B5, B7, POSTERIOR
from oip.catalogos import Confianza
from oip.persistencia.avisos import AvisoDeTienda, EstadoDeViajeGuardado, TipoAvisoDeTienda
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.viajes.rutas import MotivoNoIr, Recomendacion
from pantalla import activa, menu
from test_lectura_contrato import ZONA, _lectura_de
from test_t43_vistas import _app

AL_TEXTO = "2026-11-18T17:00:00Z"
DESPUES_TEXTO = "2026-11-18T21:00:00Z"
HTMX = {"HX-Request": "true"}
MALO = "<script>alert(1)</script>"
ESCAPADO = "&lt;script&gt;alert(1)&lt;/script&gt;"
B1_NOMBRE, B2_NOMBRE, B5_NOMBRE, B7_NOMBRE = (
    "MarcaT T-38A",
    "MarcaT T-38B",
    "Sierra circular sin código",
    "MarcaT T-38D",
)


@pytest.fixture
def lectura():
    """Una lectura propia por prueba: algunas cambian los avisos guardados."""
    generador = _lectura_de("memoria")
    yield next(generador)
    generador.close()


@pytest.fixture(scope="module")
def credenciales():
    from oip.web.acceso import generar_token, linea_usuario

    token, linea_token = generar_token("lector")
    return linea_usuario("ana", "clave-sintetica-9f3"), token, linea_token


@pytest.fixture
def hacer(tmp_path, credenciales):
    def _hacer(consultas, con_acceso=True):
        app = _app(consultas, tmp_path, credenciales)
        cabeceras = {"Authorization": f"Bearer {credenciales[1]}"} if con_acceso else {}
        return TestClient(app, headers=cabeceras, follow_redirects=False)

    return _hacer


@pytest.fixture
def cliente(hacer, lectura):
    return hacer(lectura.consultas)


def _con_v2(lectura):
    """La misma lectura con la configuración del esquema "2" (tiendas con distancia)."""
    return ConsultasLecturaMemoria(lectura.datos.repo, datos.CONFIG_V2, ZONA, avisos=lectura.avisos)


def _bloque(texto: str, id_: str) -> str:
    encontrado = re.search(
        rf'<section class="bloque"[^>]*data-bloque="{id_}".*?</section>', texto, re.S
    )
    assert encontrado, id_
    return encontrado.group(0)


def _fila_de(tabla: str, texto: str) -> str:
    """La fila de una tabla que contiene ``texto``."""
    return next(f for f in re.findall(r"<tr[^>]*>.*?</tr>", tabla, re.S) if texto in f)


# --- API ---------------------------------------------------------------------------------------


def test_api_viajes_da_el_viaje_ir_y_la_espera(cliente):
    r = cliente.get("/api/v1/viajes", params={"al": AL_TEXTO})
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert cuerpo["al"] == AL_TEXTO
    (viaje,) = cuerpo["viajes"]
    assert viaje["id"] == str(datos.VIAJE_1)
    assert viaje["tiendas"] == [datos.TIENDA_C9]
    assert viaje["zona"] == {"codigo": "ZONA_1", "texto": "Zona 1"}
    assert (viaje["km"], viaje["horas"]) == ("50", "3.0")
    assert viaje["costo"] == {"valor": "55.00", "texto": "$55.00"}
    assert viaje["ganancia"] == {"valor": "79.19", "texto": "$79.19"}
    assert viaje["llamar"] is False and viaje["sin_confirmar"] is True
    assert [o["id"] for o in viaje["oportunidades"]] == [str(B1)]
    assert viaje["oportunidades"][0]["producto"] == B1_NOMBRE
    (espera,) = cuerpo["en_espera"]
    assert espera["oportunidad"]["id"] == str(B2)
    assert espera["espera_hasta"]["utc"] == "2026-11-20T15:00:00Z"


@pytest.mark.scenario("C11")
@pytest.mark.scenario("C15 (d)")
def test_api_avisos_no_entregados_con_sus_oportunidades(cliente):
    r = cliente.get("/api/v1/avisos", params={"estado": "no_entregado", "al": AL_TEXTO})
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert cuerpo["estado"] == "no_entregado"
    assert [a["id"] for a in cuerpo["filas"]] == [str(datos.AVISO_C15D), str(datos.AVISO_C11)]
    agrupado, inmediato = cuerpo["filas"]
    assert agrupado["clase"] == {"codigo": "AGRUPADO", "texto": "Agrupado"}
    assert [o["id"] for o in agrupado["oportunidades"]] == [str(B5), str(B7)]
    assert [o["id"] for o in inmediato["oportunidades"]] == [str(B1)]
    assert inmediato["no_entregado"]["utc"] == "2026-11-18T16:45:00Z"
    assert inmediato["intentos"] == 4
    # Después, también el que a AL seguía por entregar.
    despues = cliente.get("/api/v1/avisos", params={"estado": "no_entregado", "al": DESPUES_TEXTO})
    assert [a["id"] for a in despues.json()["filas"]][0] == str(datos.AVISO_TARDE)


def test_api_avisos_exige_estado_no_entregado(cliente):
    for params in ({}, {"estado": "entregado"}, {"estado": ""}):
        r = cliente.get("/api/v1/avisos", params=params)
        assert r.status_code == 400, params
        assert "estado" in r.json()["detail"] and "entregado</" not in r.text
    r = cliente.get("/api/v1/avisos", params={"estado": "no_entregado", "otro": "1"})
    assert r.status_code == 400


@pytest.mark.scenario("C14 (b)")
def test_api_tiendas_avisos_pide_registrar_la_distancia(cliente):
    r = cliente.get("/api/v1/tiendas/avisos", params={"al": AL_TEXTO})
    assert r.status_code == 200, r.text
    filas = r.json()["filas"]
    assert [(f["tienda"], f["tipo"]["codigo"]) for f in filas] == [
        (datos.TIENDA_C14, "PRECIOS_DISTINTOS"),
        (datos.TIENDA_SIN_DISTANCIA, "SIN_DISTANCIA"),
    ]
    assert filas[1]["que_hacer"] == "Registra la distancia de tp-nueva"
    assert filas[0]["enviado"] is True and filas[1]["enviado"] is False


def test_las_rutas_nuevas_son_de_solo_lectura_y_con_acceso(hacer, lectura):
    sin = hacer(lectura.consultas, con_acceso=False)
    rutas = ("/api/v1/viajes", "/api/v1/avisos?estado=no_entregado", "/api/v1/tiendas/avisos")
    for ruta in rutas:
        r = sin.get(ruta)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer", ruta
    for ruta in ("/viajes", "/tiendas"):
        r = sin.get(ruta)
        assert r.status_code == 303 and r.headers["location"] == "/entrar", ruta
    con = hacer(lectura.consultas)
    for ruta in (*rutas, "/viajes", "/tiendas"):
        assert con.post(ruta).status_code == 405, ruta


def test_un_al_invalido_es_400_sin_el_valor(cliente):
    for ruta in ("/api/v1/viajes", "/api/v1/tiendas/avisos"):
        r = cliente.get(ruta, params={"al": "ayer<x>"})
        assert r.status_code == 400 and "ayer" not in r.text, ruta


# --- Oportunidades ----------------------------------------------------------------------------


@pytest.mark.scenario("C11")
@pytest.mark.scenario("C15 (d)")
def test_oportunidades_muestra_aviso_no_entregado_con_r11_y_r12(cliente):
    texto = cliente.get("/oportunidades", params={"al": AL_TEXTO}).text
    bloque = _bloque(texto, "aviso-no-entregado")
    assert ">Avisos que no llegaron</h2>" in bloque
    # El agrupado de C15 (d) con sus dos oportunidades (R11 y R12) y el inmediato de C11.
    filas = re.findall(r"<tr>.*?</tr>", bloque.split("<tbody>")[1], re.S)
    assert len(filas) == 2
    assert "Agrupado" in filas[0]
    assert html.escape(B5_NOMBRE) in filas[0] and B7_NOMBRE in filas[0]
    assert filas[0].index(html.escape(B5_NOMBRE)) < filas[0].index(B7_NOMBRE)
    assert "Inmediato" in filas[1] and B1_NOMBRE in filas[1]
    assert f'href="/evaluaciones/{B1}"' in filas[1]
    assert 'class="ins ins-peligro">Aviso no entregado' in filas[1]


def test_oportunidades_muestra_el_bloque_en_espera(cliente):
    texto = cliente.get("/oportunidades", params={"al": AL_TEXTO}).text
    bloque = _bloque(texto, "en-espera")
    assert "En espera de juntar un viaje" in bloque and B2_NOMBRE in bloque
    assert datos.TIENDA_C9 in bloque and "20 nov 2026, 07:00" in bloque
    assert 'href="/viajes"' in bloque
    assert "data-reservado=" not in texto  # sin huecos invisibles (DEC-360)


def test_los_bloques_van_tambien_en_el_fragmento_y_no_en_el_historial(cliente):
    fragmento = cliente.get("/oportunidades", params={"al": AL_TEXTO}, headers=HTMX).text
    assert "<html" not in fragmento
    assert 'data-bloque="en-espera"' in fragmento
    assert 'data-bloque="aviso-no-entregado"' in fragmento
    historial = cliente.get("/oportunidades", params={"al": AL_TEXTO, "vista": "historial"}).text
    assert "data-bloque=" not in historial


def test_sin_esperas_ni_avisos_no_entregados_no_hay_bloques(cliente):
    texto = cliente.get("/oportunidades", params={"al": "2026-11-18T14:00:00Z"}).text
    assert "data-bloque=" not in texto


def test_las_filas_muestran_su_viaje_y_su_aviso(cliente):
    texto = cliente.get("/oportunidades", params={"al": AL_TEXTO}).text
    tabla = re.search(r'<table id="tabla-evaluaciones">.*?</table>', texto, re.S).group(0)
    # Los dos datos comparten columna (DEC-360); en el CSV siguen por separado.
    assert re.findall(r'data-clave="(viaje|aviso)"[^>]*>([^<]+)<', tabla) == [
        ("viaje", "Viaje y aviso")
    ]
    b1 = _fila_de(tabla, f"/evaluaciones/{B1}")
    assert '<span class="ins ins-exito">Ir</span>' in b1
    assert '<span class="ins ins-peligro">Aviso no entregado</span>' in b1
    b2 = _fila_de(tabla, f"/evaluaciones/{B2}")
    assert '<span class="ins ins-aviso">En espera</span>' in b2
    assert b2.count("En espera") == 1  # el aviso no repite lo que ya dice el viaje
    assert "hasta 20 nov 2026, 07:00" in b2


@pytest.mark.scenario("C14 (b)")
def test_c14b_la_fila_dice_no_ir_sin_distancia(hacer, lectura):
    # B2 en una tienda sin distancia: el servicio la deja en "no ir" (C14 b).
    lectura.avisos.guardar_estado_de_viaje(
        EstadoDeViajeGuardado(
            B2,
            datos.TIENDA_SIN_DISTANCIA,
            Recomendacion.NO_IR,
            AL - 10 * datos.MIN,
            motivo=MotivoNoIr.SIN_DISTANCIA,
            confianza=Confianza.ALTA,
        )
    )
    texto = hacer(lectura.consultas).get("/oportunidades", params={"al": AL_TEXTO}).text
    tabla = re.search(r'<table id="tabla-evaluaciones">.*?</table>', texto, re.S).group(0)
    b2 = _fila_de(tabla, f"/evaluaciones/{B2}")
    assert "No ir" in b2 and "Sin distancia" in b2
    assert 'data-bloque="en-espera"' not in texto  # ya no está en espera


def test_el_csv_de_oportunidades_agrega_viaje_y_aviso(cliente):
    r = cliente.get("/api/v1/evaluaciones", params={"formato": "csv", "al": AL_TEXTO})
    assert r.status_code == 200
    lector = csv.reader(io.StringIO(r.text.lstrip("﻿")))
    encabezados = next(lector)
    nuevas = [
        "Viaje recomendación",
        "Viaje motivo",
        "Viaje espera hasta",
        "Aviso decisión",
        "Aviso estado",
    ]
    assert encabezados[-5:] == nuevas
    filas = {f[0]: f[-5:] for f in lector}
    assert filas[B1_NOMBRE] == ["Ir", "", "", "Inmediato", "Aviso no entregado"]
    assert filas[B2_NOMBRE] == ["En espera", "", "2026-11-20T15:00:00Z", "En espera", ""]


# --- Viajes -------------------------------------------------------------------------------------


def test_la_pantalla_viajes_muestra_el_desglose_y_la_espera(cliente):
    r = cliente.get("/viajes", params={"al": AL_TEXTO})
    assert r.status_code == 200 and activa(r.text) == "Viajes"
    tarjeta = re.search(r"<article class=\"tarjeta\" data-viaje=.*?</article>", r.text, re.S)
    tarjeta = tarjeta.group(0)
    assert "Zona 1" in tarjeta and "No se pudo confirmar" in tarjeta
    assert "Llamar antes de ir" not in tarjeta
    assert '<p class="cifra-valor cifra-principal positivo">$79.19</p>' in tarjeta
    cuentas, medidas = re.findall(r'<dl class="(?:barras|datos)".*?</dl>', tarjeta, re.S)
    assert re.findall(r"<dt>([^<]+)</dt><dd[^>]*>([^<]+)</dd>", cuentas) == [
        ("Dejan las ofertas", "$134.19"),
        ("− Costo del viaje", "$55.00"),
        ("= Te queda", "$79.19"),
    ]
    assert re.findall(r"<dt>([^<]+)</dt><dd[^>]*>([^<]+)</dd>", medidas) == [
        ("Km (ida y vuelta)", "50"),
        ("Tiempo (con garita y tiendas)", "3 h"),
    ]
    assert f'href="/evaluaciones/{B1}"' in tarjeta and B1_NOMBRE in tarjeta
    espera = re.search(r'<table id="tabla-en-espera">.*?</table>', r.text, re.S).group(0)
    assert B2_NOMBRE in espera and "20 nov 2026, 07:00" in espera


def test_inicio_resume_el_viaje_en_un_renglon(cliente):
    texto = cliente.get("/", params={"al": AL_TEXTO}).text
    renglon = re.search(r'<a class="renglon" href="/viajes">.*?</a>', texto, re.S).group(0)
    assert "50 km · 3 h · 1 oferta<" in renglon and "$79.19" in renglon


def test_la_pantalla_viajes_despues_de_al(cliente):
    texto = cliente.get("/viajes", params={"al": DESPUES_TEXTO}).text
    assert f'href="/evaluaciones/{POSTERIOR}"' in texto
    assert f'href="/evaluaciones/{B1}"' not in texto
    assert "Llamar antes de ir" in texto


def test_la_pantalla_viajes_vacia(cliente):
    texto = cliente.get("/viajes", params={"al": "2026-11-18T14:00:00Z"}).text
    assert "Sin viajes por hacer" in texto and "Nada en espera" in texto


# --- Tiendas ------------------------------------------------------------------------------------


@pytest.mark.scenario("C14 (b)")
def test_la_pantalla_tiendas_pide_registrar_la_distancia(hacer, lectura):
    texto = hacer(_con_v2(lectura)).get("/tiendas", params={"al": AL_TEXTO}).text
    assert activa(texto) == "Tiendas"
    avisos = re.search(r'<ul class="renglones" id="lista-avisos-de-tienda">.*?</ul>', texto, re.S)
    distintos, sin_distancia = re.findall(r"<li data-tienda=.*?</li>", avisos.group(0), re.S)
    assert "Precios distintos" in distintos and "<a " not in distintos
    # Lo que falta se registra ahí mismo: el aviso lleva a las tiendas de Configuración.
    assert "Registra la distancia de tp-nueva" in sin_distancia
    assert 'href="/configuracion/tiendas"' in sin_distancia
    tabla = re.search(r'<table id="tabla-tiendas".*?</table>', texto, re.S).group(0)
    fila_c9 = _fila_de(tabla, f">{datos.TIENDA_C9}<")
    assert "Zona 1" in fila_c9 and "Media" in fila_c9
    fila_c14 = _fila_de(tabla, f">{datos.TIENDA_C14}<")
    assert '<span class="ins ins-aviso">Precios distintos</span>' in fila_c14


def test_con_el_esquema_1_la_pantalla_tiendas_no_falla(cliente):
    texto = cliente.get("/tiendas", params={"al": AL_TEXTO}).text
    assert "Sin tiendas registradas" in texto
    assert "Registra la distancia de tp-nueva" in texto


def test_un_codigo_de_tienda_raro_se_escapa(hacer, lectura):
    lectura.avisos.guardar_aviso_de_tienda(
        AvisoDeTienda(MALO, TipoAvisoDeTienda.SIN_DISTANCIA, AL - datos.HORA)
    )
    cliente = hacer(lectura.consultas)
    texto = cliente.get("/tiendas", params={"al": AL_TEXTO}).text
    assert MALO not in texto and ESCAPADO in texto
    assert texto.count("<script") == 1  # solo htmx.min.js


# --- Navegación ---------------------------------------------------------------------------------


def test_la_navegacion_lleva_viajes_y_tiendas(cliente):
    enlaces = dict(menu(cliente.get("/viajes").text))
    assert enlaces["/viajes"] == "Viajes" and enlaces["/tiendas"] == "Tiendas"


def test_las_etiquetas_nuevas_estan_en_textos():
    from oip.avisos.decision import TipoDecision
    from oip.lectura import textos
    from oip.persistencia.avisos import ClaseAviso

    for enum in (Recomendacion, MotivoNoIr, TipoDecision, ClaseAviso, TipoAvisoDeTienda):
        for miembro in enum:
            assert textos.etiqueta(miembro.value) != miembro.value, miembro


def test_dataclass_de_fila_sigue_aceptando_filas_sin_viaje_ni_aviso():
    from test_t43_vistas import _fila

    fila = _fila()
    assert fila.viaje is None and fila.aviso is None
    assert dataclasses.replace(fila, viaje=None).viaje is None
