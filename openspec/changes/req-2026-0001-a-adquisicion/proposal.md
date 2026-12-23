# Proposal

- **Issue:** #2
- **Requerimiento:** REQ-2026-0001 **v2.11** (la v2.10 con §3.1 punto 7, §10 y A6 ajustados a la fase 1 en casa, DEC-348; sin reinspección, como la v2.10)
- **Parte:** A — Adquisición: descubrimiento y seguimiento. **Primer cambio** de la parte A (DEC-347): **Home Depot** (en línea y por sucursal) y la **ficha de Amazon**. Los demás comercios del Inc. 1 entran después como configuración y spiders nuevos sobre el mismo motor.
- **Título:** Detectar, evaluar y avisar oportunidades de reventa y buscar artículos para clientes — parte A, adquisición (Home Depot y Amazon)

## Why

Las partes B y C ya evalúan, avisan y muestran, pero sus datos llegan por archivo y envejecen en horas: "sin la adquisición (parte A), no hay datos" (REQ §1). Este cambio trae el primer flujo real de punta a punta: OIP recorre las liquidaciones de Home Depot, sigue los precios para formar el historial propio, lee la ficha de Amazon como referencia de precio y demanda, y cada observación nueva dispara la evaluación de la parte B (REQ §3.1 punto 10), con la consulta responsable de RN-010.

## What Changes

- **Repo nuevo `oip-worker`** (DEC-173, DEC-349 punto 8) con Scrapy + Playwright: spiders de descubrimiento y seguimiento de Home Depot, spider de la ficha de Amazon, limitador por comercio, detector de bloqueo y bandeja de salida.
- **PoC-A ligera** como primera tarea del Worker (DEC-044, DEC-349 punto 9): mide la tasa de bloqueo por escalón (`http`, `browser`) 7 días y deja las páginas de muestra para los fixtures.
- **Core:** cola de trabajos en PostgreSQL con planificador (descubrimiento, seguimiento cada 24 h, prioridad del cliente), caché de 6 h / 1 h, reintentos 1-5-15 min, bitácora de consultas, pausa por bloqueo escalonada y su aviso 🛑, y el servicio `oip-ingesta`, que entrega cada resultado al cargador de la parte B (un solo camino de entrada).
- **Fase 1 en casa** (DEC-348): el Worker corre en la PC de Jesús y consulta con la IP de casa, con controles extra (DEC-349 punto 2); entrega a Rocky por el túnel SSH. **Fase 2:** el mismo Worker en el VPS por WireGuard, sin cambiar el Core.
- **Re-consulta de la parte C:** `ReConsultaSinParteA` se reemplaza por la consulta real, con prioridad y sin caché.
- **Esquema mixto para Home Depot (DEC-355, 2026-12-16):** la PoC-A dio 403 tras la primera página, así que en la fase 1 el descubrimiento lo hace una tarea de Claude in Chrome en el navegador de Jesús, que entrega un JSON de formato fijo (CTR-35) a una página local del Worker, y el seguimiento por ID lo trae el Worker desde SerpApi (plan Free). La consulta directa del Worker a Home Depot queda en espera. Tareas nuevas T77 (Core) y T78 (piloto de 7 días); T69 cambia. Documentos: RN-010 v4, arquitectura v2.5, CTR-24 (sin romper la v1), CTR-35.
- **Documentos:** REQ v2.11, RN-010 v3 (§4.5, §11), arquitectura v2.3 (§3.4, §3.6, ADR-017, ADR-024) y `CLAUDE.md` §2.1, por DEC-348.

### Alcance

Copiado del REQ §2 y §3.1, sin ampliarlo, solo lo de este cambio.

**Incluye**
- **A:** descubrimiento con filtro previo, seguimiento de precio para el historial propio, ficha de Amazon y todos los controles de RN-010, para **Home Depot y Amazon** (DEC-347).
- Disparo de la parte B por cada observación de un origen de compra y reevaluación cuando cambia una referencia (REQ §3.1 punto 10; §3.2.5, ya construida).
- Parámetros configurables sin cambiar código (§6 "Comercios", "RN-010"). Todos los valores numéricos son **iniciales** (DEC-155).

**No incluye**
- Walmart, Target, Best Buy, GameStop y Nintendo Store: cambios posteriores sobre el mismo motor (DEC-347).
- La parte D (búsqueda por artículo): este cambio deja la **prioridad del cliente** en la cola (RN-010 §4.3.1), sin la búsqueda.
- Otras APIs de pago (SerpApi entra solo con su plan gratuito; subir de plan es decisión de Jesús, DEC-355; Keepa entra para la ficha de Amazon, DEC-359, y contratarla es de Jesús), CAPTCHA con terceros, sesiones con cuentas personales, stealth (REQ §2; RN-010 §4.4).
- El modo túnel de DEC-120 y Puppeteer (DEC-043, DEC-349 puntos 9 y 11 de la v1).
- Que Claude o el Core consulten comercios (DEC-173, DEC-194). La única excepción es la tarea de Claude in Chrome que Jesús programa en su navegador (DEC-355).

### Reglas de negocio que aplican

| RN | Versión | Uso en este cambio |
|---|---|---|
| RN-003 Descuento real y descuentos falsos | v2 | Filtro previo (A7) |
| RN-004 Demanda en Amazon | v2 | Datos de la ficha (A10) |
| RN-007 Confianza de la disponibilidad | v2 | Estado de la disponibilidad en la observación (A8) |
| RN-010 Consulta responsable | **v4** (DEC-355; v3 por DEC-348) | Límites, caché, reintentos, pausas, salida de red, prioridad (A1 a A6) |
| RN-013 Identificación y datos de la observación | v1 | Identificación y los 8 datos (A8, A9) |
| RN-014 Condición y valor de usados | v1 | Captura de particular sin estado (A11) |

**Supuestos del REQ que usa este cambio (§13):** S-13 (estado desconocido), S-19 (qué es un bloqueo), S-20 (los 7 días cuentan desde la reanudación).

## Capabilities

Cuatro capacidades, **18 escenarios**: A1, A2 (a) a (c), A3, A4, A5, A6 (a) a (c), A7, A8, A9 (a) y (b), A10 (tres) y A11.

### New Capabilities

- `consulta-responsable`: ritmo, pausas por bloqueo, reintentos, caché y prioridad (A1, A2 a, b, c, A3, A4, A5; 7 escenarios).
- `salida-de-red`: quién y desde dónde consulta, por fase (A6 a, b, c; 3 escenarios, pruebas de host).
- `adquisicion-home-depot`: descubrimiento con filtro previo, seguimiento, observación e identificación (A7, A8, A9 a, b, A11; 5 escenarios).
- `ficha-de-amazon`: lectura, historial y borrado de la ficha (A10; 3 escenarios).

### Modified Capabilities

Ninguna en `openspec/specs/`.

## Impact

- Repo nuevo `oip-worker` (privado). En el Core: `oip.adquisicion` (cola, planificador, pausas, caché, bitácora), `oip-ingesta` (FastAPI, ya en las dependencias) y un tipo de aviso nuevo en `oip.avisos`.
- Configuración: `schemaVersion` "3" con `acquisition` (fase, comercios, límites, caché, reintentos, pausas, tope diario, horario, categorías) y `retailers` ampliado (PAR-02).
- Base de datos: MIG-0009 (trabajos, bitácora de consultas, pausas, recibos de ingesta del Worker; rol `oip_ingesta`).
- Despliegue: en Rocky, un contenedor más (`oip-ingesta`, solo `127.0.0.1`) y un secreto (`oip_ingesta_token`). En la PC de Jesús, el Worker en un `.venv` (fase 1).

## Requisitos no funcionales

| # | Requisito | Sección del REQ | Escenario |
|---|---|---|---|
| RNF-1 | Solo el Worker consulta comercios: en la fase 1 desde la máquina autorizada de Jesús, en la fase 2 desde el VPS; nunca Claude ni el Core (gate estático `scripts/check-egress.sh`) | §10 (v2.11) | A6 (prueba de host) |
| RNF-2 | Consulta responsable: ≤ 6 por minuto y 1 a la vez por comercio, robots.txt, stealth apagado, sin CAPTCHA | §10; RN-010 | A1 |
| RNF-3 | Parámetros de §6 ("Comercios", "RN-010") configurables sin desplegar código, con versión | §12 | Sin escenario |
| RNF-4 | Secretos (token de ingesta) como `podman secret` o archivo fuera del repo con permisos 600 en la PC; nunca en código, logs ni registros | §10 | Sin escenario |
| RNF-5 | Datos personales (R-20): el Worker no guarda cookies, sesiones ni datos de cuentas | §10 | Sin escenario |
| RNF-6 | Montos como texto decimal en el contrato; `Decimal` en el Core | §10 | A8, A10 |
| RNF-7 | Pruebas automatizadas de A1 a A11 salvo A6 (prueba de host) | §12 | Todos |
| RNF-8 | Stack sin cambios: Python, PostgreSQL + TimescaleDB, Rocky + Podman (Core) | §10 | Sin escenario |

## Riesgos

- **R-A1 (aceptado por Jesús, DEC-348):** en la fase 1 Home Depot y Amazon ven la IP de casa y pueden bloquearla. Mitigación: la primera pausa por bloqueo detiene el comercio hasta que Jesús autorice, tope diario y horario.
- **R-A2:** las condiciones de uso de Amazon prohíben la extracción automatizada (R-09). Jesús revisa los términos antes de activar Amazon (RN-010 §4.4).
- **R-A3:** si robots.txt prohíbe las páginas necesarias, ese comercio no se activa sin una excepción G5.
- **R-A4:** las páginas cambian; la PoC-A y las pruebas con páginas guardadas lo detectan, y la bitácora muestra los errores de extracción.

## Preguntas

Ninguna abierta: las resuelven DEC-347 a DEC-349.
