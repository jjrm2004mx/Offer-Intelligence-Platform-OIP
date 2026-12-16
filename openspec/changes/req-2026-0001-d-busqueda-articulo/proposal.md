# Proposal

- **Issue:** #2
- **Requerimiento:** REQ-2026-0001 **v2.12** (la v2.11 con §3.4 punto 1 sin "notas", DEC-231, y una fila nueva en §11 para el comercio sin adquisición, DEC-350; sin reinspección, como la v2.10 y la v2.11)
- **Parte:** D — Búsqueda por artículo (servicio a clientes; F2 de la arquitectura). **Primer cambio** de la parte D (DEC-350): el motor completo de RN-011 y la búsqueda real en los comercios que ya trae la parte A (**Home Depot** y la **ficha de Amazon**). Los demás comercios del Inc. 1 entran solos cuando la parte A los agregue.
- **Título:** Detectar, evaluar y avisar oportunidades de reventa y buscar artículos para clientes — parte D, búsqueda por artículo (Home Depot y Amazon)

## Why

Sin la búsqueda por artículo "no existe el servicio a clientes" (REQ §1; DEC-110, DEC-111). La parte B ya guarda la solicitud (`client_request`) y la parte A trae el motor de adquisición con la prioridad del cliente en la cola (RN-010 v3 §4.3.1), pero nada convierte una solicitud en una lista de alternativas. Este cambio cierra el flujo F2: Jesús captura la solicitud, OIP busca con datos de 1 hora o menos, ordena las opciones según RN-011 y deja el resultado en el tablero y en Telegram para que Jesús responda al cliente en menos de 1 hora.

## What Changes

- **Core, motor puro de opciones** (`oip.busqueda`): grupos "opciones disponibles" y "otras opciones", orden por precio total, desempates, recomendada, ahorro, varias piezas, modalidad con viaje y entrega aparte, impuesto estimado y calidad del precio (RN-012 eje 1, reutilizando la parte B).
- **Core, servicio de búsqueda:** cada `client_request` cargado crea una búsqueda; usa la caché de 1 h y pide lo demás a la parte A como trabajos `REQUEST`, junta los resultados, cierra la búsqueda o la marca parcial a la hora, y avisa (🔎 lista, 🛑 si pasa la hora).
- **Worker (`oip-worker`):** trabajo `REQUEST` de Home Depot (buscador por GTIN o modelo, fichas candidatas, en línea y hasta 5 tiendas de Zonas 1 y 2) y la ficha de Amazon con prioridad de cliente.
- **Tablero:** página **Solicitudes** (lista y detalle), exportación CSV y `GET /api/v1/solicitudes` de solo lectura.
- **Datos y configuración:** MIG-0010 (`client_search`, `client_search_option`), `schemaVersion` "4" con `client_search` (PAR-18).
- **Documentos:** REQ v2.12 (§3.4 punto 1, §11) y la guía de estilo §10.1 (🔎), por DEC-351.

### Alcance

Copiado del REQ §2 y §3.4, sin ampliarlo, solo lo de este cambio.

**Incluye**
- **D:** captura de la solicitud (ya construida en la parte B), búsqueda, ordenamiento, modalidades del servicio y registro (RN-011), §3.4 puntos 1 a 6.
- Búsqueda real en **Home Depot** (en línea y por sucursal) y la **ficha de Amazon** (botón de compra), con la consulta responsable de RN-010 v3 (DEC-350).
- Parámetros configurables sin cambiar código (§6). Todos los valores numéricos son **iniciales** (DEC-155).

**No incluye**
- Walmart, Target, Best Buy, GameStop y Nintendo Store como consulta real: salen "no consultado (sin adquisición)" hasta que la parte A los agregue (DEC-350). El motor ya los ordena si hay datos (D1 se prueba con datos sintéticos de Walmart).
- **Sugerencias** de ofertas relacionadas (DEC-139; REQ §2, RN-011 D-012).
- Que el cliente pida directo (WhatsApp) y la búsqueda por necesidad automática (DEC-112, DEC-152).
- Compra automática, el cobro del servicio (RN-011 · P4) y notas de texto libre en la solicitud (DEC-231).
- Que Claude o el Core consulten comercios (DEC-173, DEC-194, DEC-348).

### Reglas de negocio que aplican

| RN | Versión | Uso en este cambio |
|---|---|---|
| RN-011 Búsqueda por artículo | v2 | Todo el cambio, salvo sugerencias (D1 a D8) |
| RN-007 Confianza de la disponibilidad | v2 | Disponible en línea y confianza en tienda (D1, D2, D3) |
| RN-008 Costo de traslado | v2 | Zonas 1 y 2; viaje y entrega aparte (D1) |
| RN-010 Consulta responsable | v3 | 1 h de antigüedad, prioridad del cliente, pausas (D7) |
| RN-012 Calidad del precio | v1 | Eje 1 en cada opción (D1) |
| RN-013 Identificación | v1 | Mismo artículo confirmado o solo por nombre (D4) |
| RN-014 Condición | v1 | Estados aceptados por el cliente |
| RN-015 Riesgo de compra | v1 | Vendedor externo (D6) |

**Supuestos del REQ que usa este cambio (§13):** S-25 (impuesto estimado por código postal o 7.75%; "disponible confirmada" = confianza Alta en línea y en recoger en tienda).

## Capabilities

Dos capacidades, **9 escenarios**: D1 a D7, D8 (a) y D8 (b).

### New Capabilities

- `busqueda-por-articulo`: de la solicitud a los datos: disparo, caché de 1 h, trabajos con prioridad, comercios en pausa o sin adquisición, tiempo de respuesta y registro (D7, D8 a, D8 b; 3 escenarios).
- `opciones-por-articulo`: la lista de RN-011: grupos, orden, desempates, motivos, varias piezas, ahorro, modalidad, costos aparte y calidad del precio (D1 a D6; 6 escenarios).

### Modified Capabilities

Ninguna en `openspec/specs/`.

## Impact

- Core: `oip.busqueda` (motor y servicio), `oip.persistencia.busqueda`, extensiones de `oip.entradas.cargador` (disparo), `oip.adquisicion` (trabajo `REQUEST` con `query`), `oip.avisos` (🔎 y 🛑), `oip.web` (Solicitudes) y `oip.cli`.
- Worker: `oip_worker/spiders/homedepot.py` y `amazon.py` (modo búsqueda de cliente). CTR-24 sube a v1.1 (campo `query` en el trabajo, compatible).
- Configuración: `schemaVersion` "4" con `client_search`.
- Base de datos: MIG-0010.
- Despliegue: sin contenedores nuevos; `oip-web`, `oip-ingesta` y `oip-avisos` se actualizan.

## Requisitos no funcionales

| # | Requisito | Sección del REQ | Escenario |
|---|---|---|---|
| RNF-1 | Respuesta objetivo **1 hora**, máximo el mismo día; si no se cumple, aviso y parcial disponible | §12; §3.4 punto 6 | D8 (b) |
| RNF-2 | Datos de 1 hora o menos; lo demás se consulta otra vez con prioridad y los mismos límites de RN-010 | §3.4 punto 2; RN-010 v3 | D7 |
| RNF-3 | Clientes solo por alias, sin datos personales ni notas; el alias nunca en logs ni avisos (R-20) | §10 | Sin escenario |
| RNF-4 | Solo el Worker consulta comercios; el Core sigue sin spiders (gate `scripts/check-egress.sh`) | §10 (v2.11) | Sin escenario (lo cubre A6) |
| RNF-5 | Montos con `Decimal` y `ROUND_HALF_UP`; impuesto, viaje y entrega redondeados una vez; porcentajes sin redondear y mostrados con 1 decimal | §5, §10 | D1, D5 |
| RNF-6 | Parámetros de RN-011 configurables sin desplegar código, con versión | §6, §12 | Sin escenario |
| RNF-7 | Solicitud y resultado consultables y exportables como las evaluaciones | §3.4 punto 6; §7 | Sin escenario |
| RNF-8 | Pruebas automatizadas de D1 a D8 | §12 | Todos |

## Riesgos

- **R-D1:** en la fase 1, el horario del Worker (08:00-22:00) y el tope diario pueden impedir la hora de respuesta: se avisa (D8 b) y no se rompen los límites (DEC-351 10).
- **R-D2:** el buscador de Home Depot puede devolver muchos resultados parecidos: se abren como máximo 3 fichas por modelo y lo que no coincide por GTIN o modelo va a "otras opciones".
- **R-D3:** con un solo comercio de compra real, la lista suele traer pocas opciones al principio; mejora con cada comercio nuevo de la parte A, sin cambiar el motor.

## Preguntas

Ninguna abierta: las resuelven DEC-350 y DEC-351.
