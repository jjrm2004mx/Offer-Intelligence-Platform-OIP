# Spec Delta

## Purpose

Avisos por Telegram de la parte C de REQ-2026-0001 (§3.3 punto 4; RN-009 v2 §4.3 y §4.4): qué se avisa, cuándo, con qué nivel, cómo se agrupan, cuándo no se repite y qué pasa si Telegram falla.

## ADDED Requirements

### Requirement: Avisos inmediatos, resumen, agrupación y reintentos
El sistema SHALL avisar por Telegram las oportunidades con nivel según el **nivel del aviso**: el más alto entre los canales con nivel, aunque el canal elegido sea otro (§13 S-33, que prevalece sobre RN-018 v1 §4 y RN-009 v2 §3; DEC-219, DEC-221); el cuerpo MUST mostrar por separado el canal con mejor ganancia total y el canal con mejor nivel. Comprar ya y Muy recomendable MUST avisarse de inmediato, con el primer intento de envío en 5 min o menos desde la evaluación salvo que se acumule (REQ §12); Recomendable MUST salir en el resumen de las 8:00 y las 18:00 (America/Tijuana); Vigilar MUST quedar solo en el tablero (RN-009 v2 §4.3). Una oportunidad de tienda física o de recoger en tienda MUST avisarse solo si su viaje se recomienda (REQ §3.3 puntos 1 y 2; §13 S-17). Una oportunidad reevaluada que pierde el nivel con aviso MUST salir como "ya no recomendado" en el resumen, sin aviso inmediato; una en Vigilar no se anuncia (REQ §3.2.5). La misma oferta en varias sucursales de una cadena MUST ir en **un** aviso, con las sucursales ordenadas por cercanía a la garita y su confianza (RN-009 v2 §4.4). La misma oferta MUST NOT avisarse de nuevo en 24 h, salvo que suba de nivel o su precio baje 5% o más (RN-009 v2 §4.4). La agrupación MUST seguir §13 S-29: ventana móvil de 60 min contada por la hora de envío, con el límite de 60 min exclusivo ((t − 60 min, t]); un aviso aparta su lugar desde que se decide y durante sus reintentos; si se entrega cuenta por la hora real de entrega; si no se entrega tras los reintentos libera su lugar; el aviso agrupado cuenta como uno y aparta y libera su lugar igual que uno individual; las decisiones se toman de una en una, en el orden de evaluación; con 10 en la ventana el nuevo se acumula y los acumulados salen en **un** aviso agrupado en el instante en que la cuenta baja de 10. El resumen MUST NOT contar en la ventana. Un envío que falla MUST reintentarse a 1, 5 y 15 min desde el primer intento (§13 S-32), igual en avisos individuales y agrupados; si el de los 15 min falla, el aviso MUST quedar **no entregado**, visible en el tablero, y liberar su lugar. Sin dato de retiros del mercado, el aviso MUST decir "revisar retiros antes de comprar" (§13 S-16). El bot MUST enviar solo al `chat_id` permitido de Jesús (REQ §10; DEC-211) y el token MUST ser un `podman secret`. Horarios del resumen, ventana sin repetir, porcentaje de baja, tamaño y duración de la ventana de agrupación y reintentos MUST ser configurables y versionados (REQ §6 "Avisos").

#### Scenario: C5 — No repetir
- **GIVEN** B1 avisada a las 10:00
- **WHEN** se evalúa de nuevo a las 14:00 igual, y a las 16:00 con el precio bajando de $29 a $27 (6.9%)
- **THEN** a las 14:00 no se avisa
- **AND** a las 16:00 se vuelve a avisar

#### Scenario: C6 — Un aviso por cadena
- **GIVEN** la sierra de B1 también en Home Depot National City
- **WHEN** se avisa
- **THEN** sale **un** aviso con las dos sucursales, ordenadas por cercanía a la garita, con su confianza

#### Scenario: C7 — Resumen y agrupación
- **GIVEN** B4 (Recomendable) evaluada a las 11:00; 14 oportunidades inmediatas, sin otros avisos en la hora anterior: O1 a O12 evaluadas a las 10:00, 10:04 … 10:44 (una cada 4 min), O13 a las 11:04 y O14 a las 11:05
- **AND** cada aviso individual se envía 2 min después de su evaluación; un aviso agrupado se envía en el instante en que se libera
- **WHEN** se deciden y envían los avisos
- **THEN** B4 sale en el resumen de las 18:00 (el resumen no cuenta en la ventana)
- **AND** O1 a O10 salen solas, enviadas a las 10:02, 10:06 … 10:38 (2 min ≤ 5 min); al decidir O10 (10:36) la ventana tiene 9 envíos
- **AND** O11 (10:40) y O12 (10:44) encuentran 10 envíos (10:02 a 10:38) y se acumulan
- **AND** a las 11:01 la ventana (10:01, 11:01] todavía tiene 10; a las **11:02** el envío de las 10:02 queda en el límite y ya no cuenta → 9 → sale **un** aviso agrupado con O11 y O12 a las 11:02 y la ventana vuelve a 10
- **AND** O13 (11:04) encuentra en la ventana (10:04, 11:04] 9 individuales (10:06 a 10:38) + el agrupado de las 11:02 = 10 y se acumula; O14 (11:05) igual
- **AND** a las **11:06** deja de contar el envío de las 10:06 → 9 → sale un segundo aviso agrupado con O13 y O14
- **AND** si el agrupado no contara, O13 (11:04) vería 9 y saldría sola a las 11:06; O14 (11:05) encontraría a O13 apartada (9 + 1 = 10), se acumularía y saldría en un agrupado a las 11:06; la prueba distingue los dos casos

#### Scenario: C11 — Falla de Telegram
- **GIVEN** un aviso inmediato y Telegram no responde
- **WHEN** el primer intento es a las 10:00
- **THEN** se reintenta a las 10:01, 10:05 y 10:15 (1, 5 y 15 min desde el primer intento, S-32)
- **AND** si sigue fallando, a las 10:15 queda visible en el tablero como **"aviso no entregado"** y libera su lugar en la ventana de agrupación (S-29, C15)

#### Scenario: C15 — Ráfaga
- **GIVEN** la ventana vacía y 12 oportunidades inmediatas R1 a R12 evaluadas a las 10:00, en ese orden; cada aviso individual se envía a las 10:02
- **WHEN** se deciden y envían los avisos
- **THEN** R1 a R10 apartan su lugar al decidirse (cuenta 1 a 10) y salen solas a las 10:02
- **AND** R11 y R12 encuentran 10 lugares ocupados, aunque nada se haya enviado todavía, y se acumulan
- **AND** a las 11:01 la ventana (10:01, 11:01] tiene 10; a las **11:02** los 10 envíos de las 10:02 quedan en el límite y dejan de contar → 0 → sale **un** aviso agrupado con R11 y R12
- **AND** con la regla anterior (solo enviados), las 12 habrían visto cuenta 0 y salido solas

#### Scenario: C15 (b) — R3 no entregado
- **GIVEN** C15, y el primer intento de R3 (10:02) y sus reintentos de las 10:03, 10:07 y 10:17 fallan (S-32)
- **WHEN** se deciden y envían los avisos
- **THEN** a las **10:17** R3 queda no entregado y libera su lugar → cuenta 9 → en ese instante sale el agrupado con R11 y R12 → cuenta 10
- **AND** una R13 evaluada a las 10:30 encuentra 10 (los 9 envíos de las 10:02 + el agrupado) y se acumula
- **AND** a las **11:02** dejan de contar los 9 envíos de las 10:02 y sale un agrupado con R13

#### Scenario: C15 (c) — R3 entregado en un reintento
- **GIVEN** C15, y R3 se entrega en el reintento de las 10:07
- **WHEN** se deciden y envían los avisos
- **THEN** R3 cuenta por las **10:07** (hora real de entrega)
- **AND** a las 11:01 la ventana tiene 10; a las **11:02** dejan de contar los 9 envíos de las 10:02 → cuenta 1 → sale el agrupado con R11 y R12
- **AND** a las 11:05 la ventana tiene 2 (R3 y el agrupado); a las **11:07** deja de contar R3

#### Scenario: C15 (d) — Agrupado no entregado
- **GIVEN** C15 (b), y el agrupado de las 10:17 tampoco se entrega (reintentos 10:18, 10:22 y 10:32)
- **WHEN** se deciden y envían los avisos
- **THEN** el agrupado mantiene su lugar durante los reintentos, así que R13 (10:30) se acumula
- **AND** a las **10:32** el agrupado queda no entregado y libera su lugar → cuenta 9 → sale un agrupado con R13
- **AND** R11 y R12 quedan en el tablero como **"aviso no entregado"** (C11)
