"""T79: del formulario a una configuración nueva (CMP-89; DEC-361).

Lo que Jesús escribe se lee como lo escribiría cualquiera (``70 %``, ``$1,250.50``), cada error
queda en el campo que cambió, ninguno repite lo escrito, y dos valores que van en orden no se pueden
cruzar. Todo sobre la configuración "4" de pruebas; sin base y sin red.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from config_v4 import configuracion_v4
from configurable_datos import formulario_de
from oip.configurable import edicion as modulo
from oip.configurable.cambios import comparar
from oip.configurable.catalogo import Campo, Tipo, secciones, valor_en
from oip.configurable.edicion import (
    con_los_valores_de,
    editar,
    escrito_en,
    leido,
    solo_lo_cambiado,
)
from oip.configuracion import Configuracion, datos_de_configuracion

D = Decimal
BASE = configuracion_v4().contenido
COMPRAR_YA = "levels.thresholds.COMPRAR_YA.min_real_discount_pct"
GANANCIA_YA = "levels.thresholds.COMPRAR_YA.min_adjusted_margin_pct"
MUY = "levels.thresholds.MUY_RECOMENDABLE.min_real_discount_pct"
MINIMO = "levels.min_per_unit.amount"
SERPAPI = "acquisition.tracking.sources.homedepot"


def _seccion(slug: str, base: Configuracion = BASE):
    return next(s for s in secciones(base) if s.slug == slug)


def _editar(slug: str, base: Configuracion = BASE, **valores):
    """``valores`` con ``__`` en lugar de punto; un texto o una lista de textos."""
    escrito = {
        k.replace("__", "."): list(v) if isinstance(v, list | tuple) else [v]
        for k, v in valores.items()
    }
    return editar(_seccion(slug, base), base, escrito, "2026-12-18.T2", "tablero")


def _poner(slug: str, clave: str, *textos: str, base: Configuracion = BASE):
    return editar(_seccion(slug, base), base, {clave: list(textos)}, "2026-12-18.T2", "tablero")


def _valor(edicion, clave: str):
    assert edicion.valida, edicion.errores
    ruta = tuple(int(p) if p.isdigit() else p for p in clave.split("."))
    return valor_en(datos_de_configuracion(edicion.configuracion.contenido), ruta)


# --- Números ---------------------------------------------------------------------------------


@pytest.mark.scenario("C12")
@pytest.mark.parametrize(
    ("escrito", "valor"),
    [
        ("85", "85"),
        ("85 %", "85"),
        (" 85.5% ", "85.5"),
        ("85.50", "85.5"),
        ("85\u00a0%", "85"),
        ("100", "100"),
    ],
)
def test_un_porcentaje_se_escribe_como_sea_y_se_guarda_exacto(escrito, valor):
    edicion = _poner("compra", COMPRAR_YA, escrito)
    guardado = _valor(edicion, COMPRAR_YA)
    assert guardado == D(valor) and type(guardado) is Decimal
    assert edicion.configuracion.origen == "tablero"
    assert edicion.configuracion.version == "2026-12-18.T2"
    (cambio,) = comparar(BASE, edicion.configuracion.contenido)
    assert cambio.nombre == "Comprar ya: descuento real mínimo"


@pytest.mark.parametrize(
    ("escrito", "valor"),
    [("12", "12"), ("$12.50", "12.5"), ("$ 1,000", "1000"), ("0.5", "0.5"), (".5", "0.5")],
)
def test_un_monto_acepta_el_signo_y_las_comas_de_miles(escrito, valor):
    assert _valor(_poner("compra", MINIMO, escrito), MINIMO) == D(valor)


@pytest.mark.parametrize(
    ("escrito", "mensaje"),
    [
        ("", "Falta este valor."),
        ("   ", "Falta este valor."),
        ("diez", "Escribe un número."),
        ("1e3", "Escribe un número."),
        ("1.2.3", "Escribe un número."),
        ("12,5", "Usa punto para los decimales, por ejemplo 12.5."),
        ("-5", "No puede ser negativo."),
        ("12.555", "Usa como máximo dos decimales."),
        ("9999999999999999", "Escribe un número."),
        ("1,001", "Debe estar entre $0.00 y $1,000.00."),
        ("NaN", "Escribe un número."),
        ("Infinity", "Escribe un número."),
        ("٣", "Escribe un número."),
    ],
)
def test_un_monto_que_no_se_entiende_dice_como_arreglarlo(escrito, mensaje):
    edicion = _poner("compra", MINIMO, escrito)
    assert not edicion.valida and edicion.errores == {MINIMO: mensaje}


def test_un_entero_no_admite_decimales_y_si_miles():
    clave = "price_reference.usual_window_days"
    assert _valor(_poner("descuentos", clave, "45"), clave) == 45
    assert _poner("descuentos", clave, "45.5").errores[clave] == (
        "Escribe un número entero, sin decimales."
    )
    tamano = "categories.tools.main_category_size"
    guardado = _valor(_poner("categorias", tamano, "12,500,000"), tamano)
    assert guardado == 12_500_000 and type(guardado) is int


def test_ningun_error_repite_lo_que_se_escribio():
    malo = "<script>alert(1)</script>"
    for seccion in secciones(BASE):
        for campo in seccion.campos():
            claves = (
                (f"{campo.clave}.mes", f"{campo.clave}.dia")
                if campo.tipo is Tipo.DIA
                else (campo.clave,)
            )
            edicion = editar(seccion, BASE, {c: [malo] for c in claves}, "v", "tablero")
            for mensaje in (*edicion.errores.values(), *edicion.generales):
                assert "script" not in mensaje, campo.clave


# --- Los demás tipos -------------------------------------------------------------------------


def test_un_interruptor_se_apaga_con_su_campo_oculto_y_si_no_vino_no_cambia():
    clave = "taxes.private_sellers_exempt"
    antes = valor_en(datos_de_configuracion(BASE), tuple(clave.split(".")))
    assert antes is True
    assert _valor(_poner("costos", clave, ""), clave) is False
    assert _valor(_poner("costos", clave, "", "si"), clave) is True
    assert _valor(_editar("costos"), clave) is True


def test_varias_opciones_van_en_el_orden_del_catalogo():
    clave = "client_search.default_conditions"
    campo = next(c for c in _seccion("clientes").campos() if c.clave == clave)
    opciones = [valor for valor, _ in campo.opciones]
    al_reves = list(reversed(opciones))
    assert _valor(_poner("clientes", clave, "", *al_reves), clave) == opciones
    assert _poner("clientes", clave, "").errores[clave] == "Elige al menos una."
    assert _poner("clientes", clave, "", "robado").errores[clave] == "Elige una de las opciones."


def test_una_opcion_de_numero_se_guarda_como_numero():
    clave = "client_search.combine.max_retailers"
    campo = next(c for c in _seccion("clientes").campos() if c.clave == clave)
    otra = next(v for v, _ in campo.opciones if v != "2")
    guardado = _valor(_poner("clientes", clave, otra), clave)
    assert guardado == int(otra) and type(guardado) is int


@pytest.mark.parametrize(
    ("escrito", "resultado"),
    [
        (("18:00", "08:00", "08:00", ""), ["08:00", "18:00"]),
        (("07:30:00",), ["07:30"]),
        (("", ""), "Deja al menos una hora."),
        (("25:00",), "Escribe la hora como 08:00."),
        (("8am",), "Escribe la hora como 08:00."),
        (("01:00", "02:00", "03:00", "04:00", "05:00"), "Caben 4 horas."),
    ],
)
def test_las_horas_del_resumen(escrito, resultado):
    clave = "alerts.digest_times"
    edicion = _poner("avisos", clave, *escrito)
    if isinstance(resultado, list):
        assert _valor(edicion, clave) == resultado
    else:
        assert edicion.errores == {clave: resultado}


def test_un_dia_del_ano_se_revisa_contra_su_mes():
    clave = "lists.toy_season.start"

    def editar_dia(mes, dia):
        escrito = {f"{clave}.mes": [mes], f"{clave}.dia": [dia]}
        return editar(_seccion("listas"), BASE, escrito, "v", "tablero")

    assert _valor(editar_dia("9", "5"), clave) == "09-05"
    assert _valor(editar_dia("2", "29"), clave) == "02-29"
    assert editar_dia("2", "30").errores[clave] == "Ese día no existe en ese mes."
    assert editar_dia("13", "1").errores[clave] == "Ese día no existe en ese mes."
    assert editar_dia("x", "1").errores[clave] == "Elige el mes y el día."
    # Si solo vino una parte, el campo se queda como está.
    assert editar(_seccion("listas"), BASE, {f"{clave}.mes": ["9"]}, "v", "tablero").valida


def test_una_lista_quita_vacios_y_avisa_de_los_repetidos():
    clave = "lists.luxury_brands"
    assert _valor(_poner("listas", clave, "  Gucci \r\n\r\nLouis   Vuitton\n"), clave) == [
        "Gucci",
        "Louis Vuitton",
    ]
    assert _valor(_poner("listas", clave, ""), clave) == []
    assert _poner("listas", clave, "Gucci\nGUCCI").errores[clave] == "Hay un renglón repetido."
    assert _poner("listas", clave, "x" * 121).errores[clave].startswith("Un renglón es muy largo")
    muchos = "\n".join(f"Marca {n}" for n in range(501))
    assert _poner("listas", clave, muchos).errores[clave] == "Son demasiados: caben 500."


def test_un_producto_va_por_codigo_de_barras_o_por_marca_y_modelo():
    clave = "lists.avoid_always"
    texto = "012345678905\nMarcaX | Modelo 1\n0 12345 67890 5 | MarcaY | M-2"
    assert _valor(_poner("listas", clave, texto), clave) == [
        {"gtin": "012345678905"},
        {"brand": "MarcaX", "model": "Modelo 1"},
        {"gtin": "012345678905", "brand": "MarcaY", "model": "M-2"},
    ]
    for malo in ("MarcaX", "MarcaX |", "| Modelo", "a | b | c"):
        assert _poner("listas", clave, f"012345678905\n{malo}").errores[clave] == (
            "Renglón 2: escribe el código de barras, o la marca y el modelo separados por |."
        )


def test_un_opcional_vacio_quita_el_valor():
    con = _poner("categorias", "categories.toys.main_category_size", "1000")
    assert _valor(con, "categories.toys.main_category_size") == 1000
    sin = _poner(
        "categorias",
        "categories.toys.main_category_size",
        "",
        base=con.configuracion.contenido,
    )
    datos = datos_de_configuracion(sin.configuracion.contenido)
    assert "main_category_size" not in datos["categories"]["toys"]  # omitido, no nulo


# --- Valores que van en orden ----------------------------------------------------------------


def test_un_nivel_no_puede_pedir_menos_que_el_de_abajo():
    # En la base, Comprar ya pide 80 % y Muy recomendable 70 %.
    edicion = _poner("compra", COMPRAR_YA, "60")
    assert edicion.errores == {COMPRAR_YA: "No puede pedir menos que Muy recomendable (70\u00a0%)."}
    edicion = _poner("compra", MUY, "85")
    assert edicion.errores == {MUY: "No puede pedir más que Comprar ya (80\u00a0%)."}
    # Con los dos en orden, se guarda.
    juntos = editar(_seccion("compra"), BASE, {COMPRAR_YA: ["60"], MUY: ["55"]}, "v", "tablero")
    assert juntos.valida
    # Si los dos cambian y quedan cruzados, el mensaje va en el mayor.
    cruzados = editar(_seccion("compra"), BASE, {COMPRAR_YA: ["55"], MUY: ["60"]}, "v", "tablero")
    assert cruzados.errores == {
        COMPRAR_YA: "No puede pedir menos que Muy recomendable (60\u00a0%)."
    }


def _ordenes():
    for orden in modulo._ORDENES:
        for slug, campos in ((s.slug, {c.clave for c in s.campos()}) for s in secciones(BASE)):
            if {orden.menor, orden.mayor} <= campos:
                yield pytest.param(slug, orden, id=orden.menor)


def test_cada_orden_es_de_dos_campos_de_la_misma_seccion():
    # Las de SerpApi salen de la configuración (``_ordenes_de_consultas``); las demás, aquí.
    con_seccion = {p.values[1].menor for p in _ordenes()}
    assert {o.menor for o in modulo._ORDENES} == con_seccion


@pytest.mark.parametrize(("slug", "orden"), _ordenes())
def test_dos_valores_que_van_en_orden_no_se_cruzan(slug, orden):
    """Al cambiar uno, el mensaje queda en ese y nombra al otro con su valor."""
    base = BASE
    if orden.menor == "acquisition.worker.start_hour":  # opcionales: hay que ponerlas antes
        horas = _editar(
            slug, acquisition__worker__start_hour="8", acquisition__worker__end_hour="20"
        )
        base = horas.configuracion.contenido
    seccion = _seccion(slug, base)
    campos = {c.clave: c for c in seccion.campos()}
    datos = datos_de_configuracion(base)
    menor, mayor = campos[orden.menor], campos[orden.mayor]
    valor_menor, valor_mayor = (valor_en(datos, c.ruta) for c in (menor, mayor))

    def escrito(campo: Campo, valor) -> str:
        return format(D(valor), "f")

    pasado = editar(seccion, base, {menor.clave: [escrito(menor, valor_mayor + 1)]}, "v", "tablero")
    mensaje = pasado.errores[menor.clave]
    assert mensaje.startswith("Debe ser ") and orden.de_mayor in mensaje
    assert leido(mayor, valor_mayor) in mensaje and mayor.clave not in pasado.errores
    if valor_menor - 1 >= mayor.minimo:
        corto = editar(
            seccion, base, {mayor.clave: [escrito(mayor, valor_menor - 1)]}, "v", "tablero"
        )
        assert orden.de_menor in corto.errores[mayor.clave]
    # Iguales: solo si no es estricto.
    iguales = editar(seccion, base, {menor.clave: [escrito(menor, valor_mayor)]}, "v", "tablero")
    assert (menor.clave in iguales.errores) == orden.estricto


def test_la_reserva_de_clientes_no_puede_llevarse_todas_las_consultas():
    base = configuracion_v4(
        acquisition__tracking__sources={
            "homedepot": {
                "via": "serpapi",
                "daily_cap": 12,
                "client_reserve": 4,
                "store_codes": ["1034"],
            }
        }
    ).contenido
    clave = f"{SERPAPI}.client_reserve"
    assert _valor(_poner("busqueda", clave, "11", base=base), clave) == 11
    assert _poner("busqueda", clave, "12", base=base).errores == {
        clave: "Debe ser menor que las consultas del día (12\u00a0consultas)."
    }


def test_los_pesos_van_de_menor_a_mayor_y_arriba_del_ultimo_se_cotiza():
    pesos = datos_de_configuracion(BASE)["shipping"]["weight_bands"]
    ultimo = len(pesos) - 1
    clave = f"shipping.weight_bands.{ultimo}.max_kg"
    edicion = _poner("costos", clave, "33.5")
    datos = datos_de_configuracion(edicion.configuracion.contenido)
    assert datos["shipping"]["weight_bands"][ultimo]["max_kg"] == D("33.5")
    assert datos["shipping"]["quote_above_kg"] == D("33.5")
    mal = _poner("costos", clave, format(pesos[0]["max_kg"], "f"))
    assert mal.errores[clave].startswith("Debe ser mayor que el del rango anterior (")
    primero = "shipping.weight_bands.0.max_kg"
    mal = _poner("costos", primero, format(pesos[1]["max_kg"], "f"))
    assert mal.errores[primero].startswith("Debe ser menor que el del rango siguiente (")


# --- Renglones que se agregan y se quitan ----------------------------------------------------


def test_se_agrega_una_tienda_con_su_distancia():
    edicion = _editar(
        "tiendas",
        **{
            "stores__+1__clave": "HD-1034",
            "stores__+1__retailer": "homedepot",
            "stores__+1__garita_km": "8",
            "stores__+1__trip_km": "50",
            "stores__+1__trip_drive_hours": "1.5",
        },
    )
    assert edicion.valida, edicion.errores
    nueva = datos_de_configuracion(edicion.configuracion.contenido)["stores"]["hd-1034"]
    assert nueva["retailer"] == "homedepot" and nueva["garita_km"] == 8
    assert "max_units_per_customer" not in nueva
    (cambio,) = comparar(BASE, edicion.configuracion.contenido)
    assert (cambio.seccion, cambio.antes, cambio.despues) == ("tiendas", "No estaba", "Se agregó")
    assert "hd-1034" in cambio.nombre


@pytest.mark.parametrize(
    ("escrito", "clave", "mensaje"),
    [
        ({"clave": "tienda uno"}, "stores.+1.clave", "Escríbelo como 1034."),
        ({"clave": "", "garita_km": "8"}, "stores.+1.clave", "Falta: "),
        ({"clave": "tp-cv"}, "stores.+1.clave", "Ya está en la lista."),
        ({"clave": "nueva", "garita_km": "x"}, "stores.+1.garita_km", "Escribe un número."),
    ],
)
def test_una_tienda_nueva_mal_escrita_lo_dice_en_su_campo(escrito, clave, mensaje):
    formulario = {f"stores.+1.{k}": [v] for k, v in {"retailer": "homedepot", **escrito}.items()}
    edicion = editar(_seccion("tiendas"), BASE, formulario, "v", "tablero")
    assert not edicion.valida and edicion.errores[clave].startswith(mensaje)


def test_el_renglon_vacio_para_agregar_no_estorba():
    vacio = {"stores.+1.clave": [""], "stores.+1.retailer": ["homedepot"]}
    edicion = editar(_seccion("tiendas"), BASE, vacio, "v", "tablero")
    assert edicion.valida and comparar(BASE, edicion.configuracion.contenido) == ()


def test_se_quita_una_tienda_y_lo_que_decia_ya_no_se_revisa():
    escrito = {"stores.tp-cv.quitar": ["si"], "stores.tp-cv.garita_km": ["no es un número"]}
    edicion = editar(_seccion("tiendas"), BASE, escrito, "v", "tablero")
    assert edicion.valida, edicion.errores
    assert "tp-cv" not in datos_de_configuracion(edicion.configuracion.contenido)["stores"]
    (cambio,) = comparar(BASE, edicion.configuracion.contenido)
    assert (cambio.antes, cambio.despues) == ("En la lista", "Se quitó")


def test_los_impuestos_por_codigo_postal_son_renglones_de_un_solo_valor():
    base = "client_search.tax_by_postal_code"
    escrito = {f"{base}.+1.clave": ["92173"], f"{base}.+1": ["8.75"]}
    edicion = editar(_seccion("clientes"), BASE, escrito, "v", "tablero")
    contenido = edicion.configuracion.contenido
    datos = datos_de_configuracion(contenido)
    assert datos["client_search"]["tax_by_postal_code"] == {"92173": D("8.75")}
    # Ya guardado, se cambia por su propio campo.
    otra = _poner("clientes", f"{base}.92173", "9", base=contenido)
    datos = datos_de_configuracion(otra.configuracion.contenido)
    assert datos["client_search"]["tax_by_postal_code"] == {"92173": D(9)}
    mal = {f"{base}.+1.clave": ["9217"], f"{base}.+1": ["8.75"]}
    assert editar(_seccion("clientes"), BASE, mal, "v", "tablero").errores == {
        f"{base}.+1.clave": "Escríbelo como 92154."
    }


# --- Si alguien guardó mientras se editaba ---------------------------------------------------


def test_solo_lo_cambiado_deja_lo_que_se_toco_y_los_renglones_nuevos():
    seccion = _seccion("compra")
    pagina = formulario_de(seccion, BASE)
    pagina[COMPRAR_YA] = ["90"]
    pagina[GANANCIA_YA] = [f"{pagina[GANANCIA_YA][0]}.0"]  # el mismo valor, escrito de otra forma
    assert solo_lo_cambiado(seccion, BASE, pagina) == {COMPRAR_YA: ["90"]}
    # Los dos campos de un día viajan juntos y lo que se agrega siempre es de quien edita.
    listas = _seccion("listas")
    pagina = formulario_de(listas, BASE)
    dia = "lists.toy_season.start"
    pagina[f"{dia}.mes"] = ["9"]
    assert set(solo_lo_cambiado(listas, BASE, pagina)) == {f"{dia}.mes", f"{dia}.dia"}
    tiendas = {"stores.+1.clave": ["nueva"], "stores.tp-cv.quitar": ["si"]}
    assert solo_lo_cambiado(_seccion("tiendas"), BASE, tiendas) == tiendas


# --- Volver a otra versión -------------------------------------------------------------------


def test_volver_regresa_los_valores_del_catalogo_y_nada_mas():
    edicion = editar(
        _seccion("compra"), BASE, {COMPRAR_YA: ["90"], MINIMO: ["25"]}, "v2", "tablero"
    )
    cambiada = edicion.configuracion.contenido
    # Después se encendió un comercio y cambió el ritmo, por archivo.
    actual = configuracion_v4(
        retailers__homedepot__active=True,
        retailers__homedepot__access_mode="browser",
        retailers__homedepot__terms_reviewed_on=date(2026, 12, 1),
        acquisition__rate__per_minute=4,
        levels__min_per_unit__amount=25,
        levels__thresholds__COMPRAR_YA__min_real_discount_pct=90,
    ).contenido
    vuelta = con_los_valores_de(BASE, actual, "v3", "tablero").contenido
    datos = datos_de_configuracion(vuelta)
    assert datos["levels"] == datos_de_configuracion(BASE)["levels"]
    assert datos["retailers"]["homedepot"]["active"] is True  # volver no apaga un comercio
    assert datos["acquisition"]["rate"]["per_minute"] == 4  # ni cambia el ritmo
    assert vuelta.version == "v3"
    assert comparar(cambiada, vuelta) != ()


def test_volver_quita_las_tiendas_que_no_estaban_y_regresa_las_que_se_quitaron():
    con_tienda = _editar(
        "tiendas",
        **{"stores__+1__clave": "nueva", "stores__+1__retailer": "homedepot"},
        **{"stores__tp-cv__quitar": "si"},
    ).configuracion.contenido
    assert "nueva" in con_tienda.stores and "tp-cv" not in con_tienda.stores
    vuelta = con_los_valores_de(BASE, con_tienda, "v3", "tablero").contenido
    assert set(vuelta.stores) == set(BASE.stores)


def test_volver_a_una_version_sin_un_parametro_lo_deja_como_esta():
    """Una versión del esquema "1" no tiene viajes ni avisos: esos valores se quedan."""
    from config_tienda_prueba import configuracion_con_sucursales_prueba

    vieja = configuracion_con_sucursales_prueba().contenido
    actual = _poner("avisos", "alerts.no_repeat_hours", "48").configuracion.contenido
    vuelta = con_los_valores_de(vieja, actual, "v3", "tablero").contenido
    assert vuelta.alerts.no_repeat_hours == 48 and vuelta.trips == actual.trips


def test_volver_tambien_borra_un_opcional_que_no_estaba():
    clave = "categories.toys.main_category_size"
    con = _poner("categorias", clave, "1000").configuracion.contenido
    vuelta = con_los_valores_de(BASE, con, "v3", "tablero").contenido
    assert comparar(BASE, vuelta) == ()


# --- Cómo se lee un valor --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tipo", "valor", "unidad", "texto"),
    [
        (Tipo.PORCENTAJE, D("70.0"), "%", "70\u00a0%"),
        (Tipo.PORCENTAJE, D("7.75"), "%", "7.75\u00a0%"),
        (Tipo.MONTO, D(10), "", "$10.00"),
        (Tipo.MONTO, D("1250.5"), "", "$1,250.50"),
        (Tipo.MONTO, D("0.725"), "", "$0.725"),
        (Tipo.ENTERO, 12_500_000, "", "12,500,000"),
        (Tipo.ENTERO, 1, "días", "1\u00a0días"),
        (Tipo.DECIMAL, D("1.50"), "h", "1.5\u00a0h"),
        (Tipo.SI_NO, True, "", "Sí"),
        (Tipo.SI_NO, False, "", "No"),
        (Tipo.HORAS, ["08:00", "18:00"], "", "08:00 y 18:00"),
        (Tipo.LISTA, [], "", "Ninguno"),
        (Tipo.LISTA, ["A", "B", "C", "D", "E"], "", "A, B, C y 2 más"),
        (Tipo.DIA, "02-09", "", "9 de febrero"),
        (Tipo.FECHA, date(2026, 12, 1), "", "1 de diciembre de 2026"),
        (Tipo.TEXTO, None, "", "Sin dato"),
    ],
)
def test_un_valor_se_lee_en_una_frase(tipo, valor, unidad, texto):
    assert leido(Campo(("x",), "X", tipo, unidad=unidad), valor) == texto


def test_un_dia_escrito_a_medias_no_cuenta_como_escrito():
    campo = next(c for c in _seccion("listas").campos() if c.tipo is Tipo.DIA)
    assert escrito_en({f"{campo.clave}.mes": ["9"]}, campo) is None
    assert escrito_en({f"{campo.clave}.mes": ["9"], f"{campo.clave}.dia": ["5"]}, campo) == [
        "9",
        "5",
    ]
