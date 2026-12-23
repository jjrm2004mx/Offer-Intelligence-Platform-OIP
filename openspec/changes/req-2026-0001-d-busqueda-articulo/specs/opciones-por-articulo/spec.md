# Spec Delta

## Purpose

La lista de alternativas de la parte D de REQ-2026-0001 (§3.4 puntos 3 a 5; RN-011 v2 §4.1 a §4.7): grupos, orden, desempates, motivos, varias piezas, ahorro, modalidad con costos aparte y calidad del precio.

## ADDED Requirements

### Requirement: Opciones disponibles y recomendada
La búsqueda SHALL poner en **opciones disponibles** solo las que son el mismo artículo confirmado (RN-013 v1), vendidas por el comercio, en un estado que el cliente acepta (RN-014 v1) y disponibles: en línea y recoger en tienda, **disponible confirmada**; tienda física, confianza **Alta o Media** (RN-011 v2 §4.1; RN-007 v2). MUST ordenarlas por **precio total = precio + envío** del pedido completo; el impuesto MUST mostrarse y MUST NOT ordenar. La primera MUST ser la **recomendada**. Desempates: menor envío → mayor confianza → consultada más recientemente; "disponible confirmada" en línea y en recoger en tienda cuenta como confianza Alta (§13 S-25). El precio de Amazon MUST ser el del botón de compra (RN-011 v2 §4.2). MUST mostrarse el **ahorro** de la recomendada frente a la siguiente disponible (§4.7). Sin ninguna disponible MUST decir "sin opciones disponibles" con el aviso "repetir la búsqueda más tarde".

#### Scenario: D1 — Nintendo Switch
- **GIVEN** una solicitud de 1 pieza, solo nuevo, con estos datos (mismo código, vendidos por el comercio, sin historial suficiente): Walmart Chula Vista $299.00 "en existencia" hace 40 min (Media); Walmart en línea $329.00 disponible confirmada; Amazon (botón de compra) $339.99 disponible confirmada; Walmart National City $289.00 "existencia limitada" hace 3 h (Baja); Home Depot no lo vende
- **WHEN** se arma la lista
- **THEN** disponibles: 1. Walmart Chula Vista $299.00 (recomendada), modalidad "Jesús compra y entrega"; 2. Walmart en línea $329.00; 3. Amazon $339.99
- **AND** otras: Walmart National City $289.00, confianza Baja; Home Depot: "sin resultado"
- **AND** ahorro $30.00; aparte, viaje $55.00 + entrega $9.50 = $64.50, sin cambiar el orden
- **AND** calidad con comercio = cadena (EXT-032): Chula Vista Precio competitivo (299 ≤ 339.99 × 1.02 = 346.79, Amazon); Walmart en línea Precio competitivo (329 ≤ 346.79); Amazon Precio normal (339.99 > 299 × 1.02 = 304.98, Walmart Chula Vista); National City Precio competitivo (289 ≤ 346.79); sin historial, ninguna pasa de Precio competitivo

#### Scenario: D2 — Nada disponible
- **GIVEN** solo una opción con "existencia limitada" hace 3 h
- **WHEN** se arma la lista
- **THEN** dice "sin opciones disponibles" y el aviso "repetir la búsqueda más tarde"

#### Scenario: D3 — Empate
- **GIVEN** Walmart en línea $329.00 (hace 10 min) y Amazon $329.00 (hace 40 min), envío $0, los dos disponible confirmada
- **WHEN** se arma la lista
- **THEN** la recomendada es Walmart en línea (más reciente)

### Requirement: Otras opciones con su motivo
La búsqueda SHALL poner en **otras opciones**, ordenadas por precio total y cada una con su motivo, las que no cumplen el grupo de disponibles: no disponible; confianza Baja o sin dato; **vendedor externo** (RN-015 v1; DEC-135); **identificada solo por nombre**, marcada "verificar que sea el mismo modelo" (RN-013 v1); "puede requerir cuenta especial"; "requiere membresía"; "solo N piezas"; estado que el cliente no acepta (RN-011 v2 §4.3). Una opción de otras MUST NOT ser la recomendada aunque sea más barata. Si ningún artículo es el modelo escrito (por ejemplo, se escribió un nombre), lo que dio el buscador MUST quedar en otras opciones sin confirmar y el resultado MUST pedir que Jesús elija el artículo (DEC-366). Cada comercio sin opciones MUST mostrar por qué: "sin resultado", "no consultado (en pausa)", "no consultado (sin adquisición)" o "no consultado (tope diario)".

#### Scenario: D4 — Solo por nombre
- **GIVEN** "Consola Switch OLED blanca" sin código ni modelo a $310.00, disponible
- **WHEN** se arma la lista
- **THEN** va a otras opciones, "verificar que sea el mismo modelo"

#### Scenario: D6 — Vendedor externo
- **GIVEN** un vendedor externo en Walmart en línea a $279.00
- **WHEN** se arma la lista
- **THEN** va a otras opciones, "vendedor externo", y no es la recomendada

### Requirement: Varias piezas
Con más de una pieza, la búsqueda SHALL comparar el **total del pedido con envío** (RN-011 v2 §4.4). Una opción sin suficientes piezas MUST ir aparte, marcada "solo N piezas". MAY juntar piezas en **máximo 2 comercios** como opción adicional, solo si ahorra **10% o más** frente a la mejor opción en un solo comercio; el porcentaje MUST compararse sin redondear y mostrarse con 1 decimal.

#### Scenario: D5 — Varias piezas
- **GIVEN** el cliente pide 3: A tiene 3 a $100; B tiene 2 a $85; C tiene 1 a $95; envío $0
- **WHEN** se arma la lista
- **THEN** la recomendada es A ($300)
- **AND** la opción adicional B + C ($265, ahorro 11.7%)
- **AND** B solo va aparte, "solo 2 piezas"

### Requirement: Datos de cada opción, modalidad y costos aparte
Cada opción SHALL mostrar comercio y sucursal, vendedor, estado, precio, envío, total, impuesto estimado (tasa del código postal capturado o, si falta, 7.75%; §13 S-25), disponibilidad, confianza, calidad del precio (RN-012 v1, eje 1, con comercio = cadena; EXT-032), hace cuánto se consultó y el enlace (RN-011 v2 §4.3). La modalidad que sugiere la recomendada (en línea → "solo enlace"; tienda física o recoger en tienda → "Jesús compra y entrega") MUST mostrarse junto a la capturada (RN-011 v2 §4.5). En "Jesús compra y entrega", el viaje (RN-008 v2) y la entrega MUST mostrarse **aparte** y MUST NOT cambiar el orden (DEC-168). Impuesto, viaje y entrega son montos redondeados a centavos una sola vez (REQ §5).

#### Scenario: D1 — Costos aparte
- **GIVEN** la recomendada de D1 es Walmart Chula Vista (tienda física, Zona 1)
- **WHEN** se muestran los costos de "Jesús compra y entrega"
- **THEN** viaje $55.00 + entrega $9.50 = $64.50 aparte
- **AND** el orden de las opciones no cambia
