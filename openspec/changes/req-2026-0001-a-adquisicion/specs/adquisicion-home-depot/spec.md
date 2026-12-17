# Spec Delta

## Purpose

Descubrimiento, seguimiento, observación e identificación de la parte A de REQ-2026-0001 (§3.1 puntos 1, 2, 4, 5, 8 a 10) para Home Depot (DEC-347). La lógica del Core es la misma para cualquier comercio: los escenarios con datos de Walmart (A8) se prueban con su observación sintética.

## ADDED Requirements

### Requirement: Descubrimiento con filtro previo
Por cada comercio activo SHALL recorrerse las páginas de ofertas y liquidaciones de las **categorías acordadas** (DEC-153; en Home Depot, `tools` y `home_lighting`, DEC-349 punto 12) y solo investigarse la ficha de una oferta si pasa el **filtro previo** (RN-003 v2): descuento anunciado ≥ 40%, marca de la lista de marcas reconocidas de su categoría (§13 S-04) y categoría acordada. El filtro MUST NOT calificar la oferta. Umbral, listas y categorías MUST salir de la configuración versionada. **En Home Depot en la fase 1 (DEC-355)** las páginas las recorre la tarea de Claude in Chrome de Jesús y las entrega al Worker con el formato fijo de CTR-35; el **Core** MUST aplicar el filtro previo a lo descubierto y la "ficha" MUST ser el seguimiento por ID con SerpApi. Lo descubierto en categorías sin `category` de OIP MUST guardarse sin evaluarse.

#### Scenario: A7 — Filtro previo
- **GIVEN** en la página de liquidación de Home Depot el taladro (anunciado 60.3%, marca de la lista) y otro producto anunciado al 30%
- **WHEN** se aplica el filtro previo (en la fase 1, el Core al recibir el descubrimiento, DEC-355)
- **THEN** se investiga la ficha del taladro y no la del otro

### Requirement: Observación completa y disparo de la evaluación
Cada consulta correcta SHALL producir una observación del contrato de ingesta 3.1 con los 8 datos de RN-013 v1 §4.2 (identificación, precio y tachado, vendedor, disponibilidad con su estado de RN-007 v2, envío, MSRP, estado del producto, fecha y hora) y si es liquidación (REQ §3.1 punto 5). En línea, "en existencia" con botón de agregar al carrito MUST ser `in_stock_confirmed` y sin botón `unconfirmed` (RN-007 v2 §4.2). Una observación de SerpApi (DEC-355) no trae botón de carrito: por tienda MUST ser `in_stock` con la cantidad si hay existencia, `out_of_stock` si es 0 y `unconfirmed` sin dato. Una consulta **bloqueada** MUST NOT generar observación y MUST registrarse en la bitácora. La ingesta MUST pasar por el cargador de la parte B (validación, identificación, idempotencia) y cada observación nueva de un origen de compra MUST disparar su evaluación (REQ §3.1 punto 10).

#### Scenario: A8 — Observación completa
- **GIVEN** la ficha de Walmart en línea del perfume de B4: "en existencia" y botón de agregar al carrito
- **WHEN** se ingiere la observación
- **THEN** se guarda con los 8 datos y estado **disponible confirmada**
- **AND** sin botón de carrito queda **no confirmada**

### Requirement: Identificación del producto
El Core SHALL identificar el producto (RN-013 v1): código de barras con dígito verificador válido, o modelo + marca con el mismo contenido → **confirmada**; solo nombre → `COINCIDENCIA NO CONFIRMADA`. Un código con dígito verificador inválido MUST ignorarse. Un mismo código con contenido distinto MUST tratarse como productos distintos y avisarse.

#### Scenario: A9 (a) — Código inválido
- **GIVEN** una observación con código de dígito verificador inválido y modelo + marca
- **WHEN** se identifica
- **THEN** se ignora el código y se confirma por modelo + marca

#### Scenario: A9 (b) — Mismo código, contenido distinto
- **GIVEN** dos observaciones con el mismo código y contenido distinto (kit contra herramienta sola)
- **WHEN** se identifican
- **THEN** son productos distintos y se avisa

### Requirement: Captura de particular
La captura manual de Jesús (REQ §3.1 punto 8) SHALL seguir entrando por la carga por archivo de la parte B; una publicación de particular sin estado MUST guardarse como `used` hasta la inspección (§13 S-13; RN-014 v1) y MUST disparar su evaluación.

#### Scenario: A11 — Captura de particular
- **GIVEN** Jesús captura la publicación de B18 sin estado
- **WHEN** se carga
- **THEN** se guarda como "usado" hasta la inspección
- **AND** dispara la evaluación B18
