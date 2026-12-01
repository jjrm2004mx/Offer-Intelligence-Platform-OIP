# HTMX o React para la UI de OIP (borrador)

**Qué es:** la comparación corta que pide la sesión de diseño del 7 de diciembre de 2026, para
**este** caso y no en general. La arquitectura deja abierta la elección ("FastAPI + HTMX o
React", §12, Inc. 2) y la guía de estilo es agnóstica (DEC-184): sus tokens son variables CSS.
**Estado:** BORRADOR · 2026-12-01 · issue #71.
**Recomendación:** **HTMX** (opción A), con las consultas detrás de un puerto que también sirve
JSON ([api-de-lectura.md](api-de-lectura.md)). Justificación en §4.

---

## 1. El caso

| Rasgo | Qué implica |
|---|---|
| **Un desarrollador** (Jesús) que revisa y aprueba cada PR; el código lo generan agentes (`oip-developer`) y lo prueban otros (`oip-tester`) | El cuello de botella es **revisar**, no escribir: cuanto menos código y menos piezas, mejor |
| **Backend en Python** (FastAPI, ADR-001); el Core no tiene Node | Un segundo lenguaje es un segundo juego de herramientas, gates y dependencias |
| **Pocas pantallas, casi todas de lectura** (5, [mapa-de-pantallas.md](mapa-de-pantallas.md)) | Tablas, filtros, orden, acordeones y una gráfica de precio |
| **Teléfono después**, aunque la guía ya pide tablas que se vuelven tarjetas (DEC-190) | Es CSS: sirve igual con las dos opciones |
| **Dinero con `Decimal` y nunca `float`** (DEC-060); **solo `oip.dinero` redondea** (lo comprueba `tests/test_estructura.py`); ya existe `oip.dinero.formatear_porcentaje` | Conviene que las cifras se formateen en Python, en un solo lugar |
| **Sin terceros en tiempo de ejecución** (Inter servida localmente, DEC-190) | Todo archivo de JavaScript se sirve desde OIP, con versión fija |
| **Gates en Python**: `ruff`, `pytest`, `scripts/check-egress.sh` (que hoy solo revisa `*.py` de `src`) | Lo que no sea Python necesita gates nuevos |
| **Acceso por VPN y con credenciales** (REQ §10, C13); datos de comercios no confiables (títulos, enlaces) | Seguridad simple: mismo origen, sin tokens en el navegador, escape de HTML |

## 2. Las dos opciones

- **A. FastAPI + Jinja2 + HTMX.** El servidor arma el HTML. HTMX, un solo archivo de
  JavaScript (decenas de KB, servido por OIP), pide al servidor fragmentos de página al cambiar
  un filtro, el orden o la página, sin recargar. Un poco de JavaScript puntual solo para la
  gráfica de precio (o una gráfica SVG que arma el servidor).
- **B. React (Vite + TypeScript) + API JSON.** Una aplicación en el navegador que consume la
  API de lectura. FastAPI sirve el JSON y los archivos ya compilados.

En las dos, **la API de lectura y sus consultas son las mismas**: cambia quién arma el HTML.

## 3. Comparación para este caso

| Criterio | A. HTMX | B. React |
|---|---|---|
| Lenguajes y herramientas | Python y plantillas HTML | Python + TypeScript + Node (npm, Vite, `tsc`, linter) |
| Dependencias nuevas | `jinja2` y dos archivos JS (htmx y la gráfica) | React, enrutador, manejo de datos, Vite, TypeScript, pruebas: decenas directas y cientos transitivas |
| **Dinero** | Se formatea en Python con `oip.dinero` (único módulo que redondea) | El navegador no tiene `Decimal`: o la API manda el texto ya formateado o hay que reimplementar el redondeo en TypeScript (`toFixed` usa binario, p. ej. `(1.005).toFixed(2)` da `"1.00"`) |
| Seguridad | Mismo origen, cookie de sesión `HttpOnly`, CSP estricta sencilla, sin CORS ni tokens en el navegador; Jinja escapa el HTML | Hay que resolver CSRF o tokens, quizá CORS; cadena de suministro de npm; CSP con el empaquetador. React también escapa el HTML |
| Pruebas | `pytest` con el `TestClient` de FastAPI sobre el HTML | `pytest` para la API, más Vitest y Testing Library, más Playwright para el flujo |
| Gates del repo | Los mismos; `check-egress.sh` se amplía a las plantillas | Nuevos: ESLint, `tsc`, Vitest, `npm audit`; `check-egress.sh` se amplía a `*.ts` |
| Despliegue | El mismo contenedor `oip-api` | Etapa de compilación con Node en el `Containerfile` (o un contenedor más) |
| **Revisión de cada PR** (el costo real) | Menos código: ruta + plantilla + prueba | Endpoint + componente + tipos + cliente + estado + pruebas de los dos lados |
| Agentes de IA | Generan bien Jinja y HTMX; el patrón es corto | Dominan React aún mejor, pero generan más volumen |
| Interactividad | Sobra para filtros, orden, paginación y acordeones (`details/summary`) | Máxima: gráficas ricas, arrastrar, tiempo real, fuera de línea |
| Reutilizar el shopper (`prometheus-automation-shopper`) | Se toman los tokens y las reglas; los componentes se reescriben como macros de Jinja | Se pueden copiar sus componentes de `ui.tsx` |
| Teléfono | CSS (tablas → tarjetas); páginas ligeras por la VPN | Igual con CSS; el primer arranque descarga más |
| App nativa algún día | Se agrega el adaptador JSON (ya diseñado) y la app lo consume | React Native reaprovecha parte del conocimiento |

## 4. Costo, riesgo y recomendación

**Costo** (estimación gruesa, en tareas de OpenSpec de un PR cada una):

| | A. HTMX | B. React |
|---|---|---|
| Arranque: plantilla base, tokens, Inter local, login | 1 tarea | 2 a 3 tareas (además: proyecto Vite/TS, compilación en el contenedor, cliente de la API, CSRF, lint y pruebas de TS) |
| Cada pantalla | 1 tarea | 1 a 2 tareas |
| Mantenimiento | Actualizar 2 archivos JS fijados | Actualizar el árbol de npm con sus avisos de seguridad |

**Riesgos de A** y cómo se cubren:

1. *Se queda corto si una pantalla se vuelve muy interactiva* (p. ej., planear una ruta sobre un
   mapa). → La API JSON existe desde el principio; esa pantalla puede hacerse aparte con una
   isla de JavaScript o en React, sin tocar el resto.
2. *Hay menos ejemplos de HTMX que de React y los agentes pueden mezclar patrones.* → Una
   convención corta en el `design.md` de la parte C (qué devuelve un fragmento, `hx-get`,
   `hx-target`, `hx-push-url`) y pruebas por pantalla.
3. *Las plantillas no tienen tipos.* → Jinja en modo estricto (`StrictUndefined`) y pruebas que
   rinden cada pantalla con el repositorio en memoria.

**Riesgos de B:** doble stack para una sola persona; dependencias de npm que vigilar; dinero
formateado en dos lenguajes; más superficie de autenticación; PR más grandes; contenedor más
pesado.

**Recomendación: A, HTMX.**

1. El costo real es la revisión de Jesús: A produce menos código por pantalla.
2. El dinero se queda en Python, con `oip.dinero`, y nunca pasa por `float`.
3. Las mismas herramientas y gates del repo; sin Node en el Core.
4. Seguridad más simple detrás de la VPN: mismo origen, cookie `HttpOnly`, sin CORS.
5. Las pantallas son de lectura: HTMX cubre filtros, orden, paginación y CSV sin esfuerzo.

**Cuándo reconsiderar:** si aparece una pantalla de campo muy interactiva (ruta de compra con
mapa, registro de visitas sin señal) o una app nativa. Entonces React o React Native contra la
**misma** API, sin tocar el motor ni las consultas.

## 5. Si se elige A: lo mínimo para empezar

- Dependencias de la parte C: `fastapi`, `uvicorn` y `jinja2`, sin extras. Hoy
  `tests/test_t01_tester.py` fija la lista exacta de la parte B y prohíbe clientes HTTP.
  Agregarlas es decisión de Jesús (decisión 2 de [preguntas-para-jesus.md](preguntas-para-jesus.md),
  que también compara la opción sin dependencias nuevas); si la aprueba, la prueba se actualiza
  en el mismo PR de la UI, con la justificación. `httpx` (lo necesita el `TestClient`) solo
  puede ir en `[dev]`, nunca entre las dependencias del Core (DEC-173).
- `htmx` y la librería de la gráfica **servidos por OIP**, con versión y huella fijas, sin CDN
  (como Inter, DEC-190); licencias revisadas al fijar la versión.
- Un `.css` con los tokens de la guía §2.3; plantillas con escape automático y `StrictUndefined`.
- Cabeceras: `Content-Security-Policy` sin `unsafe-inline` y `Referrer-Policy: no-referrer`.
- `scripts/check-egress.sh` ampliado a las plantillas y a los `.js` propios: ningún dominio de
  comercio en la UI; los enlaces salen del dato (`listing.canonical_url`).
