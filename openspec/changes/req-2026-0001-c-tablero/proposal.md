# Proposal

- **Issue:** #2
- **Requerimiento:** REQ-2026-0001 v2.10 (inspección v12 del 2026-12-06, `APROBADO` → `CONTINUAR`, #3). La v2.10 solo cambia B3, B15, B29, §6 y §10 (particulares); la parte C es idéntica a la v2.9
- **Parte:** C — Viajes, avisos y tablero. **Primer cambio de dos** (DEC-335): este cambio trae el **tablero y la API de solo lectura**; el segundo (`req-2026-0001-c-avisos-viajes`) trae viajes, avisos, registros de Jesús y los bloques del tablero que dependen de ellos.
- **Título:** Detectar, evaluar y avisar oportunidades de reventa y buscar artículos para clientes — parte C, tablero y API

## Why

Sin la parte C, lo que evalúa la parte B solo se ve en la base o en la demo de Metabase (REQ §1: "sin avisos, las ofertas fuertes se pierden en horas"). El tablero es la forma en que Jesús, el PO y el dueño leen las ofertas y cómo se evaluaron; la API de solo lectura da lo mismo a cualquier otro cliente (REQ §3.3 puntos 5 y 7, §7; DEC-218). Va primero dentro de C porque con los datos por archivo lo que hoy da valor es **ver y entender** lo evaluado; los avisos y los viajes ganan valor cuando la parte A traiga datos frescos (`docs/diseno/preguntas-para-jesus.md`, pregunta 5).

## What Changes

- **Tablero de solo lectura** (REQ §3.3 punto 5): evaluaciones con filtros por resultado, nivel, canal, comercio, calidad del precio, motivo y fechas; dentro de cada nivel, orden por rendimiento mensual; los dos canales con sus números; la cola de `REVISION_MANUAL` con su `nivel_calculado`; `SOLO_REFERENCIA`; "ya no recomendado"; exportación a CSV con los mismos filtros. Reemplaza a Metabase como tablero de la parte C, que queda de puente hasta que este cambio esté en `main` (DEC-336). Pantallas con HTMX y plantillas Jinja2 (DEC-337).
- **API de solo lectura** (REQ §3.3 punto 7, §7; DEC-218): da lo mismo que el tablero, con los mismos filtros, más el reporte de carga y las observaciones que ya guardó la parte B (§7: "para todo lo anterior").
- **Acceso protegido** (REQ §10, C13): tablero y API solo por la VPN del servidor de Jesús, con autenticación; los accesos denegados se registran.
- **Lectura sin tocar el motor:** la UI no decide ni recalcula reglas; muestra el registro de evaluación de la parte B (REQ §7).

### Alcance

Copiado del REQ §2, sin ampliarlo, solo lo de este cambio.

**Incluye**
- **C:** tablero y la API de solo lectura (§7).
- Parámetros configurables sin cambiar código (§6). Todos los valores numéricos son **iniciales** (DEC-155).

**No incluye**
- Del REQ §2 punto C, van al **segundo cambio** de la parte C: viajes y rutas (RN-008), llamada y re-consulta antes de salir (RN-007, RN-010), avisos por Telegram y registro de visitas y de resultados reales.
- Del tablero (REQ §3.3 punto 5), los bloques que dependen de datos que este cambio no produce: **oportunidades en espera** (viajes, segundo cambio), **"aviso no entregado"** (avisos, segundo cambio) y **"ya no disponible"** (pista de datos de la parte A, RN-009 §11). El tablero deja su lugar listo; cada bloque entra con el cambio que produce su dato.
- Las partes **A**, **B** y **D** del REQ: son otros cambios (DEC-081, DEC-082).
- Escritura desde la UI (seguimiento, capturas, notas): las capturas de Jesús siguen por archivo en el Inc. 1 (DEC-200).
- Cualquier consulta a comercios (DEC-041, DEC-173): "Ver en el comercio" es un enlace que abre Jesús en su navegador.

### Reglas de negocio que aplican

Las versiones que cita el REQ v2.10 §4 (sin cambios desde la v2.9). El tablero no calcula reglas: las muestra.

| RN | Versión | Uso en este cambio |
|---|---|---|
| RN-003 Descuento real y descuentos falsos | v2 | `SOLO_REFERENCIA` (descuento real de 20% a menos de 25%) solo en el tablero |
| RN-005 Rentabilidad ajustada, por canal | v2 | Orden por rendimiento mensual dentro de cada nivel |
| RN-009 Niveles de oportunidad y avisos | v2 | Precedencia y niveles; revisión manual en el tablero, sin aviso, con su nivel calculado (§4.1); orden (§4.3) |
| RN-012 Calidad del precio | v1 | Filtro y eje 1 (calidad del precio) |
| RN-018 Selección del mejor canal | v1 | Los dos canales con sus números y el canal elegido |

**Supuestos del REQ que usa este cambio (§13):** S-30 (el nivel en un canal por revisar es `nivel_calculado` informativo) y S-33 (el nivel que se muestra es el del aviso: el más alto entre los canales con nivel).

## Capabilities

Dos capacidades, **4 escenarios**: C12 y C13 (a) a (c).

### New Capabilities

- `tablero`: tablero de evaluaciones con filtros, orden, cola de revisión manual, solo referencia, "ya no recomendado" y exportación a CSV (C12; 1 escenario).
- `api-y-acceso`: API de solo lectura con lo mismo que el tablero, solo por la VPN y con autenticación; accesos denegados registrados (C13 a, b, c; 3 escenarios).

### Modified Capabilities

Ninguna: `openspec/specs/` está vacío (la parte B todavía no se archiva).

## Impact

- Código nuevo en el Core: la capa de lectura, el servidor web y las pantallas (los fija `design.md`). La parte B no cambia su comportamiento; la consulta de "evaluación vigente" se generaliza en `oip.persistencia` sin cambiar TAB-12.
- Dependencias nuevas de Python: `fastapi`, `uvicorn` y `jinja2` sin extras; `httpx` solo en `[dev]`; la prueba que fija las dependencias se actualiza en el primer PR web (DEC-338).
- Despliegue: un contenedor web más en el servidor de Jesús, en `127.0.0.1` (DEC-178) y en la dirección de la VPN WireGuard, que es la única puerta (DEC-339), y un rol de base de datos de solo lectura (DEC-180).
- No consulta comercios (DEC-082, DEC-173, DEC-194). Los datos de prueba son sintéticos.

## Requisitos no funcionales

Los de la parte C que aplican a este cambio (REQ §10 y §12).

| # | Requisito | Sección del REQ | Escenario |
|---|---|---|---|
| RNF-1 | El tablero y la API solo se alcanzan por la **VPN** del servidor de Jesús (WireGuard, DEC-339), con autenticación (usuario para el tablero, token para la API); sin exposición pública; los accesos denegados se registran | §10; arquitectura §9.2 | C13 (a), (b), (c) — **prueba de host** |
| RNF-2 | **La IP de casa nunca consulta comercios** (DEC-041); el gate automático es estático: `scripts/check-egress.sh` (DEC-173) | §10 | Sin escenario (gate estático) |
| RNF-3 | Secretos (credenciales del tablero, token de la API, contraseña del rol de lectura) como `podman secret`; nunca en el código, los logs ni los registros | §10 | Sin escenario |
| RNF-4 | **Datos personales:** clientes solo por alias; de un particular, solo la publicación (plataforma, enlace, ciudad, precio, estado), sin descripción, nombre ni teléfono | §10 | Sin escenario |
| RNF-5 | Todo en **USD**; montos con 2 decimales y porcentajes con 1 decimal al mostrar (DEC-060, DEC-207); la UI solo da formato, no redondea de nuevo | §10 | C12 (cifras del CSV) |
| RNF-6 | Stack sin cambios: Python/FastAPI, PostgreSQL + TimescaleDB, Rocky Linux + Podman (DEC-020, DEC-021, DEC-025, DEC-118) | §10 | Sin escenario |
| RNF-7 | Pruebas automatizadas de los escenarios de este cambio, **salvo C13**, que es prueba de host: la hace Jesús con el runbook y deja la evidencia en el PR (EXT-016, DEC-210) | §12 | C12; C13 por runbook |
| RNF-8 | Parámetros del tablero y la API (zona horaria, límites de página, rutas permitidas) en la configuración versionada o en el despliegue, no fijos en el código | §12 | Sin escenario |

## Dependencias y riesgos

**Dependencias**
- La parte B en `main` (H1 a H12 cerrados): el registro de evaluación (TAB-10, TAB-11), TAB-12 y el reporte de carga (TAB-02) son la fuente del tablero.
- Arquitectura **v2.2**: §9.1 (Metabase en el Inc. 1, UI propia en el Inc. 2) y §9.2 (VPN y autenticación). DEC-336 adelanta la UI propia a este cambio sin nueva versión de la arquitectura.
- Guía de estilo v1.0 (DEC-184 a DEC-190) y su v1.1 con los códigos que hoy no cubre (DEC-342).
- VPN del servidor de Jesús (WireGuard, DEC-178) para la prueba de host C13.

**Riesgos**
- **R-C1:** el REQ v2.10 nombra a Metabase como tablero (§3.3 punto 5, §6, §8 y §10). Con DEC-336, el REQ se actualiza después, solo si hace falta.
- **R-C2:** recalcular el desglose de costos al leer (DEC-340) repite una suma del motor fuera de él; se mitiga mostrándolo solo si cuadra con los totales guardados.
- **R-C3:** la consulta de la evaluación vigente con cualquier resultado (no solo oportunidades) necesitará índice con el volumen de la parte A.
- **R-C4:** primera superficie de red del Core: lleva revisión independiente de seguridad.

## Preguntas

Las tres preguntas del borrador quedaron resueltas por Jesús el 2026-12-06 en el lote DEC-342:

1. **Requisitos del tablero sin escenario propio** ("los dos canales con sus números" y "ya no recomendado"): quedan en el texto del requisito, sin inventar escenarios; B9 (b) de la parte B ya prueba "ya no recomendado".
2. **Reevaluación omitida sin rastro** (DEC-332): no se muestra en este cambio; sigue como limitación del Inc. 1.
3. **Qué entra en la API más allá del tablero:** lo que ya existe (registro de evaluación, reporte de carga, observaciones guardadas y capturas); lo de avisos, viajes y la parte D entra con sus cambios.
