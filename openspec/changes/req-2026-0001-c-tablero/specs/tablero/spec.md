# Spec Delta

## Purpose

Tablero de solo lectura de la parte C de REQ-2026-0001 (§3.3 punto 5): la forma en que Jesús, el PO y el dueño leen las evaluaciones de la parte B, cómo se calcularon y qué queda por revisar, con exportación a CSV. El tablero no decide ni recalcula reglas: muestra el registro de evaluación (REQ §7).

## ADDED Requirements

### Requirement: Tablero de evaluaciones y exportación
El sistema SHALL mostrar las evaluaciones vigentes de la parte B en un tablero de solo lectura con filtros por resultado, nivel, canal, comercio, calidad del precio, motivo y fechas (REQ §3.3 punto 5, DEC-024). Los resultados MUST ordenarse por la precedencia de niveles de RN-009 v2 §4.3 (Comprar ya, Muy recomendable, Recomendable, Vigilar) y, dentro de cada nivel, por rendimiento mensual de mayor a menor (RN-005 v2). El nivel que se muestra MUST ser el del aviso: el más alto entre los canales con nivel, aunque el canal elegido sea otro (§13 S-33, que prevalece sobre RN-018 v1 §4). Cada evaluación MUST mostrar los dos canales con sus números (Amazon y venta local: margen ajustado, rendimiento, unidades, ganancia total, nivel o motivo de cierre) y el canal elegido (RN-018 v1). La cola de `REVISION_MANUAL` MUST mostrarse aparte, sin aviso, con su `nivel_calculado` como dato informativo y su motivo (RN-009 v2 §4.1; §13 S-30). Las evaluaciones `SOLO_REFERENCIA` MUST mostrarse marcadas como solo referencia, sin nivel (RN-003 v2). Una oportunidad que perdió el nivel con aviso al reevaluarse MUST verse como "ya no recomendado" (REQ §3.2.5; DEC-224). La calidad del precio MUST mostrarse con el nombre de RN-012 v1. La exportación a CSV MUST traer las mismas filas, en el mismo orden, que el tablero con los filtros activos, con todas las columnas de la lista; la pantalla Oportunidades muestra las columnas de la maqueta aprobada (DEC-356). Los montos se muestran en USD con 2 decimales y los porcentajes con 1 decimal, sin volver a redondear lo que guardó el motor (DEC-060, DEC-207). Los bloques "oportunidades en espera", "aviso no entregado" y "ya no disponible" llegan con el cambio que produce su dato; este cambio no los muestra.

#### Scenario: C12 — Tablero y exportación
- **GIVEN** las evaluaciones de B1, B2, B5 y B7 guardadas por la parte B:
  - B1: `NIVEL_ASIGNADO`, **Muy recomendable, Amazon**; rendimiento Amazon 116.1%, ganancia total $134.19; local Muy recomendable, rendimiento 160.9%, total $100.58
  - B2: `NIVEL_ASIGNADO`, **Vigilar, venta local**; rendimiento local 25.2%, total $42.96; Amazon sin nivel (rendimiento 16.5%)
  - B5: `REVISION_MANUAL`, motivo `COINCIDENCIA NO CONFIRMADA`, `nivel_calculado` = Muy recomendable (Amazon), métricas de B1
  - B7: `SOLO_REFERENCIA`, descuento real 20.0%, sin nivel
- **WHEN** Jesús filtra el tablero por resultado `NIVEL_ASIGNADO` y exporta a CSV con ese filtro
- **THEN** el filtro `NIVEL_ASIGNADO` muestra B1 y B2, con B1 (Muy recomendable) antes que B2 (Vigilar)
- **AND** la cola de revisión muestra B5 con su `nivel_calculado` (Muy recomendable, Amazon)
- **AND** B7 aparece como solo referencia
- **AND** el CSV trae las mismas filas, en el mismo orden, que el tablero con ese filtro, con todas las columnas de la lista (DEC-356)
