# Spec Delta

## Purpose

Ficha de Amazon de la parte A de REQ-2026-0001 (§3.1 punto 3; RN-004 v2): referencia de precio y de demanda, no origen de compra.

## ADDED Requirements

### Requirement: Observación de la ficha de Amazon
Para cada producto del catálogo con identificación **confirmada** el sistema SHALL consultar su ficha de Amazon, buscada por código de barras o por marca + modelo (DEC-349 punto 13), y guardar precio del botón de compra (si hay oferta nueva hoy; si no, `null`), vendedores de nuevo, ranking en la categoría principal y en la subcategoría, número de reseñas y "N+ comprados el mes pasado" tomando N (REQ §3.1 punto 3; RN-004 v2), en `amazonListing` del contrato de ingesta 3.1. Los enteros MUST ir como enteros JSON sin parte decimal (DEC-248). La observación de la ficha MUST NOT evaluarse como oferta; si cambia una referencia de precio, MUST reevaluar las oportunidades abiertas del producto (REQ §3.1 punto 10; §3.2.5). Si la ficha no aparece, MUST NOT guardarse observación de Amazon.

#### Scenario: A10 — Ficha de Amazon
- **GIVEN** la ficha muestra "300+ comprados el mes pasado", 9 vendedores de nuevo y ranking 8,500
- **WHEN** el Worker la lee y el Core la ingiere
- **THEN** se guardan 300, 9 y 8,500 como observación de Amazon
