# Estado del diseño de la UI (borrador para el 7 de dic.)

Rama `docs/diseno-ui-borrador`, PR #74 (sin merge; el merge es de Jesús), issue #71.
Actualizado: 2026-12-03.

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

Borrador listo (PR #74) para que Jesús lo lea antes de la sesión del 7 de dic. Ya pasó una
revisión independiente de exactitud contra el código y el REQ; sus cinco observaciones están
corregidas (lectura a un instante, "ya no disponible" según RN-009 §11, lo que guarda
`opportunity_outcome`, "sin historial suficiente" y la validación de comercios).

## Pendiente

1. Sesión del 7 de dic.: decidir primero las 4 esenciales y después las demás.
2. Registrar las respuestas como DEC. La de Metabase va con el número del borrador (DEC-299) si
   sigue libre; sin nueva versión del REQ ni de la arquitectura (el REQ se actualiza después,
   solo si hace falta).
3. Nota de alcance de la UI v1 con sus pruebas (sin REQ, inspección ni OpenSpec), con estos
   documentos como insumo.
   - La prueba `tests/test_t01_tester.py` (lista fija de dependencias) se actualiza en el PR de
     la UI, no en este PR. Debe seguir los extras de las dependencias declaradas:
     `fastapi[standard]` traería `httpx`, `requests` y `urllib3` sin que la prueba actual falle.
     No se pueden prohibir los extras: `psycopg[binary]` ya usa uno.
4. Si se acepta la propuesta del mapa §8, guía de estilo v1.1 con los códigos que hoy no cubre.
5. Merge de este PR: solo Jesús.

## Avisos

- Solo documentos: ningún cambio en `src/`, `config/`, migraciones ni pruebas.
- `demo/sql/reporting.sql` vive en el PR #72 (todavía no está en `main`): se cita, no se copia.
- Las cifras de bocetos y ejemplos son de la demo sintética del Inc. 1; `…` marca un dato que la
  demo no publica.
- Cambios futuros que llevan revisión independiente: formato de cifras en `oip.dinero` y, si se
  elige guardarlo, el desglose de costos (dinero); acceso, autenticación y rol de lectura
  (seguridad).
