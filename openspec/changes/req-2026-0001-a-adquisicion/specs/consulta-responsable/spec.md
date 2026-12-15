# Spec Delta

## Purpose

Consulta responsable de la parte A de REQ-2026-0001 (§3.1 punto 6; RN-010 v3): límites por comercio, pausas por bloqueo escalonadas, reintentos, caché y prioridad del cliente.

## ADDED Requirements

### Requirement: Ritmo de consulta por comercio
El Worker SHALL hacer como máximo **6 consultas por minuto** a un mismo comercio, **una a la vez**, con una pausa aleatoria de **10 a 15 s** entre consultas al mismo comercio; comercios distintos MAY consultarse en paralelo (RN-010 v3 §4.1). Los tiempos de espera de respuesta MUST ser 30 s (página normal) y 60 s (con navegador). Los reintentos MUST contar como consultas (§13 S-19). En la **fase 1** (DEC-348) MUST respetarse además un tope diario de consultas por comercio y el horario configurado (DEC-349 punto 2). Todos los valores MUST ser configurables y versionados (REQ §6 "RN-010").

#### Scenario: A1 — Ritmo de consulta
- **GIVEN** 300 productos de Home Depot
- **WHEN** el Worker los consulta
- **THEN** nunca hay más de 6 consultas por minuto al mismo comercio, una a la vez
- **AND** el recorrido tarda al menos 50 min, unos 62.5 min con pausas de 10 a 15 s

### Requirement: Pausa por bloqueo escalonada
El Core SHALL pausar un comercio cuando en la última hora haya **al menos 10 consultas** y **más del 20%** bloqueadas, y MUST avisar por Telegram (🛑) cada pausa (RN-010 v3 §4.3). Una consulta es **bloqueada** si devuelve una página de verificación, acceso negado o "demasiadas consultas"; una consulta bloqueada MUST NOT reintentarse y un error temporal MUST NOT contar como bloqueo (§13 S-19). Las pausas MUST escalar: 1.ª de **24 h**, 2.ª de **48 h** si vuelve a bloquear dentro de **7 días desde la reanudación** (§13 S-20), y a la 3.ª el comercio queda pausado **hasta que Jesús lo autorice**. En la **fase 1**, con la IP de casa, la **1.ª pausa** MUST quedar hasta que Jesús autorice (DEC-349 punto 2). Con menos de 10 consultas en la hora no se pausa.

#### Scenario: A2 (a) — Pausa por bloqueo
- **GIVEN** en la última hora 30 consultas a Walmart con 8 bloqueadas, en la fase 2
- **WHEN** el Core revisa la tasa de bloqueo
- **THEN** 8 ÷ 30 = 26.7% > 20% y Walmart se pausa 24 h
- **AND** se avisa por Telegram

#### Scenario: A2 (b) — Bajo el umbral
- **GIVEN** en la última hora 30 consultas con 5 bloqueadas
- **WHEN** el Core revisa la tasa de bloqueo
- **THEN** 5 ÷ 30 = 16.7% y el comercio sigue

#### Scenario: A2 (c) — Pocas consultas
- **GIVEN** en la última hora 4 consultas con 2 bloqueadas
- **WHEN** el Core revisa la tasa de bloqueo
- **THEN** son menos de 10 consultas y el comercio sigue

#### Scenario: A3 — Pausas escalonadas
- **GIVEN** la 1.ª pausa el lunes, un nuevo bloqueo el jueves y otro el domingo, en la fase 2
- **WHEN** el Core aplica las pausas
- **THEN** la 1.ª dura 24 h; la 2.ª, 48 h (dentro de 7 días desde la reanudación); a la 3.ª el comercio queda pausado hasta que Jesús lo autorice
- **AND** en la fase 1 la pausa del lunes ya queda hasta que Jesús lo autorice

### Requirement: Reintentos ante error temporal
Ante un error temporal (el comercio no responde en el tiempo de espera o responde con error del servidor) el Core SHALL reintentar hasta 3 veces a los **1, 5 y 15 min**; si sigue fallando, MUST registrarlo en la bitácora y pasar a lo siguiente. Un error temporal MUST NOT contar como consulta bloqueada (RN-010 v3 §4.3; §13 S-19).

#### Scenario: A4 — Error temporal
- **GIVEN** el comercio no responde en 30 s
- **WHEN** el Core maneja el resultado
- **THEN** reintenta a 1, 5 y 15 min; si sigue fallando, lo registra y pasa a lo siguiente
- **AND** no cuenta como bloqueada

### Requirement: Caché y prioridad del cliente
El Core SHALL reutilizar el precio y la disponibilidad de una publicación durante **6 h** en la búsqueda automatizada y solo **1 h** para una solicitud de cliente; la re-consulta antes de salir a una tienda MUST NOT usar caché (RN-010 v3 §4.2). El seguimiento MUST volver a consultar cada publicación una vez cada **24 h**, nunca antes de que venza el caché (REQ §3.1 punto 2). Un trabajo de cliente o de re-consulta MUST pasar antes que la búsqueda automatizada del mismo comercio, con los mismos límites (RN-010 v3 §4.3.1).

#### Scenario: A5 — Caché
- **GIVEN** el precio del taladro consultado a las 10:00
- **WHEN** a las 13:00 se necesita otra vez
- **THEN** la búsqueda automatizada lo reutiliza
- **AND** una solicitud de cliente a las 13:00 lo vuelve a consultar
