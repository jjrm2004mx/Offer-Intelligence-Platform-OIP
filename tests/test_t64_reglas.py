"""T64: reglas puras de consulta responsable (CMP-60 a CMP-63; RN-010 v3; A2 a A5).

Pausas, reintentos, caché y planificador con los números del REQ y sus límites (exactamente
20%, exactamente 10 consultas, 7 días justos). Todo sintético: ninguna prueba abre la red ni
consulta un comercio (DEC-194).
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from config_v3 import configuracion_v3
from oip.adquisicion import (
    PRIORIDAD,
    Catalogo,
    Consulta,
    EstadoTrabajo,
    MotivoPausa,
    Pausa,
    ProductoConfirmado,
    Proposito,
    PublicacionSeguida,
    Resultado,
    TipoTrabajo,
    Trabajo,
    autorizar,
    consultas_del_dia,
    contar_bloqueo,
    dentro_de_horario,
    elegir,
    en_pausa,
    planificar,
    proposito_de,
    puede_consultar,
    revisar_bloqueo,
    siguiente_intento,
    vigente,
)

TIJ = ZoneInfo("America/Tijuana")
FASE1 = configuracion_v3().contenido.acquisition
FASE2 = configuracion_v3(acquisition__phase=2).contenido.acquisition
HD = "homedepot"
AMZ = "amazon"


def _t(dia: int, hora: int, minuto: int = 0, mes: int = 12) -> datetime:
    return datetime(2026, mes, dia, hora, minuto, tzinfo=TIJ)


# Lunes 14 de diciembre de 2026, 10:00 en Tijuana.
LUNES = _t(14, 10)


def _consultas(total: int, bloqueadas: int, ahora: datetime, otro=Resultado.OK) -> list[Consulta]:
    """``total`` consultas en la última hora (una cada ``60/total`` min), ``bloqueadas`` de
    ellas ``BLOQUEADA`` y el resto ``otro``."""
    paso = timedelta(minutes=59) / max(total - 1, 1)
    return [
        Consulta(ahora - paso * i, Resultado.BLOQUEADA if i < bloqueadas else otro)
        for i in range(total)
    ]


def _pausa_desde(decision, ahora) -> Pausa:
    return decision.pausa(HD, ahora)


# --- A2: pausa por bloqueo -------------------------------------------------------------


@pytest.mark.scenario("A2 (a)")
def test_a2_a_8_de_30_pausa_24_h_en_fase_2():
    decision = revisar_bloqueo(_consultas(30, 8, LUNES), [], LUNES, 2, FASE2)
    assert (decision.pausar, decision.motivo) == (True, MotivoPausa.PAUSA)
    assert (decision.bloqueadas, decision.total, decision.escalon) == (8, 30, 1)
    assert decision.hasta == LUNES + timedelta(hours=24)
    assert not decision.hasta_autorizar


@pytest.mark.scenario("A2 (a)")
def test_a2_a_en_fase_1_la_primera_pausa_queda_hasta_autorizar():
    decision = revisar_bloqueo(_consultas(30, 8, LUNES), [], LUNES, 1, FASE1)
    assert decision.pausar and decision.escalon == 1
    assert decision.hasta is None and decision.hasta_autorizar


@pytest.mark.scenario("A2 (a)")
def test_a2_a_sin_la_bandera_la_fase_1_tambien_pausa_24_h():
    cfg = configuracion_v3(acquisition__block__phase1_first_step_until_authorized=False)
    decision = revisar_bloqueo(_consultas(30, 8, LUNES), [], LUNES, 1, cfg.contenido.acquisition)
    assert decision.hasta == LUNES + timedelta(hours=24)


@pytest.mark.scenario("A2 (b)")
@pytest.mark.parametrize("fase", [1, 2])
def test_a2_b_5_de_30_sigue(fase):
    decision = revisar_bloqueo(_consultas(30, 5, LUNES), [], LUNES, fase, FASE1)
    assert (decision.pausar, decision.motivo) == (False, MotivoPausa.BAJO_EL_UMBRAL)
    assert (decision.bloqueadas, decision.total) == (5, 30)


@pytest.mark.scenario("A2 (c)")
@pytest.mark.parametrize("fase", [1, 2])
def test_a2_c_2_de_4_sigue_por_pocas_consultas(fase):
    decision = revisar_bloqueo(_consultas(4, 2, LUNES), [], LUNES, fase, FASE1)
    assert (decision.pausar, decision.motivo) == (False, MotivoPausa.POCAS_CONSULTAS)


@pytest.mark.scenario("A2 (c)")
def test_9_consultas_todas_bloqueadas_no_pausan():
    decision = revisar_bloqueo(_consultas(9, 9, LUNES), [], LUNES, 2, FASE2)
    assert decision.motivo is MotivoPausa.POCAS_CONSULTAS


@pytest.mark.scenario("A2 (b)")
def test_exactamente_20_por_ciento_con_10_consultas_sigue():
    decision = revisar_bloqueo(_consultas(10, 2, LUNES), [], LUNES, 2, FASE2)
    assert decision.motivo is MotivoPausa.BAJO_EL_UMBRAL


@pytest.mark.scenario("A2 (a)")
def test_3_de_10_pausa():
    decision = revisar_bloqueo(_consultas(10, 3, LUNES), [], LUNES, 2, FASE2)
    assert decision.pausar and (decision.bloqueadas, decision.total) == (3, 10)


@pytest.mark.scenario("A4")
def test_los_errores_temporales_cuentan_como_consultas_pero_no_como_bloqueadas():
    assert not revisar_bloqueo(
        _consultas(10, 0, LUNES, Resultado.ERROR), [], LUNES, 2, FASE2
    ).pausar
    sigue = revisar_bloqueo(_consultas(10, 2, LUNES, Resultado.ERROR), [], LUNES, 2, FASE2)
    assert (sigue.motivo, sigue.bloqueadas, sigue.total) == (MotivoPausa.BAJO_EL_UMBRAL, 2, 10)
    assert revisar_bloqueo(_consultas(10, 3, LUNES, Resultado.ERROR), [], LUNES, 2, FASE2).pausar


def test_la_ventana_incluye_su_inicio_y_no_lo_anterior_ni_lo_futuro():
    inicio = LUNES - timedelta(minutes=60)
    consultas = [
        Consulta(inicio, Resultado.BLOQUEADA),
        Consulta(inicio - timedelta(microseconds=1), Resultado.BLOQUEADA),
        Consulta(LUNES, Resultado.OK),
        Consulta(LUNES + timedelta(seconds=1), Resultado.BLOQUEADA),
    ]
    assert contar_bloqueo(consultas, LUNES, FASE2) == (1, 2)


def test_la_ventana_se_cuenta_en_tiempo_real_con_otra_zona():
    # Las mismas consultas en UTC cuentan igual.
    consultas = [
        Consulta(c.instante.astimezone(UTC), c.resultado) for c in _consultas(30, 8, LUNES)
    ]
    assert contar_bloqueo(consultas, LUNES, FASE2) == (8, 30)


# --- A3: pausas escalonadas ------------------------------------------------------------


@pytest.mark.scenario("A3")
def test_a3_lunes_24_h_jueves_48_h_domingo_hasta_autorizar():
    lunes = revisar_bloqueo(_consultas(30, 8, LUNES), [], LUNES, 2, FASE2)
    assert (lunes.escalon, lunes.hasta) == (1, _t(15, 10))  # se reanuda el martes
    pausas = [_pausa_desde(lunes, LUNES)]
    assert not en_pausa(pausas, _t(15, 10)) and en_pausa(pausas, _t(15, 9, 59))

    jueves = _t(17, 10)
    decision = revisar_bloqueo(_consultas(30, 8, jueves), pausas, jueves, 2, FASE2)
    assert (decision.escalon, decision.hasta) == (2, _t(19, 10))  # se reanuda el sábado
    pausas.append(_pausa_desde(decision, jueves))

    domingo = _t(20, 10)
    decision = revisar_bloqueo(_consultas(30, 8, domingo), pausas, domingo, 2, FASE2)
    assert decision.escalon == 3 and decision.hasta_autorizar
    pausas.append(_pausa_desde(decision, domingo))
    assert en_pausa(pausas, domingo + timedelta(days=30))  # no se reanuda sola


@pytest.mark.scenario("A3")
def test_a3_en_fase_1_la_pausa_del_lunes_ya_queda_hasta_autorizar():
    decision = revisar_bloqueo(_consultas(30, 8, LUNES), [], LUNES, 1, FASE1)
    assert decision.escalon == 1 and decision.hasta_autorizar


@pytest.mark.scenario("A3")
def test_un_bloqueo_a_7_dias_y_1_min_de_la_reanudacion_vuelve_a_24_h():
    previa = Pausa(HD, LUNES, LUNES + timedelta(hours=24), 1, 8, 30)
    reanudacion = LUNES + timedelta(hours=24)
    tarde = reanudacion + timedelta(days=7, minutes=1)
    decision = revisar_bloqueo(_consultas(30, 8, tarde), [previa], tarde, 2, FASE2)
    assert (decision.escalon, decision.hasta) == (1, tarde + timedelta(hours=24))


@pytest.mark.scenario("A3")
def test_un_bloqueo_a_7_dias_justos_de_la_reanudacion_es_el_2o_escalon():
    previa = Pausa(HD, LUNES, LUNES + timedelta(hours=24), 1, 8, 30)
    justo = LUNES + timedelta(hours=24, days=7)
    decision = revisar_bloqueo(_consultas(30, 8, justo), [previa], justo, 2, FASE2)
    assert (decision.escalon, decision.hasta) == (2, justo + timedelta(hours=48))


def test_tras_el_3er_escalon_autorizado_otro_bloqueo_en_la_racha_sigue_hasta_autorizar():
    tercera = Pausa(HD, LUNES, None, 3, 8, 30, autorizada_en=_t(15, 9), autorizada_por="jesus")
    ahora = _t(16, 9)
    decision = revisar_bloqueo(_consultas(30, 8, ahora), [tercera], ahora, 2, FASE2)
    assert decision.escalon == 3 and decision.hasta_autorizar


def test_en_fase_1_tras_autorizar_la_1a_un_bloqueo_en_la_racha_es_el_2o_escalon():
    # Lectura literal de DEC-349 punto 2: solo la 1.ª pausa cambia en la fase 1.
    primera = Pausa(HD, LUNES, None, 1, 8, 30, autorizada_en=_t(15, 9), autorizada_por="jesus")
    ahora = _t(16, 9)
    decision = revisar_bloqueo(_consultas(30, 8, ahora), [primera], ahora, 1, FASE1)
    assert (decision.escalon, decision.hasta) == (2, ahora + timedelta(hours=48))


def test_con_una_pausa_vigente_no_se_pausa_otra_vez():
    vigente_ = Pausa(HD, LUNES, None, 1, 8, 30)
    ahora = _t(15, 10)
    decision = revisar_bloqueo(_consultas(30, 30, ahora), [vigente_], ahora, 1, FASE1)
    assert (decision.pausar, decision.motivo) == (False, MotivoPausa.YA_EN_PAUSA)
    with pytest.raises(ValueError):
        decision.pausa(HD, ahora)


def test_la_pausa_se_suma_en_tiempo_real_con_el_cambio_de_horario():
    # 7 de marzo de 2027, 10:00 PST; el 14 de marzo empieza el horario de verano.
    sabado = datetime(2027, 3, 13, 10, 0, tzinfo=TIJ)
    decision = revisar_bloqueo(_consultas(30, 8, sabado), [], sabado, 2, FASE2)
    assert decision.hasta - sabado.astimezone(UTC) == timedelta(hours=24)
    assert decision.hasta.astimezone(TIJ).hour == 11  # 24 h reales: 11:00 PDT


# --- Autorizar -------------------------------------------------------------------------


def test_autorizar_reanuda_en_ese_instante_y_registra_quien():
    pausa = Pausa(HD, LUNES, None, 1, 8, 30)
    autorizada = autorizar(pausa, _t(15, 9), "jesus")
    assert autorizada.autorizada_por == "jesus"
    assert autorizada.reanudacion() == _t(15, 9)
    assert not autorizada.vigente(_t(15, 9))
    assert pausa.vigente(_t(15, 9))  # la original no cambia


def test_autorizar_antes_del_fin_adelanta_la_reanudacion():
    pausa = Pausa(HD, LUNES, LUNES + timedelta(hours=48), 2, 8, 30)
    autorizada = autorizar(pausa, _t(15, 9), "jesus")
    assert autorizada.reanudacion() == _t(15, 9)


def test_autorizar_una_pausa_ya_reanudada_no_la_cambia():
    pausa = Pausa(HD, LUNES, LUNES + timedelta(hours=24), 1, 8, 30)
    assert autorizar(pausa, _t(16, 9), "jesus") is pausa


@pytest.mark.parametrize("quien", ["", "  ", None])
def test_autorizar_necesita_quien(quien):
    with pytest.raises(ValueError):
        autorizar(Pausa(HD, LUNES, None, 1, 8, 30), _t(15, 9), quien)


# --- A4: reintentos --------------------------------------------------------------------


@pytest.mark.scenario("A4")
def test_a4_error_a_1_5_y_15_min_y_despues_fallido():
    fallos = [LUNES, LUNES + timedelta(minutes=1), LUNES + timedelta(minutes=6)]
    esperas = [1, 5, 15]
    for intento, (fallo, espera) in enumerate(zip(fallos, esperas, strict=True), start=1):
        siguiente = siguiente_intento(intento, Resultado.ERROR, fallo, FASE1)
        assert siguiente.estado is EstadoTrabajo.REINTENTO
        assert siguiente.cuando == fallo + timedelta(minutes=espera)
    ultimo = siguiente_intento(4, Resultado.ERROR, LUNES + timedelta(minutes=21), FASE1)
    assert (ultimo.estado, ultimo.cuando) == (EstadoTrabajo.FALLIDO, None)


@pytest.mark.scenario("A4")
def test_a4_bloqueada_no_se_reintenta():
    siguiente = siguiente_intento(1, Resultado.BLOQUEADA, LUNES, FASE1)
    assert (siguiente.estado, siguiente.cuando) == (EstadoTrabajo.FALLIDO, None)


def test_ok_termina_el_trabajo():
    assert siguiente_intento(2, Resultado.OK, LUNES, FASE1).estado is EstadoTrabajo.HECHO


@pytest.mark.parametrize("intentos", [0, -1, True, 1.0])
def test_intentos_invalidos(intentos):
    with pytest.raises(ValueError):
        siguiente_intento(intentos, Resultado.ERROR, LUNES, FASE1)


def test_los_reintentos_salen_de_la_configuracion():
    cfg = configuracion_v3(acquisition__retry_minutes=[2]).contenido.acquisition
    assert siguiente_intento(1, Resultado.ERROR, LUNES, cfg).cuando == LUNES + timedelta(minutes=2)
    assert siguiente_intento(2, Resultado.ERROR, LUNES, cfg).estado is EstadoTrabajo.FALLIDO


# --- A5: caché -------------------------------------------------------------------------


@pytest.mark.scenario("A5")
def test_a5_a_las_13_la_automatica_reutiliza_y_el_cliente_vuelve_a_consultar():
    diez, trece = _t(14, 10), _t(14, 13)
    assert vigente(diez, Proposito.AUTOMATICA, trece, FASE1) is True
    assert vigente(diez, Proposito.CLIENTE, trece, FASE1) is False


@pytest.mark.scenario("A5")
def test_a5_la_reconsulta_nunca_usa_cache():
    assert vigente(_t(14, 10), Proposito.RECONSULTA, _t(14, 10), FASE1) is False


@pytest.mark.scenario("A5")
def test_a5_limites_del_cache_6_h_y_1_h_exclusivos():
    diez = _t(14, 10)
    casi = timedelta(hours=6) - timedelta(microseconds=1)
    assert vigente(diez, Proposito.AUTOMATICA, diez + casi, FASE1)
    assert not vigente(diez, Proposito.AUTOMATICA, diez + timedelta(hours=6), FASE1)
    assert vigente(diez, Proposito.CLIENTE, diez + timedelta(minutes=59), FASE1)
    assert not vigente(diez, Proposito.CLIENTE, diez + timedelta(hours=1), FASE1)


def test_sin_consulta_previa_no_hay_cache():
    assert vigente(None, Proposito.AUTOMATICA, LUNES, FASE1) is False


def test_proposito_de_cada_tipo():
    assert proposito_de(TipoTrabajo.TRACK) is Proposito.AUTOMATICA
    assert proposito_de(TipoTrabajo.DISCOVER) is Proposito.AUTOMATICA
    assert proposito_de(TipoTrabajo.AMAZON) is Proposito.AUTOMATICA
    assert proposito_de(TipoTrabajo.REQUEST) is Proposito.CLIENTE
    assert proposito_de(TipoTrabajo.RECHECK) is Proposito.RECONSULTA


# --- Instantes con zona ----------------------------------------------------------------


def test_un_instante_sin_zona_se_rechaza():
    sin_zona = datetime(2026, 12, 14, 10)  # noqa: DTZ001
    with pytest.raises(TypeError):
        revisar_bloqueo([], [], sin_zona, 2, FASE2)
    with pytest.raises(TypeError):
        siguiente_intento(1, Resultado.ERROR, sin_zona, FASE1)
    with pytest.raises(TypeError):
        vigente(sin_zona, Proposito.AUTOMATICA, LUNES, FASE1)
    with pytest.raises(TypeError):
        contar_bloqueo([Consulta(sin_zona, Resultado.OK)], LUNES, FASE1)


def test_fase_invalida():
    with pytest.raises(ValueError):
        revisar_bloqueo([], [], LUNES, 3, FASE2)


# --- Planificador ----------------------------------------------------------------------


def _cfg(fase: int = 2, **cambios):
    """Home Depot y Amazon activos (con su revisión de términos)."""
    revisado = date(2026, 12, 1)
    base = {
        "acquisition__phase": fase,
        "retailers__homedepot__active": True,
        "retailers__homedepot__terms_reviewed_on": revisado,
        "retailers__amazon__active": True,
        "retailers__amazon__terms_reviewed_on": revisado,
    }
    return configuracion_v3(**(base | cambios)).contenido


def _trabajo(tipo, objetivo, estado=EstadoTrabajo.PENDIENTE, creado=LUNES, comercio=HD, **otros):
    return Trabajo(
        id=otros.pop("id", f"{tipo}-{objetivo}"),
        comercio=comercio,
        tipo=tipo,
        objetivo=objetivo,
        estado=estado,
        creado_en=creado,
        **otros,
    )


def _planificar(catalogo=None, trabajos=(), pausas=None, ahora=LUNES, cfg=None, hoy=None):
    return planificar(
        catalogo or Catalogo(),
        list(trabajos),
        pausas or {},
        ahora,
        cfg or _cfg(),
        consultas_hoy=hoy or {},
    )


def test_descubrimiento_una_vez_por_dia_y_categoria():
    nuevos = _planificar()
    assert [(n.comercio, n.tipo, n.objetivo) for n in nuevos] == [
        (HD, TipoTrabajo.DISCOVER, "tools"),
        (HD, TipoTrabajo.DISCOVER, "home_lighting"),
    ]
    hecho = _trabajo(TipoTrabajo.DISCOVER, "tools", EstadoTrabajo.HECHO, creado=_t(14, 0, 5))
    assert [n.objetivo for n in _planificar(trabajos=[hecho])] == ["home_lighting"]


def test_el_dia_del_descubrimiento_es_el_de_tijuana():
    # 07:30 UTC del 16 = 23:30 del 15 en Tijuana; 08:30 UTC = 00:30 del 16.
    ayer = _trabajo(
        TipoTrabajo.DISCOVER,
        "tools",
        EstadoTrabajo.HECHO,
        creado=datetime(2026, 12, 16, 7, 30, tzinfo=UTC),
    )
    ahora = datetime(2026, 12, 16, 8, 30, tzinfo=UTC)
    nuevos = _planificar(trabajos=[ayer], ahora=ahora)
    assert {n.objetivo for n in nuevos} == {"tools", "home_lighting"}
    mismo_dia = datetime(2026, 12, 16, 7, 45, tzinfo=UTC)
    assert {n.objetivo for n in _planificar(trabajos=[ayer], ahora=mismo_dia)} == {"home_lighting"}


def _pub(url: str, ultimo, sucursal=None) -> PublicacionSeguida:
    return PublicacionSeguida(HD, f"https://example.com/{url}", ultimo, sucursal)


def _tipo(nuevos, tipo):
    return [n for n in nuevos if n.tipo is tipo]


def test_seguimiento_a_las_24_h():
    catalogo = Catalogo(
        publicaciones=[
            _pub("a", LUNES - timedelta(hours=24)),
            _pub("b", LUNES - timedelta(hours=24) + timedelta(seconds=1)),
            _pub("c", None),
            _pub("d", LUNES - timedelta(hours=30), sucursal="hd-chula-vista"),
        ]
    )
    track = _tipo(_planificar(catalogo), TipoTrabajo.TRACK)
    assert [(n.objetivo, n.sucursal) for n in track] == [
        ("https://example.com/a", None),
        ("https://example.com/c", None),
        ("https://example.com/d", "hd-chula-vista"),
    ]


def test_seguimiento_nunca_con_cache_vigente():
    # Con un seguimiento de 1 h, el caché de 6 h manda.
    cfg = _cfg(acquisition__tracking__every_hours=1)
    catalogo = Catalogo(publicaciones=[_pub("a", LUNES - timedelta(hours=5))])
    assert _tipo(_planificar(catalogo, cfg=cfg), TipoTrabajo.TRACK) == []
    catalogo = Catalogo(publicaciones=[_pub("a", LUNES - timedelta(hours=6))])
    assert len(_tipo(_planificar(catalogo, cfg=cfg), TipoTrabajo.TRACK)) == 1


def test_tope_de_300_publicaciones_seguidas():
    catalogo = Catalogo(publicaciones=[_pub(str(i), None) for i in range(301)])
    track = _tipo(_planificar(catalogo), TipoTrabajo.TRACK)
    assert len(track) == 300
    assert track[-1].objetivo == "https://example.com/299"


def test_no_repite_un_trabajo_abierto():
    catalogo = Catalogo(publicaciones=[_pub("a", None), _pub("a", None)])
    abiertos = [
        _trabajo(TipoTrabajo.DISCOVER, "tools", EstadoTrabajo.TOMADO, creado=_t(13, 9)),
        _trabajo(TipoTrabajo.DISCOVER, "home_lighting", EstadoTrabajo.REINTENTO, creado=_t(13, 9)),
    ]
    nuevos = _planificar(catalogo, abiertos)
    assert [(n.tipo, n.objetivo) for n in nuevos] == [(TipoTrabajo.TRACK, "https://example.com/a")]
    pendiente = _trabajo(TipoTrabajo.TRACK, "https://example.com/a")
    assert _tipo(_planificar(catalogo, [pendiente]), TipoTrabajo.TRACK) == []
    fallido = _trabajo(TipoTrabajo.TRACK, "https://example.com/a", EstadoTrabajo.FALLIDO)
    assert len(_tipo(_planificar(catalogo, [fallido]), TipoTrabajo.TRACK)) == 1


def test_ficha_de_amazon_cada_6_h_por_producto_confirmado():
    catalogo = Catalogo(
        productos=[
            ProductoConfirmado("p1", LUNES - timedelta(hours=6)),
            ProductoConfirmado("p2", LUNES - timedelta(hours=5, minutes=59)),
            ProductoConfirmado("p3", None),
        ]
    )
    amazon = _tipo(_planificar(catalogo), TipoTrabajo.AMAZON)
    assert [(n.comercio, n.objetivo) for n in amazon] == [(AMZ, "p1"), (AMZ, "p3")]


def test_un_comercio_inactivo_no_recibe_trabajos():
    cfg = _cfg(retailers__amazon__active=False, retailers__homedepot__active=False)
    catalogo = Catalogo(publicaciones=[_pub("a", None)], productos=[ProductoConfirmado("p", None)])
    assert _planificar(catalogo, cfg=cfg) == []


def test_un_comercio_en_pausa_no_recibe_trabajos():
    pausas = {HD: [Pausa(HD, LUNES - timedelta(hours=1), None, 1, 8, 30)]}
    catalogo = Catalogo(publicaciones=[_pub("a", None)], productos=[ProductoConfirmado("p", None)])
    nuevos = _planificar(catalogo, pausas=pausas)
    assert [(n.comercio, n.tipo) for n in nuevos] == [(AMZ, TipoTrabajo.AMAZON)]


def test_los_nuevos_salen_por_prioridad():
    catalogo = Catalogo(publicaciones=[_pub("a", None)], productos=[ProductoConfirmado("p", None)])
    tipos = [n.tipo for n in _planificar(catalogo)]
    assert tipos == [
        TipoTrabajo.TRACK,
        TipoTrabajo.AMAZON,
        TipoTrabajo.DISCOVER,
        TipoTrabajo.DISCOVER,
    ]


def test_prioridad_request_recheck_track_discover():
    assert (
        PRIORIDAD[TipoTrabajo.REQUEST]
        > PRIORIDAD[TipoTrabajo.RECHECK]
        > PRIORIDAD[TipoTrabajo.TRACK]
        > PRIORIDAD[TipoTrabajo.DISCOVER]
    )
    assert PRIORIDAD[TipoTrabajo.AMAZON] == PRIORIDAD[TipoTrabajo.TRACK]


# --- Fase 1: horario y tope diario ----------------------------------------------------


@pytest.mark.parametrize(
    ("hora", "minuto", "dentro"),
    [(7, 59, False), (8, 0, True), (21, 59, True), (22, 0, False), (23, 30, False)],
)
def test_en_fase_1_nada_fuera_del_horario(hora, minuto, dentro):
    cfg = _cfg(fase=1)
    ahora = _t(14, hora, minuto)
    assert dentro_de_horario(ahora, cfg) is dentro
    assert bool(_planificar(ahora=ahora, cfg=cfg)) is dentro


def test_el_horario_es_el_de_tijuana_aunque_ahora_venga_en_utc():
    cfg = _cfg(fase=1)
    assert dentro_de_horario(datetime(2026, 12, 14, 16, 0, tzinfo=UTC), cfg)  # 08:00 PST
    assert not dentro_de_horario(datetime(2026, 12, 14, 15, 59, tzinfo=UTC), cfg)


def test_en_fase_2_no_hay_horario_ni_tope():
    cfg = _cfg(fase=2)
    assert dentro_de_horario(_t(14, 3), cfg)
    assert puede_consultar(HD, {}, {HD: 10_000}, _t(14, 3), cfg)


def test_en_fase_1_nada_pasado_el_tope_diario():
    cfg = _cfg(fase=1)
    catalogo = Catalogo(publicaciones=[_pub("a", None)], productos=[ProductoConfirmado("p", None)])
    nuevos = _planificar(catalogo, cfg=cfg, hoy={HD: 300, AMZ: 299})
    assert [(n.comercio, n.tipo) for n in nuevos] == [(AMZ, TipoTrabajo.AMAZON)]
    assert puede_consultar(HD, {}, {HD: 299}, LUNES, cfg)
    assert not puede_consultar(HD, {}, {HD: 300}, LUNES, cfg)


def test_consultas_del_dia_por_dia_de_tijuana():
    cfg = _cfg(fase=1)
    consultas = [
        Consulta(_t(14, 0, 0), Resultado.OK),
        Consulta(_t(14, 23, 59), Resultado.BLOQUEADA),
        Consulta(_t(13, 23, 59), Resultado.OK),
        Consulta(_t(15, 0, 0), Resultado.ERROR),
    ]
    assert consultas_del_dia(consultas, _t(14, 23, 59), cfg) == 2
    assert consultas_del_dia(consultas, _t(14, 12), cfg) == 1  # no cuenta lo posterior


def test_sin_acquisition_el_planificador_no_corre():
    cfg = configuracion_v3().contenido.model_copy(update={"acquisition": None})
    with pytest.raises(ValueError):
        planificar(Catalogo(), [], {}, LUNES, cfg, consultas_hoy={})


# --- Elegir el trabajo que se entrega --------------------------------------------------


def test_elegir_por_prioridad_request_recheck_track_discover():
    cfg = _cfg()
    trabajos = [
        _trabajo(TipoTrabajo.DISCOVER, "tools", creado=_t(14, 1)),
        _trabajo(TipoTrabajo.TRACK, "u", creado=_t(14, 2)),
        _trabajo(TipoTrabajo.RECHECK, "r", creado=_t(14, 3)),
        _trabajo(TipoTrabajo.REQUEST, "q", creado=_t(14, 4)),
    ]
    orden = []
    while trabajos:
        elegido = elegir(trabajos, {}, {}, LUNES, cfg)
        orden.append(elegido.tipo)
        trabajos.remove(elegido)
    assert orden == [
        TipoTrabajo.REQUEST,
        TipoTrabajo.RECHECK,
        TipoTrabajo.TRACK,
        TipoTrabajo.DISCOVER,
    ]


def test_elegir_a_igual_prioridad_el_que_espera_desde_antes():
    cfg = _cfg()
    trabajos = [
        _trabajo(TipoTrabajo.TRACK, "b", creado=_t(14, 2), id="b"),
        _trabajo(TipoTrabajo.TRACK, "a", creado=_t(14, 1), id="a"),
        _trabajo(
            TipoTrabajo.TRACK,
            "c",
            EstadoTrabajo.REINTENTO,
            creado=_t(13, 1),
            id="c",
            siguiente_intento_en=_t(14, 3),
        ),
    ]
    assert elegir(trabajos, {}, {}, LUNES, cfg).id == "a"


def test_elegir_no_toma_un_reintento_antes_de_su_hora_ni_tomados_ni_cerrados():
    cfg = _cfg()
    reintento = _trabajo(
        TipoTrabajo.REQUEST,
        "q",
        EstadoTrabajo.REINTENTO,
        siguiente_intento_en=LUNES + timedelta(minutes=1),
    )
    otros = [
        _trabajo(TipoTrabajo.REQUEST, "t", EstadoTrabajo.TOMADO, id="t"),
        _trabajo(TipoTrabajo.REQUEST, "h", EstadoTrabajo.HECHO, id="h"),
        _trabajo(TipoTrabajo.REQUEST, "f", EstadoTrabajo.FALLIDO, id="f"),
    ]
    assert elegir([reintento, *otros], {}, {}, LUNES, cfg) is None
    assert elegir([reintento], {}, {}, LUNES + timedelta(minutes=1), cfg) is reintento


def test_elegir_respeta_pausa_comercio_activo_horario_y_tope():
    trabajo = _trabajo(TipoTrabajo.REQUEST, "q")
    pausas = {HD: [Pausa(HD, LUNES - timedelta(hours=1), None, 1, 8, 30)]}
    assert elegir([trabajo], pausas, {}, LUNES, _cfg()) is None
    assert elegir([trabajo], {}, {}, LUNES, _cfg(retailers__homedepot__active=False)) is None
    assert elegir([trabajo], {}, {}, _t(14, 7), _cfg(fase=1)) is None
    assert elegir([trabajo], {}, {HD: 300}, LUNES, _cfg(fase=1)) is None
    assert elegir([trabajo], {}, {HD: 299}, LUNES, _cfg(fase=1)) is trabajo


def test_elegir_de_un_comercio():
    cfg = _cfg()
    hd = _trabajo(TipoTrabajo.REQUEST, "q", id="hd")
    amz = _trabajo(TipoTrabajo.AMAZON, "p", comercio=AMZ, id="amz")
    assert elegir([hd, amz], {}, {}, LUNES, cfg, comercio=AMZ) is amz
    assert elegir([hd, amz], {}, {}, LUNES, cfg, comercio="walmart") is None


def test_un_comercio_desconocido_no_recibe_trabajos():
    assert not puede_consultar("otro", {}, {}, LUNES, _cfg())


# --- Pureza (design.md §2: sin reloj, I/O ni red) --------------------------------------

PAQUETE = Path(__file__).resolve().parents[1] / "src" / "oip" / "adquisicion"
_PROHIBIDOS = {
    "sqlalchemy", "fastapi", "urllib", "http", "socket", "ssl", "requests", "httpx",
    "random", "time", "os", "subprocess", "asyncio", "pathlib", "io",
}  # fmt: skip


@pytest.mark.parametrize("archivo", sorted(PAQUETE.glob("*.py")), ids=lambda p: p.name)
def test_las_reglas_son_puras(archivo):
    arbol = ast.parse(archivo.read_text(encoding="utf-8"))
    importados = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            importados |= {a.name.split(".")[0] for a in nodo.names}
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            importados.add(nodo.module.split(".")[0])
        elif isinstance(nodo, ast.Attribute):
            assert nodo.attr not in {"now", "today", "utcnow", "open"}, archivo.name
        elif isinstance(nodo, ast.Name):
            assert nodo.id != "open", archivo.name
    # servicio.py (CMP-66, T65) es el borde con el repositorio: puede leer URL con
    # urllib.parse (sin red); sigue sin reloj, sin sqlalchemy y sin fastapi (design.md §2).
    permitidos = {"urllib"} if archivo.name == "servicio.py" else set()
    if permitidos:
        assert "urllib.parse" in archivo.read_text(encoding="utf-8")
        assert not re.search(r"urllib\.(request|error)", archivo.read_text(encoding="utf-8"))
    prohibidos = importados & (_PROHIBIDOS - permitidos)
    assert not prohibidos, (archivo.name, prohibidos)
