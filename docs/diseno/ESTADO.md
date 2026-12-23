# Estado del diseño de la UI

Rama `docs/diseno-ui-borrador`, PR #74 (fusionado), issue #71.
Actualizado: 2026-12-23.

> **2026-12-23 (T79; DEC-360 a DEC-362):** todas las pantallas se rediseñaron con la
> [guía de estilo](guia-de-estilo.md) v1.5, con dos nuevas: Inicio y Configuración, donde se ven y se
> cambian los valores de las reglas. El diseño vigente es la §17 del `design.md` de
> `req-2026-0001-c-tablero`; las rutas y qué responde cada pantalla, el inicio de
> [mapa-de-pantallas.md](mapa-de-pantallas.md). Lo que sigue es la historia del diseño original.

## Hecho

- Lectura de las fuentes, para usar solo datos que el motor ya produce: `src/oip/catalogos.py`,
  `src/oip/persistencia/tablas.py` y las migraciones `0001` a `0005`, `demo/sql/reporting.sql`
  (PR #72), las RN-001 a RN-018, la guía de estilo, la arquitectura (§9.2 y §12) y el
  REQ-2026-0001 v2.9 (§3.3 y §10, parte C).
- [mapa-de-pantallas.md](mapa-de-pantallas.md): cinco pantallas (Oportunidades, Detalle "cómo
  se evaluó", Artículos, Revisión manual, Cargas y rechazos), con campos del motor, bocetos y los
  datos que faltan.
- [htmx-vs-react.md](htmx-vs-react.md): comparación para este caso; recomienda HTMX.
- [api-de-lectura.md](api-de-lectura.md): puerto de lectura, endpoints de solo lectura con
  ejemplos, seguridad y pruebas.
- [preguntas-para-jesus.md](preguntas-para-jesus.md): las 4 decisiones esenciales (HTMX o React,
  FastAPI, desglose de costos y la DEC de Metabase) y 11 más, con opciones y recomendación.
- Posturas de Jesús del 1 de dic. ya incorporadas: la UI propia reemplaza a Metabase como
  tablero de la parte C, con Metabase de puente hasta la UI v1 (borrador DEC-299, sin nueva
  versión del REQ ni de la arquitectura); el desglose se recalcula al leer con el motor puro;
  FastAPI es decisión suya; "ya no disponible" pasa a la pista de datos; la evaluación vigente y
  los 6 códigos sin estilo entran en la UI v1.
- Postura de Jesús del 3 de dic. ya incorporada: se inclina por la opción a de la decisión 2
  (FastAPI, Uvicorn y Jinja2 sin extras; `httpx` solo en `[dev]`); sigue siendo postura, no DEC,
  hasta la sesión del 7 de dic.

## Paso actual

Las decisiones de este borrador ya se tomaron el 2026-12-06, antes de la sesión del 7 de dic.,
y están en `docs/proceso/registro-de-decisiones.md` §9.27 (DEC-335 a DEC-342). En lugar de la
nota de alcance sin OpenSpec que planeaba este documento, la parte C va en dos cambios de
OpenSpec (DEC-335). El primero, con estas pantallas y la API, es
`openspec/changes/req-2026-0001-c-tablero/` (tareas T36 a T48, para pasarlas a Copilot).
Estos documentos quedan como insumo: donde difieran del `design.md` del cambio, manda el
`design.md`.

## Pendiente

1. G3 de la propuesta `req-2026-0001-c-tablero`: solo Jesús.
2. Segundo cambio de la parte C (`req-2026-0001-c-avisos-viajes`): viajes, avisos y registros.
