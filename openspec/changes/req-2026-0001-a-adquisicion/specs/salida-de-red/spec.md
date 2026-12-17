# Spec Delta

## Purpose

Salida de red de la parte A de REQ-2026-0001 v2.11 (§3.1 punto 7, §10; RN-010 v3 §4.5; DEC-348): quién consulta comercios y desde dónde, en la fase 1 (máquina de Jesús) y en la fase 2 (VPS).

## ADDED Requirements

### Requirement: Solo el Worker autorizado consulta comercios
Solo el **Worker** SHALL consultar comercios. En la **fase 1** MUST correr en la máquina autorizada de Jesús (DEC-348) y en la **fase 2** en el VPS con su dirección autorizada (RN-010 v3 §4.5). Antes de cada trabajo el Worker MUST verificar que la fase configurada y la máquina (fase 1) o la dirección pública (fase 2) son las autorizadas; si no, MUST NOT consultar y MUST avisar (fail-closed). El Core MUST NOT tener spiders ni clientes HTTP hacia comercios (DEC-173; gate `scripts/check-egress.sh`) y su salida en Rocky MUST seguir denegada salvo los destinos permitidos (DEC-122). Si el Worker no está, MUST NOT haber consultas de respaldo desde otro lugar. Claude y los agentes MUST NOT consultar comercios (DEC-194). **Excepción de la fase 1 (DEC-355):** la tarea de Claude in Chrome que Jesús programa en su navegador, en la máquina autorizada, MAY descubrir ofertas de Home Depot y entregarlas a la página local del Worker, que MUST verificar su identidad antes de aceptar; el seguimiento por SerpApi MUST salir solo del Worker. Son **pruebas de host**: las hace Jesús con el runbook y deja la evidencia en el PR (DEC-210).

#### Scenario: A6 (a) — Desde el Core o desde Claude
- **GIVEN** el Core en Rocky (o una sesión de Claude) intenta consultar homedepot.com
- **WHEN** sale la conexión
- **THEN** se bloquea y se registra
- **AND** la misma prueba con datos guardados funciona

#### Scenario: A6 (b) — Worker fuera de lo autorizado
- **GIVEN** el Worker en una máquina no autorizada, o con una fase distinta de la configurada (en la fase 2, una dirección distinta de la autorizada)
- **WHEN** arranca un trabajo
- **THEN** no consulta y avisa

#### Scenario: A6 (c) — Worker caído
- **GIVEN** el Worker apagado o sin túnel hacia el Core
- **WHEN** el planificador tiene trabajos pendientes
- **THEN** no se consulta ningún comercio y se avisa; nunca hay respaldo desde Rocky
