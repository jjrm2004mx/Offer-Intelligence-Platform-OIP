"""Batería de contrato del puerto de lectura (T38; CMP-28, CMP-33; design.md CTR-09 y CTR-11).

La corren los adaptadores de ``ConsultasLectura`` con los mismos datos de ``lectura_datos``
(B1, B2, B5 y B7 más lo posterior a ``AL``). Hoy solo ``memoria``; T39 agrega ``postgres``
(``pytest.param("postgres", marks=pytest.mark.integracion)``) en el fixture ``lectura``, sin
tocar ninguna prueba.

Los datos y las URLs son sintéticos (``example.com``): ninguna prueba consulta un comercio.
"""

import dataclasses
import datetime as dt
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import event

import lectura_datos as datos
import lectura_datos_articulos as datos_articulos
import test_t06_tester as t06
from lectura_datos import (
    AL,
    B1,
    B1_REEVALUADA,
    B2,
    B2_PREVIA,
    B5,
    B7,
    CARGA_1,
    CARGA_2,
    FUTURO,
    POSTERIOR,
    REFERENCIA,
    SIERRA,
    SIN_CODIGO,
    TALADRO,
)
from oip.catalogos import Resultado, TipoRegistro
from oip.lectura.filtros import (
    CLAVES_ARTICULOS,
    CLAVES_REVISION,
    ORDEN_ARTICULOS,
    ORDEN_EVALUACIONES,
    ORDEN_REVISION,
    FiltroArticulos,
    FiltroCargas,
    FiltroEvaluaciones,
    FiltroInvalido,
    FiltroRevision,
    Orden,
    Pagina,
)
from oip.lectura.formato import Momento
from oip.lectura.puerto import DemasiadasFilas
from oip.persistencia import tablas
from oip.persistencia.avisos import RepositorioAvisosMemoria, RepositorioAvisosPostgres
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from oip.persistencia.repositorios import (
    ErrorRepositorio,
    RechazoCarga,
    RegistroRechazo,
    RepositorioPostgres,
    crear_motor,
)

ZONA = "America/Tijuana"
HORA = dt.timedelta(hours=1)
MIN = dt.timedelta(minutes=1)
DESPUES = AL + 4 * HORA  # ya existen la reevaluación de B1 y la oportunidad posterior
SECRETO = "valor-secreto-123"
NIVEL_ASIGNADO = Resultado.NIVEL_ASIGNADO.value


@dataclasses.dataclass
class Lectura:
    consultas: object
    datos: datos.DatosLectura
    motor: object = None  # solo en postgres
    avisos: object = None  # el RepositorioAvisos con los viajes y avisos de T60

    def ids(self, filtro=None, orden=ORDEN_EVALUACIONES, al=AL, limite=50):
        pagina = self.consultas.evaluaciones(
            FiltroEvaluaciones() if filtro is None else filtro, orden, Pagina(limite), al
        )
        return [f.id for f in pagina.filas]

    def nivel_asignado(self, al=AL, **filtros):
        return self.ids(FiltroEvaluaciones(resultados={NIVEL_ASIGNADO}, **filtros), al=al)


def _lectura_de(param):
    """Base propia por suite en postgres (limpia y migrada a head, como ``test_t06_tester``)."""
    if param == "memoria":
        sembrados = datos.sembrar()
        avisos = RepositorioAvisosMemoria(sembrados.repo)
        datos.sembrar_avisos(avisos, sembrados)
        consultas = ConsultasLecturaMemoria(sembrados.repo, sembrados.config, ZONA, avisos=avisos)
        yield Lectura(consultas, sembrados, avisos=avisos)
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        sembrados = datos.sembrar(RepositorioPostgres(motor))
        avisos = RepositorioAvisosPostgres(motor)
        datos.sembrar_avisos(avisos, sembrados)
        consultas = ConsultasLecturaPostgres(motor, sembrados.config, ZONA)
        yield Lectura(consultas, sembrados, motor, avisos)
    finally:
        t06._limpiar(motor)
        motor.dispose()


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def lectura(request):
    yield from _lectura_de(request.param)


@pytest.fixture(params=["memoria"])
def lectura_memoria(request):
    yield from _lectura_de(request.param)


@pytest.fixture(params=[pytest.param("postgres", marks=pytest.mark.integracion)])
def lectura_postgres(request):
    yield from _lectura_de(request.param)


def fila(lectura, id_, filtro=None, al=AL):
    filtro = FiltroEvaluaciones(vista="historial") if filtro is None else filtro
    pagina = lectura.consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(50), al)
    return next(f for f in pagina.filas if f.id == id_)


# --- Los escenarios --------------------------------------------------------------------------


def test_el_filtro_nivel_asignado_da_b1_y_b2_en_ese_orden(lectura):
    filtro = FiltroEvaluaciones.oportunidades()
    assert lectura.ids(filtro) == [B1, B2]
    # El orden no es el de los ids: B2 se guardó antes y B1 va primero por su nivel.
    assert B2 < B1


def test_b1_trae_los_numeros_del_req(lectura):
    f = fila(lectura, B1)
    assert (f.nivel.codigo, f.nivel.texto) == ("MUY_RECOMENDABLE", "Muy recomendable")
    assert (f.canal_del_nivel.codigo, f.canal_elegido.codigo) == ("amazon", "amazon")
    assert f.producto == "MarcaT T-38A"
    assert (f.precio.valor, f.precio.texto) == (Decimal("29.00"), "$29.00")
    assert f.descuento_real.texto == "75.6 %"
    assert f.amazon.rendimiento_mensual.texto == "116.1 %"
    assert f.amazon.ganancia_total.texto == "$134.19"
    assert f.amazon.margen_ajustado.texto == "$44.73"
    assert f.amazon.unidades == 3
    assert f.amazon.elegido is True
    assert f.local.rendimiento_mensual.texto == "160.9 %"
    assert f.local.ganancia_total.texto == "$100.58"
    assert f.local.nivel.codigo == "MUY_RECOMENDABLE"
    assert f.local.elegido is False
    assert [m.codigo for m in f.local.marcas] == ["SIN COMPARABLES LOCALES"]
    assert f.enlace_comercio.startswith("https://") and "example.com" in f.enlace_comercio


def test_b2_es_vigilar_en_venta_local_y_amazon_queda_sin_nivel(lectura):
    f = fila(lectura, B2)
    assert (f.nivel.codigo, f.canal_del_nivel.codigo) == ("VIGILAR", "local")
    assert f.local.rendimiento_mensual.texto == "25.2 %"
    assert f.local.ganancia_total.texto == "$42.96"
    assert f.amazon.nivel is None
    assert f.amazon.rendimiento_mensual.texto == "16.5 %"
    assert f.descuento_real.texto == "47.0 %"


def test_la_revision_manual_da_b5_con_su_nivel_calculado(lectura):
    pagina = lectura.consultas.revision_manual(FiltroRevision(), ORDEN_REVISION, Pagina(10), AL)
    assert [f.id for f in pagina.filas] == [B5]
    b5 = pagina.filas[0]
    assert b5.amazon.nivel_calculado.codigo == "MUY_RECOMENDABLE"
    assert b5.nivel_calculado.texto == "Muy recomendable"
    assert b5.amazon.nivel is None  # sin aviso
    assert b5.motivo_principal.codigo == "COINCIDENCIA NO CONFIRMADA"
    assert [m.codigo for m in b5.motivos] == ["COINCIDENCIA NO CONFIRMADA"]
    assert b5.que_la_resolveria == "Confirmar el código de barras o el modelo y la marca"
    assert b5.producto == "Sierra circular sin código"  # sin marca ni modelo: el título
    assert b5.amazon.ganancia_total.texto == "$134.19"  # las métricas de B1
    assert b5.desde == b5.evaluada


def test_solo_referencia_da_b7_sin_nivel(lectura):
    ids = lectura.ids(FiltroEvaluaciones(resultados={Resultado.SOLO_REFERENCIA}))
    assert ids == [B7]
    b7 = fila(lectura, B7)
    assert b7.nivel is None and b7.canal_elegido is None
    assert b7.descuento_real.texto == "20.0 %"
    assert (b7.amazon, b7.local) == (None, None)
    assert b7.resultado.codigo == "SOLO_REFERENCIA"


# --- Cada filtro de CTR-09 -------------------------------------------------------------------


def test_sin_filtros_la_vista_vigentes_trae_la_vigente_de_cada_publicacion(lectura):
    assert set(lectura.ids()) == {B1, B2, B5, B7}


@pytest.mark.parametrize(
    ("filtro", "esperadas"),
    [
        ({"niveles": {"MUY_RECOMENDABLE"}}, {B1}),
        ({"niveles": {"VIGILAR", "COMPRAR_YA"}}, {B2}),
        ({"canales": {"amazon"}}, {B1}),  # el canal elegido
        ({"canales": {"local"}}, {B2}),
        ({"comercios": {"tienda-prueba"}}, {B1, B2, B5, B7}),
        ({"comercios": {"particular"}}, set()),
        ({"categorias": {"tools"}}, {B1, B2, B5}),
        ({"categorias": {"electronics"}}, {B7}),
        ({"calidades": {"BUENA_OFERTA"}}, {B1, B2, B5}),
        ({"confianzas": {"BAJA"}}, set()),
        ({"motivos": {"COINCIDENCIA NO CONFIRMADA"}}, {B5}),
        ({"motivos": {"SOLO REFERENCIA", "COINCIDENCIA NO CONFIRMADA"}}, {B5, B7}),
        ({"ya_no_recomendada": True}, set()),
        ({"ya_no_recomendada": False}, {B1, B2, B5, B7}),
        ({"resultados": {"REVISION_MANUAL", "SOLO_REFERENCIA"}}, {B5, B7}),
        ({"niveles": {"VIGILAR"}, "categorias": {"electronics"}}, set()),
    ],
)
def test_cada_filtro_de_ctr_09(lectura, filtro, esperadas):
    assert set(lectura.ids(FiltroEvaluaciones(**filtro))) == esperadas


def test_el_filtro_de_fechas_es_sobre_evaluated_at(lectura):
    antes = AL - 2 * HORA  # las evaluaciones van de +15 min a +60 min
    assert set(lectura.ids(FiltroEvaluaciones(desde=antes + 50 * MIN))) == {B5, B7}
    assert set(lectura.ids(FiltroEvaluaciones(hasta=antes + 40 * MIN))) == {B2}
    assert lectura.ids(FiltroEvaluaciones(desde=AL, hasta=AL)) == []


def test_el_historial_trae_todas_las_evaluaciones_a_al_incluso_las_reevaluadas(lectura):
    historial = FiltroEvaluaciones(vista="historial")
    assert set(lectura.ids(historial)) == {B2_PREVIA, B2, B1, B5, B7}
    # Con los resultados del filtro: la previa de B2 era SIN_NIVEL.
    sin_nivel = FiltroEvaluaciones(vista="historial", resultados={"SIN_NIVEL"})
    assert lectura.ids(sin_nivel) == [B2_PREVIA]
    assert fila(lectura, B2_PREVIA).nivel is None
    # La vista vigentes no la trae: B2 la reevaluó.
    assert B2_PREVIA not in lectura.ids(FiltroEvaluaciones(resultados={"SIN_NIVEL"}))


def test_el_resultado_filtra_despues_de_elegir_la_vigente(lectura):
    # B2_PREVIA fue SIN_NIVEL, pero la vigente de su publicación es B2 (NIVEL_ASIGNADO).
    assert lectura.ids(FiltroEvaluaciones(resultados={"SIN_NIVEL"})) == []
    assert lectura.nivel_asignado() == [B1, B2]


def test_un_codigo_fuera_de_catalogo_o_un_comercio_desconocido_levanta_sin_eco(lectura):
    for malo in (
        {"niveles": {SECRETO}},
        {"resultados": {"nivel_asignado"}},
        {"comercios": {SECRETO}},
    ):
        with pytest.raises(FiltroInvalido) as error:
            lectura.ids(FiltroEvaluaciones(**malo))
        assert SECRETO not in str(error.value)
    with pytest.raises(FiltroInvalido):
        lectura.consultas.revision_manual(
            FiltroRevision(comercios={SECRETO}), ORDEN_REVISION, Pagina(5), AL
        )


# --- Orden -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("orden", "esperado"),
    [
        ("nivel,-rendimiento", [B1, B2, B5, B7]),
        ("evaluada", [B2, B1, B5, B7]),
        ("-evaluada,nivel", [B5, B7, B1, B2]),
        ("-ganancia", [B1, B2, B5, B7]),  # los de B5 y B7 sin canal del nivel, al final
        ("ganancia", [B2, B1, B5, B7]),
        ("-descuento", [B1, B5, B2, B7]),
        ("observada,-nivel", [B2, B1, B5, B7]),
    ],
)
def test_el_orden_pedido_con_nulos_al_final(lectura, orden, esperado):
    assert lectura.ids(FiltroEvaluaciones(), Orden.desde_texto(orden)) == esperado


def test_el_orden_por_omision_pone_el_nivel_mas_alto_y_luego_el_mayor_rendimiento(lectura):
    despues = lectura.ids(FiltroEvaluaciones.oportunidades(), al=DESPUES)
    assert despues == [POSTERIOR, B2]  # Muy recomendable antes que Vigilar


def test_la_revision_acepta_solo_sus_claves_de_orden(lectura):
    pagina = lectura.consultas.revision_manual(
        FiltroRevision(), Orden.desde_texto("-desde", CLAVES_REVISION), Pagina(10), AL
    )
    assert [f.id for f in pagina.filas] == [B5]
    with pytest.raises(FiltroInvalido):
        lectura.consultas.revision_manual(
            FiltroRevision(), Orden.desde_texto("nivel"), Pagina(10), AL
        )
    with pytest.raises(FiltroInvalido):
        lectura.ids(FiltroEvaluaciones(), ORDEN_REVISION)


# --- A un instante ---------------------------------------------------------------------------


def test_nada_posterior_a_al_aparece(lectura):
    todo = lectura.ids(FiltroEvaluaciones(vista="historial"))
    assert B1_REEVALUADA not in todo and POSTERIOR not in todo
    assert lectura.nivel_asignado() == [B1, B2]
    historial_antes = lectura.ids(FiltroEvaluaciones(vista="historial"), al=AL - 100 * MIN)
    assert historial_antes == [B2_PREVIA]


def test_una_reevaluacion_posterior_no_oculta_la_vigente_de_ese_instante(lectura):
    assert B1 in lectura.nivel_asignado(al=AL)
    despues = lectura.nivel_asignado(al=DESPUES)
    assert B1 not in despues and B1_REEVALUADA not in despues
    assert set(despues) == {POSTERIOR, B2}
    reevaluada = lectura.ids(FiltroEvaluaciones(ya_no_recomendada=True), al=DESPUES)
    assert reevaluada == [B1_REEVALUADA]


def test_el_resumen_a_un_instante(lectura):
    antes = lectura.consultas.resumen(AL)
    assert (antes.cargados, antes.rechazados, antes.evaluadas, antes.abiertas) == (5, 2, 4, 2)
    assert antes.ultimo_dato.utc == AL - 2 * HORA
    assert antes.ultimo_dato.relativo == "hace 2 h"
    despues = lectura.consultas.resumen(DESPUES)
    assert (despues.evaluadas, despues.abiertas) == (5, 2)  # una reevaluación no cuenta
    assert despues.ultimo_dato.utc == AL + HORA
    vacio = lectura.consultas.resumen(AL - 10 * HORA)
    assert (vacio.cargados, vacio.evaluadas, vacio.abiertas, vacio.ultimo_dato) == (0, 0, 0, None)


# --- Paginación ------------------------------------------------------------------------------


def test_la_pagina_2_continua_sin_repetir_ni_saltar(lectura):
    filtro = FiltroEvaluaciones()
    todo = lectura.ids(filtro)
    vistos = []
    cursor = None
    paginas = 0
    while True:
        pagina = lectura.consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(3, cursor), AL)
        vistos += [f.id for f in pagina.filas]
        paginas += 1
        assert pagina.al.utc == AL
        if pagina.siguiente is None:
            break
        assert len(pagina.filas) == 3
        cursor = pagina.siguiente
    assert vistos == todo and len(set(vistos)) == len(vistos)
    assert paginas == 2


def test_oportunidades_en_dos_paginas_de_una_fila(lectura):
    filtro = FiltroEvaluaciones.oportunidades()
    uno = lectura.consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(1), AL)
    assert [f.id for f in uno.filas] == [B1] and uno.siguiente is not None
    dos = lectura.consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(1, uno.siguiente), AL)
    assert [f.id for f in dos.filas] == [B2] and dos.siguiente is None
    tres = lectura.consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(1), AL + HORA)
    assert tres.siguiente is not None
    # El cursor de un instante no sirve para otro.
    with pytest.raises(FiltroInvalido) as error:
        lectura.consultas.evaluaciones(
            filtro, ORDEN_EVALUACIONES, Pagina(1, uno.siguiente), AL + HORA
        )
    assert error.value.parametro == "despues_de"
    with pytest.raises(FiltroInvalido):
        lectura.consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(1, "basura"), AL)


def test_una_pagina_mas_grande_que_lo_que_queda_no_trae_siguiente(lectura):
    filtro = FiltroEvaluaciones.oportunidades()
    primera = lectura.consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(1), AL)
    resto = lectura.consultas.evaluaciones(
        filtro, ORDEN_EVALUACIONES, Pagina(5, primera.siguiente), AL
    )
    assert [f.id for f in resto.filas] == [B2] and resto.siguiente is None


def test_todas_las_filas_para_el_csv_y_su_maximo(lectura):
    filtro = FiltroEvaluaciones.oportunidades()
    todas = lectura.consultas.evaluaciones_todas(filtro, ORDEN_EVALUACIONES, AL, 10)
    assert [f.id for f in todas] == [B1, B2]
    assert lectura.consultas.evaluaciones_todas(filtro, ORDEN_EVALUACIONES, AL, 2) == todas
    with pytest.raises(DemasiadasFilas) as error:
        lectura.consultas.evaluaciones_todas(filtro, ORDEN_EVALUACIONES, AL, 1)
    assert "acota" in str(error.value)


# --- Detalle y entrada -----------------------------------------------------------------------


def test_el_detalle_de_b1(lectura):
    d = lectura.consultas.evaluacion(B1, al=AL)
    assert d.resultado.texto == "Oportunidad"
    assert d.en_una_frase == (
        "Precio habitual $119.00 y hoy $29.00: 75.6 % abajo de verdad. "
        f"En Amazon a $119.00 ganas {d.canales[0].margen_ajustado.texto} por unidad"
    )
    assert d.canales[0].margen_ajustado.texto != d.canales[0].margen_neto.texto
    assert d.referencias.precio_habitual.texto == "$119.00"
    assert d.referencias.minimo_60_dias_amazon.texto == "$109.00"
    assert [c.canal.codigo for c in d.canales] == ["amazon", "local"]
    assert [c.elegido for c in d.canales] == [True, False]
    assert d.costo_compra.texto == "$31.25"
    assert d.descuento_anunciado.texto == "77.5 %"
    assert d.id_anterior is None and d.id_siguiente is None
    assert d.id_carga == CARGA_1
    assert d.configuracion.id == lectura.datos.id_config
    assert dict(d.versiones_rn)["RN-001"] == 2
    assert [m.codigo for m in d.marcas] == ["DESCUENTO ANUNCIADO NO COMPROBADO"]
    assert d.observaciones_usadas[0].fecha.utc == AL - 2 * HORA - 15 * MIN


def test_la_cadena_llega_solo_hasta_al(lectura):
    assert lectura.consultas.evaluacion(B1, al=AL).id_siguiente is None
    assert lectura.consultas.evaluacion(B1, al=DESPUES).id_siguiente == B1_REEVALUADA
    assert lectura.consultas.evaluacion(B1_REEVALUADA, al=DESPUES).id_anterior == B1
    assert lectura.consultas.evaluacion(B1_REEVALUADA).ya_no_recomendada is True
    assert lectura.consultas.evaluacion(B2).id_anterior == B2_PREVIA
    # Una evaluación posterior a ``al`` no existe a ``al``.
    assert lectura.consultas.evaluacion(B1_REEVALUADA, al=AL) is None


def test_un_id_inexistente_da_none_y_uno_del_tipo_equivocado_levanta_sin_eco(lectura):
    c = lectura.consultas
    inexistente = UUID(int=0xDEAD)
    assert c.evaluacion(inexistente) is None
    assert c.entrada(inexistente) is None
    assert c.carga(inexistente) is None
    assert c.configuracion(999) is None
    for metodo in (c.evaluacion, c.entrada, c.carga):
        with pytest.raises(TypeError) as error:
            metodo(SECRETO)
        assert SECRETO not in str(error.value)
    for malo in (SECRETO, "1", 1.0, True):
        with pytest.raises(TypeError) as error:
            c.configuracion(malo)
        assert SECRETO not in str(error.value)
    with pytest.raises(TypeError):
        c.evaluaciones(FiltroEvaluaciones(), ORDEN_EVALUACIONES, Pagina(1), dt.datetime(2026, 1, 1))  # noqa: DTZ001


def test_la_entrada_es_el_input_snapshot_tal_cual(lectura):
    entrada = lectura.consultas.entrada(B1)
    assert {"oferta", "configuracion", "historial"} <= set(entrada)
    assert entrada["oferta"]


# --- Cargas ----------------------------------------------------------------------------------


def test_cargas_lo_mas_reciente_primero_y_sus_filtros(lectura):
    c = lectura.consultas
    todas = c.cargas(FiltroCargas(), Pagina(10), AL)
    assert [f.id for f in todas.filas] == [CARGA_2, CARGA_1]
    dos = todas.filas[0]
    assert (dos.formato.codigo, dos.tipo_registro.codigo) == ("csv", "msrp")
    assert (dos.cargados, dos.rechazados, dos.duplicados) == (4, 0, 1)
    assert dos.duracion_segundos == 3600 and dos.version_configuracion
    assert [f.id for f in c.cargas(FiltroCargas(con_rechazos=True), Pagina(10), AL).filas] == [
        CARGA_1
    ]
    assert [f.id for f in c.cargas(FiltroCargas(con_rechazos=False), Pagina(10), AL).filas] == [
        CARGA_2
    ]
    assert [f.id for f in c.cargas(FiltroCargas(formatos={"jsonl"}), Pagina(10), AL).filas] == [
        CARGA_1
    ]
    desde = AL - 4 * HORA
    assert [f.id for f in c.cargas(FiltroCargas(desde=desde), Pagina(10), AL).filas] == [CARGA_2]
    assert [f.id for f in c.cargas(FiltroCargas(hasta=desde), Pagina(10), AL).filas] == [CARGA_1]
    assert c.cargas(FiltroCargas(), Pagina(10), AL - 6 * HORA).filas == ()
    uno = c.cargas(FiltroCargas(), Pagina(1), AL)
    assert [f.id for f in uno.filas] == [CARGA_2] and uno.siguiente
    siguiente = c.cargas(FiltroCargas(), Pagina(1, uno.siguiente), AL)
    assert [f.id for f in siguiente.filas] == [CARGA_1] and siguiente.siguiente is None


def test_una_carga_sin_terminar_a_al_no_tiene_fin(lectura):
    por_id = {
        f.id: f for f in lectura.consultas.cargas(FiltroCargas(), Pagina(10), AL - 150 * MIN).filas
    }
    assert por_id[CARGA_1].fin is not None
    assert por_id[CARGA_2].fin is None and por_id[CARGA_2].duracion_segundos is None


def test_el_detalle_de_una_carga_con_rechazos_sin_el_contenido_del_renglon(lectura):
    d = lectura.consultas.carga(CARGA_1)
    assert d.carga.archivo == "t38-uno.jsonl" and d.carga.rechazados == 2
    assert [(r.renglon, r.motivo.codigo, r.campo) for r in d.rechazos] == [
        (3, "PRECIO INVÁLIDO", "price"),
        (5, "CAMPO OBLIGATORIO FALTANTE (exchangeRate)", None),
    ]
    assert d.rechazos[0].tipo.texto == "Observación de precio"
    assert d.rechazos[0].que_significa == "El precio es cero, negativo o no es un número"
    assert {m.codigo: n for m, n in d.rechazados_por_motivo} == {
        "PRECIO INVÁLIDO": 1,
        "CAMPO OBLIGATORIO FALTANTE (exchangeRate)": 1,
    }
    assert [(e.id, e.resultado.codigo) for e in d.evaluaciones] == [(B1, "NIVEL_ASIGNADO")]
    assert lectura.consultas.carga(CARGA_2).rechazos == ()
    assert lectura.consultas.carga(CARGA_1, al=AL - 6 * HORA) is None


def test_la_version_de_la_configuracion(lectura):
    c = lectura.consultas
    version = c.configuracion(lectura.datos.id_config)
    assert version.version == lectura.datos.config.version
    assert version.huella == lectura.datos.config.sha256
    assert c.configuracion(lectura.datos.id_config, al=AL).cargada.utc < AL
    assert c.configuracion(lectura.datos.id_config, al=AL - 10 * dt.timedelta(days=1)) is None


# --- Cosas del repositorio y de las reglas del puerto ----------------------------------------


def test_las_filas_del_repositorio_son_de_solo_lectura(lectura_memoria):
    repo = lectura_memoria.datos.repo
    filas = repo.filas(tablas.evaluation)
    assert len(filas) == 7
    with pytest.raises(TypeError):
        filas[0]["result"] = "SIN_NIVEL"
    assert repo.leer_evaluacion(B1).resultado is Resultado.NIVEL_ASIGNADO


def _todas_las_filas(lectura):
    """Cada tabla de OIP, en un orden estable: en memoria con ``repo.filas``; en postgres con
    un SELECT ordenado por la llave."""
    repo = lectura.datos.repo
    if lectura.motor is None:
        return {t.name: [dict(f) for f in repo.filas(t)] for t in tablas.metadata.tables.values()}
    resultado = {}
    with lectura.motor.connect() as conexion:
        for t in tablas.metadata.tables.values():
            llave = list(t.primary_key.columns) or list(t.columns)
            consulta = t.select().order_by(*llave)
            resultado[t.name] = [dict(r._mapping) for r in conexion.execute(consulta)]
    return resultado


def test_leer_no_cambia_nada(lectura):
    antes = _todas_las_filas(lectura)
    lectura.nivel_asignado()
    lectura.consultas.resumen(AL)
    lectura.consultas.evaluacion(B1)
    lectura.consultas.carga(CARGA_1)
    assert antes == _todas_las_filas(lectura)


def test_un_rechazo_de_validacion_solo_muestra_motivo_carga_y_renglon(lectura):
    id_rechazo = UUID(int=0x5900)
    rechazo = RechazoCarga(CARGA_2, 9, "PRECIO INVÁLIDO", TipoRegistro.OBSERVATION, "price")
    lectura.datos.repo.guardar_rechazo_carga(
        rechazo,
        RegistroRechazo(
            id=id_rechazo,
            evaluado_en=AL - 30 * MIN,
            id_version_configuracion=lectura.datos.id_config,
            versiones_rn=dict(lectura.consultas.evaluacion(B1).versiones_rn),
            motivo_rechazo="PRECIO INVÁLIDO",
            id_carga=CARGA_2,
            renglon=9,
        ),
    )
    d = lectura.consultas.evaluacion(id_rechazo)
    assert d.resultado.codigo == "RECHAZADA_VALIDACION"
    assert (d.motivo_rechazo.codigo, d.id_carga, d.renglon) == ("PRECIO INVÁLIDO", CARGA_2, 9)
    assert d.que_significa and d.producto is None and d.canales == () and d.precio is None
    assert lectura.consultas.entrada(id_rechazo) is None
    # Un rechazo no es una fila de las listas de evaluaciones.
    assert id_rechazo not in lectura.ids(FiltroEvaluaciones(vista="historial"))


# --- Artículos (T47) -------------------------------------------------------------------------


def _articulos_de(param):
    """Como ``_lectura_de``, pero con ``sembrar_articulos`` (config con las dos tiendas)."""
    if param == "memoria":
        sembrados = datos_articulos.sembrar_articulos()
        yield Lectura(ConsultasLecturaMemoria(sembrados.repo, sembrados.config, ZONA), sembrados)
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        sembrados = datos_articulos.sembrar_articulos(RepositorioPostgres(motor))
        consultas = ConsultasLecturaPostgres(motor, sembrados.config, ZONA)
        yield Lectura(consultas, sembrados, motor)
    finally:
        t06._limpiar(motor)
        motor.dispose()


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def articulos(request):
    yield from _articulos_de(request.param)


MINUSCULA = datos_articulos.MINUSCULA
P_SIERRA_TP02 = UUID(int=0x3901)
P_FICHA = datos_articulos.P_FICHA
P_SIERRA_TP2 = datos_articulos.P_SIERRA_2
TODOS_A_AL = [SIERRA, TALADRO, SIN_CODIGO, REFERENCIA, MINUSCULA]


def _articulos(art, filtro=None, orden=ORDEN_ARTICULOS, al=AL, limite=50):
    pagina = art.consultas.articulos(
        FiltroArticulos() if filtro is None else filtro, orden, Pagina(limite), al
    )
    return [f.id for f in pagina.filas]


def _fila_articulo(art, id_, al=AL):
    pagina = art.consultas.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(50), al)
    return next(f for f in pagina.filas if f.id == id_)


def test_la_lista_de_articulos_a_al_y_la_fila_de_sierra(articulos):
    assert (
        _articulos(articulos) == TODOS_A_AL
    )  # FUTURO no aparece: su única observación es posterior
    f = _fila_articulo(articulos, SIERRA)
    assert f.nombre == "MarcaT T-38A"
    assert (f.categoria.codigo, f.categoria.texto) == ("tools", "Herramientas")
    (identificador,) = f.identificadores
    assert (identificador.clase.codigo, identificador.clase.texto, identificador.valor) == (
        "brand_model",
        "Marca y modelo",
        "marcat|t-38a",
    )
    assert f.comercios == 2
    assert (f.precio_mas_bajo.valor, f.precio_mas_bajo.texto) == (Decimal("27.00"), "$27.00")
    assert f.comercio_mas_bajo.codigo == "tienda-prueba-2"
    assert f.disponibilidad.codigo == "limited_stock"
    e = f.ultima_evaluacion
    assert (e.id, e.resultado.codigo, e.nivel.texto) == (B1, "NIVEL_ASIGNADO", "Muy recomendable")
    assert (e.canal_del_nivel.codigo, e.canal_del_nivel.texto) == ("amazon", "Amazon")
    assert f.visto.utc == AL - HORA
    assert _fila_articulo(articulos, SIN_CODIGO).nombre == "Sierra circular sin código"
    assert _fila_articulo(articulos, MINUSCULA).ultima_evaluacion is None


def test_la_lista_a_despues_trae_a_futuro_y_la_reevaluacion_de_sierra(articulos):
    assert _articulos(articulos, al=DESPUES) == [
        SIERRA,
        FUTURO,
        TALADRO,
        SIN_CODIGO,
        REFERENCIA,
        MINUSCULA,
    ]
    f = _fila_articulo(articulos, SIERRA, DESPUES)
    assert (f.ultima_evaluacion.id, f.ultima_evaluacion.resultado.texto) == (
        B1_REEVALUADA,
        "Sin nivel",
    )
    assert f.precio_mas_bajo.valor == Decimal("27.00")  # la de tp-02 ahora cuesta 60.00


@pytest.mark.parametrize(
    ("orden", "esperado"),
    [
        ("nombre", [SIERRA, TALADRO, REFERENCIA, SIN_CODIGO, MINUSCULA]),
        ("-nombre", [MINUSCULA, SIN_CODIGO, REFERENCIA, TALADRO, SIERRA]),
        ("-descuento", [SIERRA, SIN_CODIGO, TALADRO, REFERENCIA, MINUSCULA]),
    ],
)
def test_el_orden_de_articulos(articulos, orden, esperado):
    # "lijadora sin marca" va al final por el orden de código (COLLATE "C"); SIERRA y
    # SIN_CODIGO empatan en descuento y gana el id menor; MINUSCULA no tiene evaluación.
    assert _articulos(articulos, orden=Orden.desde_texto(orden, CLAVES_ARTICULOS)) == esperado


@pytest.mark.parametrize(
    ("filtro", "esperado"),
    [
        (FiltroArticulos(texto="t-38a"), [SIERRA]),
        (FiltroArticulos(texto="MARCAT"), [SIERRA, TALADRO, REFERENCIA]),
        (FiltroArticulos(texto="marcat|t-38b"), [TALADRO]),
        (FiltroArticulos(texto="50%"), []),
        (FiltroArticulos(texto="_"), []),
        (FiltroArticulos(categorias={"electronics"}), [REFERENCIA]),
        (FiltroArticulos(comercios={"tienda-prueba-2"}), [SIERRA]),
        (FiltroArticulos(con_oportunidad=True), [SIERRA, TALADRO]),
        (FiltroArticulos(con_oportunidad=False), [SIN_CODIGO, REFERENCIA, MINUSCULA]),
        (FiltroArticulos(en_revision=True), [SIN_CODIGO]),
    ],
)
def test_cada_filtro_de_articulos(articulos, filtro, esperado):
    assert _articulos(articulos, filtro) == esperado


def test_la_oportunidad_es_la_vigente_a_al(articulos):
    filtro = FiltroArticulos(con_oportunidad=True)
    # La reevaluación de B1 le quitó la oportunidad a SIERRA a DESPUES.
    assert _articulos(articulos, filtro, al=DESPUES) == [FUTURO, TALADRO]


def test_los_filtros_invalidos_de_articulos_no_repiten_el_valor(articulos):
    consultas = articulos.consultas
    secreto = "valor-secreto-123"
    casos = [
        lambda: FiltroArticulos(texto="x" * 101),
        lambda: FiltroArticulos(categorias={secreto}),
        lambda: consultas.articulos(
            FiltroArticulos(comercios={secreto}), ORDEN_ARTICULOS, Pagina(5), AL
        ),
        lambda: consultas.articulos(FiltroArticulos(), Orden((("nivel", False),)), Pagina(5), AL),
        lambda: consultas.evaluaciones(
            FiltroEvaluaciones(), Orden((("visto", False),)), Pagina(5), AL
        ),
    ]
    for caso in casos:
        with pytest.raises(FiltroInvalido) as error:
            caso()
        assert secreto not in str(error.value) and "xxx" not in str(error.value)


def test_la_pagina_de_articulos_continua_sin_repetir_ni_saltar(articulos):
    c = articulos.consultas
    p1 = c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(2), AL)
    p2 = c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(2, p1.siguiente), AL)
    p3 = c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(2, p2.siguiente), AL)
    assert [len(p.filas) for p in (p1, p2, p3)] == [2, 2, 1]
    assert [f.id for p in (p1, p2, p3) for f in p.filas] == TODOS_A_AL
    assert p3.siguiente is None
    with pytest.raises(FiltroInvalido):
        c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(2, p1.siguiente), DESPUES)


def test_todos_los_articulos_para_el_csv_y_su_maximo(articulos):
    c = articulos.consultas
    todas = c.articulos_todos(FiltroArticulos(), ORDEN_ARTICULOS, AL, 5)
    assert [f.id for f in todas] == TODOS_A_AL
    with pytest.raises(DemasiadasFilas):
        c.articulos_todos(FiltroArticulos(), ORDEN_ARTICULOS, AL, 4)


def test_el_detalle_de_sierra(articulos):
    d = articulos.consultas.articulo(SIERRA, AL)
    assert (d.nombre, d.categoria.codigo, d.identificacion.codigo) == (
        "MarcaT T-38A",
        "tools",
        "confirmed",
    )
    assert [p.id for p in d.publicaciones] == [P_SIERRA_TP02, P_FICHA, P_SIERRA_TP2]
    tp02, ficha, tp2 = d.publicaciones
    assert [(p.comercio.codigo, p.sucursal) for p in d.publicaciones] == [
        ("tienda-prueba", "tp-02"),
        ("tienda-prueba", None),
        ("tienda-prueba-2", "tp2-cv"),
    ]
    assert (tp02.precio.valor, tp02.antes.valor) == (Decimal("29.00"), Decimal("129.00"))
    assert tp02.enlace == "https://tienda.example.com/p/t38-3901"
    assert tp02.ultima_evaluacion.id == B1
    refs = tp02.referencias
    assert (refs.precio_habitual.valor, refs.precio_mercado_hoy.valor) == (
        Decimal(119),
        Decimal(119),
    )
    assert refs.minimo_60_dias_amazon.valor == Decimal(109)
    assert ficha.precio.valor == Decimal("105.00")
    assert tp2.precio.valor == Decimal("27.00") and tp2.liquidacion is True
    assert (tp2.disponibilidad.estado.codigo, tp2.disponibilidad.cantidad) == ("limited_stock", 1)
    assert tp2.ultima_evaluacion is None and tp2.referencias is None
    assert [e.id for e in d.evaluaciones] == [B1]
    despues = articulos.consultas.articulo(SIERRA, DESPUES)
    assert [e.id for e in despues.evaluaciones] == [B1_REEVALUADA, B1]


def test_las_series_de_precios(articulos):
    c = articulos.consultas
    series = c.precios(SIERRA, None, None, None, AL)
    assert [s.id_publicacion for s in series] == [P_SIERRA_TP02, P_FICHA, P_SIERRA_TP2]
    assert [[p.precio.valor for p in s.puntos] for s in series] == [
        [Decimal("29.00")],  # el de 60.00 es posterior a AL
        [Decimal("105.00"), Decimal("105.00")],
        [Decimal("35.00"), Decimal("27.00")],
    ]
    solo = c.precios(SIERRA, None, None, "tienda-prueba-2", AL)
    assert [s.id_publicacion for s in solo] == [P_SIERRA_TP2]
    solo = c.precios(SIERRA, None, None, "tienda-prueba", AL)
    assert [s.id_publicacion for s in solo] == [P_SIERRA_TP02, P_FICHA]
    recortada = c.precios(SIERRA, AL - 2 * HORA, None, None, AL)
    assert [len(s.puntos) for s in recortada] == [1, 1, 1]
    assert c.precios(SIERRA, None, DESPUES, None, AL) == series  # hasta se recorta a al
    with pytest.raises(FiltroInvalido) as error:
        c.precios(SIERRA, AL, AL - HORA, None, AL)
    assert error.value.parametro == "hasta"
    with pytest.raises(FiltroInvalido) as error:
        c.precios(SIERRA, None, None, "comercio-desconocido", AL)
    assert error.value.parametro == "comercio" and "desconocido" not in str(error.value)
    assert c.precios(UUID(int=0x47FF), None, None, None, AL) is None
    assert c.precios(FUTURO, None, None, None, AL) is None
    assert c.precios(SIERRA, AL + 5 * HORA, None, None, AL) == ()


def test_la_serie_de_disponibilidad(articulos):
    series = articulos.consultas.disponibilidad(SIERRA, None, None, None, AL)
    # Las observaciones de tp-02 y de la ficha también traen disponibilidad (in_stock).
    assert [s.id_publicacion for s in series] == [P_SIERRA_TP02, P_FICHA, P_SIERRA_TP2]
    assert [p.estado.codigo for p in series[2].puntos] == ["out_of_stock", "limited_stock"]
    solo = articulos.consultas.disponibilidad(SIERRA, None, None, "tienda-prueba-2", AL)
    assert [s.id_publicacion for s in solo] == [P_SIERRA_TP2]
    assert articulos.consultas.disponibilidad(FUTURO, None, None, None, AL) is None


def test_los_puntos_de_amazon(articulos):
    c = articulos.consultas
    puntos = c.amazon(SIERRA, None, None, AL)
    assert [(p.precio_buy_box.valor, p.ranking_principal) for p in puntos] == [
        (Decimal("119.00"), 12000),
        (Decimal("115.00"), 11000),
    ]
    assert len(c.amazon(SIERRA, None, None, DESPUES)) == 3
    assert c.amazon(TALADRO, None, None, AL) == ()
    assert c.amazon(FUTURO, None, None, AL) is None


def test_las_capturas_de_un_articulo(articulos):
    c = articulos.consultas
    k = c.capturas(SIERRA, AL)
    (comparable,) = k.comparables
    assert (comparable.condicion.codigo, comparable.moneda) == ("used", "MXN")
    assert comparable.precio_pedido.valor == Decimal("1500.00")
    assert comparable.tipo_de_cambio == Decimal("17.3")
    assert comparable.precio_usd.valor == Decimal("1500.00") / Decimal("17.3")
    assert (len(k.estimados), len(k.msrp)) == (1, 1)
    assert k.demanda_local.nivel.codigo == "medium"
    d = c.capturas(SIERRA, DESPUES)
    assert [x.fecha.isoformat() for x in d.comparables] == ["2026-11-12", "2026-11-10"]
    assert d.demanda_local.nivel.codigo == "high"
    assert c.capturas(REFERENCIA, AL).demanda_local is None
    vacias = c.capturas(MINUSCULA, AL)
    assert (vacias.comparables, vacias.estimados, vacias.msrp) == ((), (), ())
    assert vacias.demanda_local.nivel.codigo == "medium"
    assert c.capturas(FUTURO, AL) is None


def _momentos(valor):
    """Cada ``Momento`` que cuelga de ``valor`` (modelos, tuplas)."""
    if isinstance(valor, Momento):
        yield valor
    elif isinstance(valor, tuple):
        for elemento in valor:
            yield from _momentos(elemento)
    elif dataclasses.is_dataclass(valor):
        for campo in dataclasses.fields(valor):
            yield from _momentos(getattr(valor, campo.name))


def _todo_a_al(c, al):
    pagina = c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(50), al)
    resultados = [pagina.filas, pagina.al]
    for id_ in (SIERRA, TALADRO, FUTURO):
        resultados += [
            c.articulo(id_, al),
            c.precios(id_, None, None, None, al),
            c.disponibilidad(id_, None, None, None, al),
            c.amazon(id_, None, None, al),
            c.capturas(id_, al),
        ]
    return resultados


def test_ningun_metodo_de_articulos_devuelve_nada_posterior_a_al(articulos):
    momentos = list(_momentos(tuple(r for r in _todo_a_al(articulos.consultas, AL) if r)))
    assert momentos
    assert all(m.utc <= AL for m in momentos)


@pytest.mark.parametrize("malo", ["valor-malo-123", 7])
def test_un_id_que_no_es_uuid_levanta_type_error_sin_el_valor(articulos, malo):
    c = articulos.consultas
    llamadas = (
        lambda: c.articulo(malo, AL),
        lambda: c.precios(malo, None, None, None, AL),
        lambda: c.disponibilidad(malo, None, None, None, AL),
        lambda: c.amazon(malo, None, None, AL),
        lambda: c.capturas(malo, AL),
    )
    for llamada in llamadas:
        with pytest.raises(TypeError) as error:
            llamada()
        assert str(malo) not in str(error.value)


def test_al_sin_desfase_levanta_type_error_en_articulos(articulos):
    c = articulos.consultas
    sin_desfase = AL.replace(tzinfo=None)
    for llamada in (
        lambda: c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(5), sin_desfase),
        lambda: c.articulo(SIERRA, sin_desfase),
        lambda: c.capturas(SIERRA, sin_desfase),
    ):
        with pytest.raises(TypeError):
            llamada()


def test_leer_articulos_no_cambia_nada(articulos):
    antes = _todas_las_filas(articulos)
    _todo_a_al(articulos.consultas, AL)
    articulos.consultas.articulos_todos(FiltroArticulos(), ORDEN_ARTICULOS, AL, 10)
    assert antes == _todas_las_filas(articulos)


# --- Solo PostgreSQL -------------------------------------------------------------------------


def test_cada_metodo_publico_abre_su_transaccion_con_set_transaction_read_only(lectura_postgres):
    c, motor = lectura_postgres.consultas, lectura_postgres.motor
    filtro, orden, pagina = FiltroEvaluaciones(), ORDEN_EVALUACIONES, Pagina(5)
    llamadas = {
        "resumen": lambda: c.resumen(AL),
        "evaluaciones": lambda: c.evaluaciones(filtro, orden, pagina, AL),
        "evaluaciones_todas": lambda: c.evaluaciones_todas(filtro, orden, AL, 10),
        "evaluacion": lambda: c.evaluacion(B1),
        "entrada": lambda: c.entrada(B1),
        "revision_manual": lambda: c.revision_manual(FiltroRevision(), ORDEN_REVISION, pagina, AL),
        "cargas": lambda: c.cargas(FiltroCargas(), pagina, AL),
        "carga": lambda: c.carga(CARGA_1),
        "configuracion": lambda: c.configuracion(lectura_postgres.datos.id_config),
        "articulos": lambda: c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, pagina, AL),
        "articulos_todos": lambda: c.articulos_todos(FiltroArticulos(), ORDEN_ARTICULOS, AL, 10),
        "articulo": lambda: c.articulo(SIERRA, AL),
        "precios": lambda: c.precios(SIERRA, None, None, None, AL),
        "disponibilidad": lambda: c.disponibilidad(SIERRA, None, None, None, AL),
        "amazon": lambda: c.amazon(SIERRA, None, None, AL),
        "capturas": lambda: c.capturas(SIERRA, AL),
    }
    sentencias = []

    def registrar(conexion, cursor, sentencia, parametros, contexto, varias):
        sentencias.append(sentencia)

    event.listen(motor, "before_cursor_execute", registrar)
    try:
        for nombre, llamada in llamadas.items():
            sentencias.clear()
            llamada()
            assert sentencias, nombre
            assert sentencias[0] == "SET TRANSACTION READ ONLY", nombre
            assert sentencias.count("SET TRANSACTION READ ONLY") == 1, nombre
    finally:
        event.remove(motor, "before_cursor_execute", registrar)


def test_un_error_de_la_base_sale_sin_la_url_ni_el_sql(lectura_postgres):
    url = lectura_postgres.motor.url.set(database="oip_t39_no_existe")
    motor = crear_motor(url)
    try:
        c = ConsultasLecturaPostgres(motor, lectura_postgres.datos.config, ZONA)
        for llamada in (
            lambda: c.resumen(AL),
            lambda: c.evaluacion(B1),
            lambda: c.cargas(FiltroCargas(), Pagina(5), AL),
            lambda: c.articulos(FiltroArticulos(), ORDEN_ARTICULOS, Pagina(5), AL),
        ):
            with pytest.raises(ErrorRepositorio) as error:
                llamada()
            texto = str(error.value)
            assert "oip_t39_no_existe" not in texto and "SELECT" not in texto
            assert not url.host or url.host not in texto
            assert error.value.__cause__ is None and error.value.__context__ is None
    finally:
        motor.dispose()


# --- Comercios del filtro (T42) --------------------------------------------------------------


def test_los_comercios_son_los_de_la_configuracion_y_particular_al_final(lectura):
    comercios = lectura.consultas.comercios()
    codigos = [c.codigo for c in comercios]
    assert codigos[-1] == "particular" and codigos[:-1] == sorted(codigos[:-1])
    assert set(codigos[:-1]) == set(lectura.datos.config.contenido.retailers)
    assert {c.codigo: c.texto for c in comercios}["homedepot"] == "Home Depot"
    # Cada uno es un valor que el filtro acepta.
    FiltroEvaluaciones(comercios=set(codigos)).validar_comercios(lectura.datos.config)


# --- Registros de Jesús: canal distinto y tiendas (T53) --------------------------------------


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def registros(request):
    """La lectura de los mismos datos con la configuración del esquema "2" (``CONFIG_V2``)."""
    for sembrados in _lectura_de(request.param):
        if sembrados.motor is None:
            consultas = ConsultasLecturaMemoria(
                sembrados.datos.repo, datos.CONFIG_V2, ZONA, avisos=sembrados.avisos
            )
        else:
            consultas = ConsultasLecturaPostgres(sembrados.motor, datos.CONFIG_V2, ZONA)
        yield dataclasses.replace(sembrados, consultas=consultas)


def _tiendas(registros, al=AL):
    return {t.codigo: t for t in registros.consultas.tiendas(al)}


@pytest.mark.scenario("C10")
def test_c10_la_venta_local_de_la_sierra_queda_como_canal_distinto(registros):
    resultados = registros.consultas.resultados_reales(AL)
    assert [r.id for r in resultados] == [datos.VENTA_TALADRO, datos.VENTA_SIERRA]  # sold_on
    taladro, sierra = resultados
    assert sierra.evaluacion == B1
    assert (sierra.canal.codigo, sierra.canal.texto) == ("local", "Venta local")
    assert (sierra.canal_recomendado.codigo, sierra.canal_recomendado.texto) == (
        "amazon",
        "Amazon",
    )
    assert sierra.canal_distinto is True
    assert sierra.unidades == 1 and sierra.vendido == dt.date(2026, 11, 15)
    assert sierra.comprado == dt.date(2026, 11, 10)
    assert sierra.precio_compra.valor == Decimal("31.25")
    assert sierra.precio_venta.valor == Decimal("116.10")
    assert sierra.costos_reales.valor == Decimal("9.50")
    assert sierra.capturado.utc == AL - HORA
    # B2 recomendó venta local y se vendió por venta local: no es canal distinto.
    assert (taladro.evaluacion, taladro.canal.codigo) == (B2, "local")
    assert taladro.canal_recomendado.codigo == "local" and taladro.canal_distinto is False


@pytest.mark.scenario("C10")
def test_c10_un_resultado_posterior_a_al_no_entra_y_despues_si(registros):
    despues = registros.consultas.resultados_reales(DESPUES)
    assert [r.id for r in despues] == [
        datos.VENTA_TALADRO,
        datos.VENTA_SIERRA,
        datos.VENTA_POSTERIOR,
    ]
    posterior = despues[-1]
    assert posterior.canal.codigo == "amazon" and posterior.canal_recomendado.codigo == "amazon"
    assert posterior.canal_distinto is False
    assert registros.consultas.resultados_reales(AL - 2 * HORA) == ()


@pytest.mark.scenario("C9")
def test_la_tienda_de_c9_tiene_zona_historial_y_baja_a_media(registros):
    tienda = _tiendas(registros)[datos.TIENDA_C9]
    assert tienda.comercio.codigo == "tienda-prueba"
    assert (tienda.zona.codigo, tienda.zona.texto) == ("ZONA_1", "Zona 1")
    assert tienda.sin_distancia is False
    # 4 visitas al anaquel (la llamada no cuenta) y 2 fallas: baja de Alta a Media.
    assert tienda.visitas == 4
    assert (tienda.confianza_ajustada.codigo, tienda.confianza_ajustada.texto) == (
        "MEDIA",
        "Media",
    )
    assert tienda.precios_distintos is False
    assert tienda.ultima_visita.utc == AL - 2 * HORA  # la llamada es la más reciente


@pytest.mark.scenario("C9")
def test_con_3_encontrado_seguidos_la_tienda_recupera_su_nivel(registros):
    tienda = _tiendas(registros, DESPUES)[datos.TIENDA_C9]
    assert tienda.visitas == 0
    assert tienda.confianza_ajustada.codigo == "ALTA"


@pytest.mark.scenario("C14 (a)")
def test_c14a_la_segunda_visita_con_precio_distinto_marca_la_tienda(registros):
    tienda = _tiendas(registros)[datos.TIENDA_C14]
    assert tienda.precios_distintos is True
    assert tienda.visitas == 4 and tienda.confianza_ajustada.codigo == "ALTA"
    # No está en PAR-03: sin comercio y sin distancia.
    assert tienda.comercio is None and tienda.zona is None and tienda.sin_distancia is True
    # Antes de la segunda "precio distinto" (hace 3 días) no hay aviso.
    antes = _tiendas(registros, AL - 3 * datos.DIA - HORA)[datos.TIENDA_C14]
    assert antes.precios_distintos is False and antes.visitas == 3


@pytest.mark.scenario("C14 (a)")
def test_c14a_una_visita_capturada_despues_de_al_solo_cuenta_despues(registros):
    assert _tiendas(registros)[datos.TIENDA_C14].visitas == 4
    tienda = _tiendas(registros, DESPUES)[datos.TIENDA_C14]
    # encontrado, precio distinto, encontrado, precio distinto, no encontrado.
    assert tienda.visitas == 5 and tienda.precios_distintos is True
    assert tienda.confianza_ajustada.codigo == "ALTA"  # 1 falla no baja


def test_las_tiendas_son_las_de_par03_y_las_visitadas_en_orden(registros):
    tiendas = registros.consultas.tiendas(AL)
    codigos = [t.codigo for t in tiendas]
    assert codigos == sorted(set(datos.CONFIG_V2.contenido.stores) | {datos.TIENDA_C14})
    sin_visitas = [t for t in tiendas if t.codigo not in (datos.TIENDA_C9, datos.TIENDA_C14)]
    assert sin_visitas
    for t in sin_visitas:
        assert t.visitas == 0 and t.ultima_visita is None and t.precios_distintos is False
        assert t.confianza_ajustada.codigo == "ALTA"
        # En la configuración de prueba solo tp-cv tiene distancia.
        assert t.sin_distancia is True and t.zona is None and t.comercio is not None


def test_tiendas_exige_la_configuracion_del_esquema_2(lectura):
    with pytest.raises(ValueError, match="esquema 2"):
        lectura.consultas.tiendas(AL)


def test_al_sin_desfase_levanta_type_error_en_registros(registros):
    sin_zona = AL.replace(tzinfo=None)
    for llamada in (registros.consultas.resultados_reales, registros.consultas.tiendas):
        with pytest.raises(TypeError):
            llamada(sin_zona)


def test_leer_registros_no_cambia_nada(registros):
    antes = _todas_las_filas(registros)
    registros.consultas.resultados_reales(AL)
    registros.consultas.tiendas(AL)
    assert antes == _todas_las_filas(registros)


def test_resultados_reales_y_tiendas_abren_su_transaccion_de_solo_lectura(lectura_postgres):
    motor = lectura_postgres.motor
    c = ConsultasLecturaPostgres(motor, datos.CONFIG_V2, ZONA)
    sentencias = []

    def registrar(conexion, cursor, sentencia, parametros, contexto, varias):
        sentencias.append(sentencia)

    event.listen(motor, "before_cursor_execute", registrar)
    try:
        for llamada in (lambda: c.resultados_reales(AL), lambda: c.tiendas(AL)):
            sentencias.clear()
            llamada()
            assert sentencias and sentencias[0] == "SET TRANSACTION READ ONLY"
            assert sentencias.count("SET TRANSACTION READ ONLY") == 1
    finally:
        event.remove(motor, "before_cursor_execute", registrar)


# --- Viajes y avisos (T60; CTR-19) ------------------------------------------------------------


def test_viajes_a_al_da_el_viaje_ir_de_b1_y_la_espera_de_b2(lectura):
    dato = lectura.consultas.viajes(AL)
    assert [v.id for v in dato.viajes] == [datos.VIAJE_1]
    viaje = dato.viajes[0]
    assert viaje.tiendas == (datos.TIENDA_C9,)
    assert (viaje.zona.codigo, viaje.zona.texto) == ("ZONA_1", "Zona 1")
    assert viaje.km == Decimal("50") and viaje.horas == Decimal("3.0")
    assert (viaje.costo.valor, viaje.costo.texto) == (Decimal("55.00"), "$55.00")
    assert viaje.ganancia_oportunidades.valor == Decimal("134.19")
    assert (viaje.ganancia.valor, viaje.ganancia.texto) == (Decimal("79.19"), "$79.19")
    assert viaje.llamar is False
    assert viaje.sin_confirmar is True and viaje.confianza.codigo == "MEDIA"
    assert viaje.calculado.utc == AL - 30 * MIN
    assert [o.id for o in viaje.oportunidades] == [B1]
    b1 = viaje.oportunidades[0]
    assert b1.producto == fila(lectura, B1).producto
    assert b1.nivel.codigo == "MUY_RECOMENDABLE" and b1.canal_elegido.codigo == "amazon"
    assert b1.ganancia.valor == fila(lectura, B1).amazon.ganancia_total.valor
    # B2 en espera; el estado viejo de B2_PREVIA (ya no vigente) no sale.
    assert [e.oportunidad.id for e in dato.en_espera] == [B2]
    espera = dato.en_espera[0]
    assert espera.tienda == datos.TIENDA_C9
    assert espera.espera_hasta.utc == AL + 2 * datos.DIA - 2 * HORA
    assert espera.desde.utc == AL - 2 * HORA
    assert espera.confianza.codigo == "ALTA" and espera.sin_confirmar is False


def test_viajes_solo_lee_oportunidades_vigentes_y_nada_posterior_a_al(lectura):
    despues = lectura.consultas.viajes(DESPUES)
    # B1 ya no es vigente (se reevaluó): su viaje no sale; sale el de POSTERIOR.
    assert [v.id for v in despues.viajes] == [datos.VIAJE_2]
    assert [o.id for o in despues.viajes[0].oportunidades] == [POSTERIOR]
    assert despues.viajes[0].llamar is True
    assert [e.oportunidad.id for e in despues.en_espera] == [B2]
    # Antes de que se calculara el viaje: solo la espera de B2.
    antes = lectura.consultas.viajes(AL - HORA)
    assert antes.viajes == () and [e.oportunidad.id for e in antes.en_espera] == [B2]
    assert lectura.consultas.viajes(AL - 3 * HORA).en_espera == ()


@pytest.mark.scenario("C11")
@pytest.mark.scenario("C15 (d)")
def test_los_avisos_no_entregados_traen_sus_oportunidades(lectura):
    avisos = lectura.consultas.avisos_no_entregados(AL)
    # El más reciente primero; AVISO_TARDE sigue por entregar a AL; el de tienda se entregó.
    assert [a.id for a in avisos] == [datos.AVISO_C15D, datos.AVISO_C11]
    agrupado, inmediato = avisos
    assert (agrupado.clase.codigo, agrupado.clase.texto) == ("AGRUPADO", "Agrupado")
    assert [o.id for o in agrupado.oportunidades] == [B5, B7]  # orden de decisión
    assert agrupado.no_entregado.utc == AL - 5 * MIN and agrupado.intentos == 4
    assert (inmediato.clase.codigo, inmediato.clase.texto) == ("INMEDIATO", "Inmediato")
    assert [o.id for o in inmediato.oportunidades] == [B1]
    assert inmediato.decidido.utc == AL - 30 * MIN
    assert inmediato.primer_intento.utc == AL - 30 * MIN
    assert inmediato.no_entregado.utc == AL - 15 * MIN
    despues = lectura.consultas.avisos_no_entregados(DESPUES)
    assert [a.id for a in despues] == [datos.AVISO_TARDE, datos.AVISO_C15D, datos.AVISO_C11]
    assert despues[0].oportunidades == ()
    assert lectura.consultas.avisos_no_entregados(AL - 20 * MIN) == ()


@pytest.mark.scenario("C14 (b)")
def test_los_avisos_de_tienda_abiertos_piden_registrar_la_distancia(lectura):
    avisos = lectura.consultas.avisos_de_tienda(AL)
    assert [(a.tienda, a.tipo.codigo) for a in avisos] == [
        (datos.TIENDA_C14, "PRECIOS_DISTINTOS"),
        (datos.TIENDA_SIN_DISTANCIA, "SIN_DISTANCIA"),
    ]
    precios, distancia = avisos
    assert precios.enviado is True and precios.tipo.texto == "Precios distintos"
    assert precios.levantado.utc == AL - 3 * datos.DIA
    assert distancia.enviado is False and distancia.tipo.texto == "Sin distancia"
    assert distancia.que_hacer == f"Registra la distancia de {datos.TIENDA_SIN_DISTANCIA}"
    assert distancia.comercio is None  # no está en PAR-03
    despues = [a.tienda for a in lectura.consultas.avisos_de_tienda(DESPUES)]
    assert despues == [datos.TIENDA_C14, datos.TIENDA_TARDE, datos.TIENDA_SIN_DISTANCIA]
    # El de TIENDA_C9 estuvo abierto entre AL − 5 días y AL − 4 días.
    entonces = lectura.consultas.avisos_de_tienda(AL - 4 * datos.DIA - HORA)
    assert [(a.tienda, a.tipo.codigo) for a in entonces] == [(datos.TIENDA_C9, "SIN_DISTANCIA")]


def test_el_comercio_de_un_aviso_de_tienda_sale_de_par03(registros):
    entonces = registros.consultas.avisos_de_tienda(AL - 4 * datos.DIA - HORA)
    assert entonces[0].tienda == datos.TIENDA_C9  # en PAR-03 de CONFIG_V2
    assert (entonces[0].comercio.codigo, entonces[0].comercio.texto) == (
        "tienda-prueba",
        "tienda-prueba",
    )


def test_las_filas_de_evaluacion_traen_su_viaje_y_su_aviso(lectura):
    b1 = fila(lectura, B1, FiltroEvaluaciones.oportunidades())
    assert (b1.viaje.recomendacion.codigo, b1.viaje.recomendacion.texto) == ("IR", "Ir")
    assert b1.viaje.motivo is None and b1.viaje.espera_hasta is None
    assert (b1.aviso.decision.codigo, b1.aviso.decision.texto) == ("INMEDIATO", "Inmediato")
    assert (b1.aviso.estado.codigo, b1.aviso.estado.texto) == (
        "NO_ENTREGADO",
        "Aviso no entregado",
    )
    b2 = fila(lectura, B2, FiltroEvaluaciones.oportunidades())
    assert b2.viaje.recomendacion.texto == "En espera"
    assert b2.viaje.espera_hasta.utc == AL + 2 * datos.DIA - 2 * HORA
    assert b2.aviso.decision.texto == "En espera" and b2.aviso.estado is None
    # B5 no es una oportunidad vigente: sin viaje, pero su decisión sí se lee.
    b5 = fila(lectura, B5)
    assert b5.viaje is None and b5.aviso.estado.codigo == "NO_ENTREGADO"
    assert fila(lectura, B7).viaje is None
    # Sin decisión ni estado: nada.
    assert fila(lectura, B2_PREVIA).viaje is None and fila(lectura, B2_PREVIA).aviso is None


def test_el_viaje_y_el_aviso_de_una_fila_son_a_al(lectura):
    # Antes de la decisión de B1 no hay aviso; entre la decisión y la no entrega, por entregar.
    assert fila(lectura, B1, al=AL - HORA).aviso is None
    assert fila(lectura, B1, al=AL - HORA).viaje is None
    assert fila(lectura, B1, al=AL - 20 * MIN).aviso.estado.codigo == "PENDIENTE"
    # B7 quedó acumulada a las AL − 40 min; su agrupado existe desde AL − 20 min.
    assert fila(lectura, B7, al=AL - 30 * MIN).aviso.estado.codigo == "ACUMULADO"
    assert fila(lectura, B7, al=AL - 10 * MIN).aviso.estado.codigo == "PENDIENTE"
    # Después de AL, B1 ya no es vigente: su estado de viaje ya no cuenta.
    b1 = fila(lectura, B1, al=DESPUES)
    assert b1.viaje is None and b1.aviso.estado.codigo == "NO_ENTREGADO"


def test_el_csv_de_evaluaciones_trae_el_viaje_y_el_aviso(lectura):
    filas = lectura.consultas.evaluaciones_todas(
        FiltroEvaluaciones.oportunidades(), ORDEN_EVALUACIONES, AL, 10
    )
    assert [(f.id, f.viaje.recomendacion.codigo) for f in filas] == [(B1, "IR"), (B2, "EN_ESPERA")]
    assert [f.aviso.decision.codigo for f in filas] == ["INMEDIATO", "EN_ESPERA"]


def test_sin_repositorio_de_avisos_la_memoria_no_tiene_viajes_ni_avisos(lectura_memoria):
    sembrados = lectura_memoria.datos
    c = ConsultasLecturaMemoria(sembrados.repo, sembrados.config, ZONA)
    assert c.viajes(AL).viajes == () and c.viajes(AL).en_espera == ()
    assert c.avisos_no_entregados(AL) == () and c.avisos_de_tienda(AL) == ()
    assert fila(lectura_memoria, B1).aviso is not None  # el de la batería sí los trae
    pagina = c.evaluaciones(FiltroEvaluaciones(), ORDEN_EVALUACIONES, Pagina(50), AL)
    assert all(f.viaje is None and f.aviso is None for f in pagina.filas)
    with pytest.raises(TypeError, match="avisos"):
        ConsultasLecturaMemoria(sembrados.repo, sembrados.config, ZONA, avisos=object())


def test_al_sin_desfase_levanta_type_error_en_viajes_y_avisos(lectura):
    sin_zona = AL.replace(tzinfo=None)
    for llamada in (
        lectura.consultas.viajes,
        lectura.consultas.avisos_no_entregados,
        lectura.consultas.avisos_de_tienda,
    ):
        with pytest.raises(TypeError):
            llamada(sin_zona)


def test_leer_viajes_y_avisos_no_cambia_nada(lectura):
    antes = _todas_las_filas(lectura), _filas_de_avisos(lectura)
    lectura.consultas.viajes(AL)
    lectura.consultas.avisos_no_entregados(AL)
    lectura.consultas.avisos_de_tienda(AL)
    lectura.ids(FiltroEvaluaciones())
    assert antes == (_todas_las_filas(lectura), _filas_de_avisos(lectura))


def _filas_de_avisos(lectura):
    from oip.persistencia.avisos import tablas as tablas_avisos

    if lectura.motor is None:
        return {
            t.name: [dict(f) for f in lectura.avisos.filas(t)]
            for t in tablas_avisos.metadata.tables.values()
        }
    resultado = {}
    with lectura.motor.connect() as conexion:
        for t in tablas_avisos.metadata.tables.values():
            consulta = t.select().order_by(*t.primary_key.columns)
            resultado[t.name] = [dict(r._mapping) for r in conexion.execute(consulta)]
    return resultado


def test_viajes_y_avisos_abren_una_transaccion_de_solo_lectura(lectura_postgres):
    motor = lectura_postgres.motor
    c = lectura_postgres.consultas
    sentencias = []

    def registrar(conexion, cursor, sentencia, parametros, contexto, varias):
        sentencias.append(sentencia)

    event.listen(motor, "before_cursor_execute", registrar)
    try:
        for llamada in (
            lambda: c.viajes(AL),
            lambda: c.avisos_no_entregados(AL),
            lambda: c.avisos_de_tienda(AL),
            lambda: c.evaluaciones(FiltroEvaluaciones(), ORDEN_EVALUACIONES, Pagina(5), AL),
            lambda: c.evaluaciones_todas(FiltroEvaluaciones(), ORDEN_EVALUACIONES, AL, 50),
        ):
            sentencias.clear()
            llamada()
            assert sentencias and sentencias[0] == "SET TRANSACTION READ ONLY"
            assert sentencias.count("SET TRANSACTION READ ONLY") == 1
    finally:
        event.remove(motor, "before_cursor_execute", registrar)


# --- DEC-356: precio "antes" y enlace a Amazon de la pantalla Oportunidades ------------------


def test_la_fila_y_el_detalle_traen_el_precio_antes_y_el_enlace_a_amazon(articulos):
    consultas = articulos.consultas
    filtro = FiltroEvaluaciones(resultados={NIVEL_ASIGNADO})
    filas = {
        f.id: f for f in consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(50), AL).filas
    }
    b1 = filas[B1]
    assert b1.antes is not None and b1.antes.texto == "$129.00"
    # La ficha de Amazon más reciente del producto a AL (la de AL + 1 h todavía no existe).
    assert b1.enlace_amazon == datos_articulos.URL_FICHA
    detalle = consultas.evaluacion(B1, al=AL)
    assert detalle.antes == b1.antes and detalle.enlace_amazon == datos_articulos.URL_FICHA
    # Sin ficha de Amazon del producto: sin enlace.
    assert filas[B2].enlace_amazon is None


def _agregar_gtin(lectura, id_producto, valor):
    fila = {"kind": "gtin", "value": valor, "product_id": id_producto}
    if lectura.motor is None:
        lectura.datos.repo._escribir([(tablas.product_identifier, fila)])
    else:
        with lectura.motor.begin() as conexion:
            conexion.execute(tablas.product_identifier.insert().values(**fila))


def test_la_fila_y_el_detalle_traen_el_codigo_de_barras_del_producto(articulos):
    """DEC-357: el GTIN del producto (el menor si tiene varios) para los enlaces de búsqueda."""
    consultas = articulos.consultas
    filtro = FiltroEvaluaciones(resultados={NIVEL_ASIGNADO})

    def filas():
        pagina = consultas.evaluaciones(filtro, ORDEN_EVALUACIONES, Pagina(50), AL)
        return {f.id: f for f in pagina.filas}

    # Sin código de barras: ``None``.
    assert filas()[B1].gtin is None and consultas.evaluacion(B1, al=AL).gtin is None
    _agregar_gtin(articulos, SIERRA, "00037103405333")
    _agregar_gtin(articulos, SIERRA, "00037103405340")
    assert filas()[B1].gtin == "00037103405333"
    assert consultas.evaluacion(B1, al=AL).gtin == "00037103405333"
    # Otro producto no lo hereda.
    assert filas()[B2].gtin is None
