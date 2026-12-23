# Spec Delta

## Purpose

Ficha de Amazon de la parte A de REQ-2026-0001 (§3.1 punto 3; RN-004 v2): referencia de precio y de demanda, no origen de compra.

## ADDED Requirements

### Requirement: Observación de la ficha de Amazon
Para cada producto del catálogo con identificación **confirmada** el sistema SHALL consultar su ficha de Amazon, buscada por código de barras o por marca + modelo (DEC-349 punto 13), y guardar precio del botón de compra (si hay oferta nueva hoy; si no, `null`), vendedores de nuevo, ranking en la categoría principal y en la subcategoría, número de reseñas y "N+ comprados el mes pasado" tomando N (REQ §3.1 punto 3; RN-004 v2), en `amazonListing` del contrato de ingesta 3.1. Los enteros MUST ir como enteros JSON sin parte decimal (DEC-248). La observación de la ficha MUST NOT evaluarse como oferta; si cambia una referencia de precio, MUST reevaluar las oportunidades abiertas del producto (REQ §3.1 punto 10; §3.2.5). Si la ficha no aparece, MUST NOT guardarse observación de Amazon. La ficha SHALL salir de la API de Keepa, llamada solo por el Worker (DEC-359); la hora de la observación MUST ser la del dato de Keepa, no la de la consulta.

#### Scenario: A10 — Ficha de Amazon
- **GIVEN** la ficha muestra "300+ comprados el mes pasado", 9 vendedores de nuevo y ranking 8,500
- **WHEN** el Worker la lee y el Core la ingiere
- **THEN** se guardan 300, 9 y 8,500 como observación de Amazon

### Requirement: Historial de Amazon por Keepa
La primera lectura de un producto SHALL traer el historial de `acquisition.amazon.source.history_days` días, con una observación por día calendario de `general.timezone`, que cuenta como historial propio (DEC-359; RN-002 v3). El sistema SHALL poder borrar todos los datos de Keepa conservando las evaluaciones ya hechas.

#### Scenario: A10 — Primera lectura con historial
- **GIVEN** un producto confirmado que nunca se leyó por Keepa
- **WHEN** el Worker lee su ficha y el Core la ingiere
- **THEN** quedan guardadas la ficha de hoy y una observación por cada día anterior con dato, y el precio habitual se calcula con ellas

#### Scenario: A10 — Borrado al cancelar Keepa
- **GIVEN** un producto con observaciones de Keepa y de Home Depot ya evaluado
- **WHEN** Jesús corre `oip keepa borrar --confirmar`
- **THEN** no queda ninguna observación de Keepa, las de Home Depot siguen y la evaluación se conserva
