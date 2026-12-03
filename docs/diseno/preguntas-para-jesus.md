# Preguntas para Jesús: sesión de diseño de la UI (7 de dic.)

**Qué es:** las decisiones para la sesión del **7 de diciembre de 2026** sobre la primera
interfaz propia de OIP: primero las **4 esenciales** y debajo las demás, cada una con opciones
y una recomendación. Salen de [mapa-de-pantallas.md](mapa-de-pantallas.md),
[htmx-vs-react.md](htmx-vs-react.md) y [api-de-lectura.md](api-de-lectura.md).
**Estado:** BORRADOR · 2026-12-03 · issue #71. Incluye las posturas de Jesús del 1 y 3 de dic.
**Después de la sesión:** cada respuesta se registra como DEC en
`docs/proceso/registro-de-decisiones.md` y el incremento de la UI se describe en una nota de
alcance con pruebas, sin el proceso formal.

**Ya decidido, no se vuelve a abrir:** la guía de estilo (DEC-184 a DEC-190), los niveles y su
orden (RN-009), el formato de las cifras (DEC-060) y que nada consulta comercios desde la casa
(DEC-041).

**Posturas de Jesús (2026-12-01 y 2026-12-03), ya reflejadas abajo:**

- La UI propia reemplaza a Metabase como tablero de la parte C y Metabase queda como puente
  hasta la UI v1, sin nueva versión del REQ ni de la arquitectura (decisión 4).
- El desglose de costos se recalcula al leer, con el motor puro (decisión 3).
- FastAPI frente a la prueba que fija las dependencias es decisión de Jesús; si la aprueba, la
  prueba se actualiza en el mismo PR de la UI, con la justificación (decisión 2). El 2026-12-03
  Jesús se inclina por la opción a (FastAPI, Uvicorn y Jinja2 sin extras; `httpx` solo en
  `[dev]`). Sigue siendo una postura, no una DEC, hasta la sesión del 7 de dic.
- La evaluación vigente con cualquier resultado y los 6 códigos sin estilo entran en la UI v1
  (preguntas 7 y 13).
- "Ya no disponible" pasa a la pista de datos (scraper) y no bloquea la UI (al final).

---

## Las 4 decisiones esenciales del 7 de dic.

### 1. ¿HTMX o React?

**Recomendación: HTMX**, con la API JSON diseñada desde el principio. Detalle en
[htmx-vs-react.md](htmx-vs-react.md) §4: menos código que revisar, dinero formateado solo en
Python con `oip.dinero`, las mismas herramientas y gates, y seguridad más simple detrás de la
VPN.

### 2. FastAPI y la prueba que fija las dependencias

`tests/test_t01_tester.py` fija la lista exacta de dependencias de la parte B (`pydantic`,
`pyyaml`, `sqlalchemy`, `psycopg`, `alembic`, `tzdata`) y prohíbe clientes HTTP, directos y
transitivos (RNF-6, DEC-173). Todo servidor web fuera de la biblioteca estándar cambia esa
lista. **Es decisión de Jesús.** Postura del 2026-12-03: se inclina por la opción a (no es una
DEC hasta el 7 de dic.).

| Opción | Qué entra | A favor | En contra |
|---|---|---|---|
| **a. FastAPI** | `fastapi`, `uvicorn` y `jinja2`, sin extras; `httpx` solo en `[dev]` (lo pide el `TestClient`) | Es el stack ya decidido (ADR-001; REQ §10: "Python/FastAPI"); valida parámetros, escapa el HTML y se prueba con `TestClient`. Ninguna está en la lista de clientes HTTP de la prueba | Cambia la lista fija de `test_t01_tester.py`: se actualiza en el mismo PR de la UI, con la justificación |
| b. Sin dependencias nuevas | Biblioteca estándar: servidor WSGI (`wsgiref` o `http.server`) y plantillas con `string.Template` y `html.escape` | `test_t01_tester.py` no cambia; las pruebas llaman a la aplicación WSGI directo, sin cliente HTTP | La documentación de Python no recomienda esos servidores para producción; rutas, parámetros, cabeceras de seguridad, sesión y escape se escriben a mano: más código que revisar y más riesgo |

Variante intermedia: b con solo `jinja2` (plantillas con escape automático, sin HTTP); también
cambia la lista fija.

**Recomendación: a.** La prueba existe para que el Core no tenga clientes HTTP hacia comercios;
FastAPI, Uvicorn y Jinja2 no lo son, así que actualizar la lista con su justificación conserva
la intención de la prueba. Ojo: la prueba de dependencias transitivas no sigue los extras de una
dependencia declarada, así que `fastapi[standard]` metería `httpx` sin que falle. Si se aprueba
la opción a, conviene cerrar ese hueco en la misma actualización.

### 3. Desglose de costos

El motor calcula y redondea cada componente, pero solo guarda los totales (`purchase_cost` en
TAB-10 y `selling_cost` en TAB-11). Las funciones que los calculan son públicas en
`oip.evaluacion.canales`: `costo_compra` (precio, impuesto, envío hacia mí y recogida),
`comision_amazon`, `envio_amazon` (envío y empaque) y `costo_entrega` (traslado de entrega en
venta local).

| Opción | Cómo |
|---|---|
| **a. Recalcularlo al leer** (recomendada; postura de Jesús) | La capa de lectura llama a esas funciones del motor puro con la entrada guardada de la evaluación, sin migración nueva. El recálculo ya es reproducible (RNF-3) |
| b. Guardarlo | Columnas nuevas en TAB-11 con una migración nueva y cambios en el motor y la persistencia. **Revisión independiente por tocar dinero** |

**Riesgos de a:**

1. La suma del costo de venta en Amazon (comisión + envío + empaque + otros costos) se repite fuera del motor: si el motor la cambia, el desglose deja de cuadrar.
2. La evaluación no guarda la versión del código del motor: recalcular una evaluación vieja con código nuevo puede dar otros componentes.
3. Por eso el desglose solo se muestra si sus partes suman exactamente los totales guardados; si no, solo los totales.
4. Leer la entrada completa cuesta: el desglose va solo en el detalle, nunca en listas.
5. No calcula dinero nuevo (llama al motor y coteja), pero el cotejo necesita una prueba por escenario de la parte B.

**Riesgos de b:**

1. Cambia el motor y la persistencia (`RegistroEvaluacion`, TAB-11 y los dos repositorios): toca `src/oip/evaluacion/`.
2. Pide una migración nueva, con su reversión y su prueba (ADR-028).
3. Las evaluaciones ya guardadas quedan sin desglose, salvo un relleno que recalcularía igual que la opción a.
4. Cada cambio futuro del motor arrastra más superficie de dinero que revisar.
5. A favor: lo que se ve es lo que se calculó, sin cotejo, y sirve también en listas.

**Entrada para recalcular de forma idéntica.** Lo de negocio ya está guardado. El
`input_snapshot` de cada evaluación (CTR-06) trae la oferta (precio, `taxLocation`, envío hacia
mí, peso, categoría, modo de compra, ciudad de recogida y los GTIN del producto) y la
configuración completa (impuestos PAR-07, comisiones PAR-04, envíos y cotizaciones PAR-06,
traslados PAR-12 y `amazon.other_selling_costs`). El precio de venta en Amazon está en
`references`. Lo único que no se guarda es la **versión del código del motor**: sin ella decide
el cotejo con los totales; con ella (un campo nuevo, que pide migración) el recálculo sería
idéntico por construcción.

### 4. DEC de Metabase (borrador)

Postura de Jesús: **no** se saca una nueva versión del REQ ni de la arquitectura. Se registra
una decisión corta y el REQ se actualiza después, solo si hace falta. El borrador lleva el
siguiente número libre del registro al 2026-12-01 (el último es DEC-298; se confirma al
registrarlo). **Todavía no está** en `docs/proceso/registro-de-decisiones.md`.

| ID | Decisión | Estado | Motivo | Dónde aplica |
|---|---|---|---|---|
| DEC-299 | **La UI propia reemplaza a Metabase como tablero de la parte C; Metabase queda como puente hasta la UI v1.** No se saca una nueva versión del REQ ni de la arquitectura; el REQ se actualiza después, solo si hace falta | BORRADOR (para el 7 de dic.) | La UI propia cubre el tablero del REQ (§3.3 punto 5, C12) y además "cómo se evaluó", los dos ejes y el teléfono; Metabase ya funciona en la demo del Inc. 1 y sirve mientras tanto | REQ-2026-0001 §3.3 punto 5 (también nombran a Metabase §6, §8 y §10); arquitectura §9.1 y §12; `docs/diseno/` |

Mientras Metabase sea el puente, el acceso sigue como dice el REQ §10 (usuario de Metabase); con
la UI v1 aplica la pregunta 11.

---

## Las demás decisiones

### A. Alcance

#### 5. ¿En qué orden se construye la parte C?

| Opción | Comentario |
|---|---|
| a. Avisos y viajes primero; tablero después | El REQ dice que sin avisos las ofertas fuertes se pierden en horas, pero sin la pista de datos los datos llegan por archivo, no al minuto |
| **b. API de lectura y UI primero; avisos y viajes después** | Con los datos por archivo, ver y entender lo evaluado es lo que hoy da valor; los avisos ganan valor cuando la pista de datos traiga datos frescos |

**Recomendación: b**, salvo que la pista de datos (parte A) vaya a arrancar antes que la
parte C.

#### 6. ¿Qué entra en la UI v1 y en qué orden?

| Opción | Comentario |
|---|---|
| a. Las cinco pantallas de una vez | Un solo PR grande de revisar |
| **b. Por cortes que se pueden mostrar:** (1) Oportunidades y Detalle; (2) Revisión manual y Cargas y rechazos; (3) Artículos | Cada corte es una demo; Artículos al final porque pide la gráfica y luce más con historial de la parte A |
| c. Solo Oportunidades y Detalle; lo demás después | Más rápido, pero no cumple todo lo que pide el REQ al tablero (cola de revisión, CSV) |

**Recomendación: b.** Con los cortes 1 y 2 ya se cubre lo que pide el REQ al tablero; el corte 3
completa la UI v1 y con ella se retira el puente de Metabase (decisión 4). El seguimiento queda
fuera (pregunta 15).

### B. Datos

#### 7. Evaluación vigente por publicación, con cualquier resultado

**Alcance: dentro de la UI v1 (postura de Jesús).** Queda por decidir cómo. La necesitan la cola
de revisión manual, "Solo referencia" y Artículos. Hoy la vista `open_opportunity` (TAB-12,
"ahora") y la consulta `oportunidades_abiertas(instante)` del repositorio aplican el orden de
DEC-291, pero solo devuelven oportunidades.

| Opción | Comentario |
|---|---|
| **a. Una sola consulta temporal en `oip.persistencia`**: la de `oportunidades_abiertas(instante)`, con el filtro de resultado como opción, para el repositorio y la API | Una sola definición de "vigente", también a un instante pasado; una prueba la compara con TAB-12 a "ahora" |
| b. Una vista nueva en una migración nueva | Solo sirve para "ahora": la API a un instante necesitaría la consulta temporal de todos modos (dos definiciones) |
| c. Cambiar TAB-12 para que traiga todos los resultados | Cambia el significado de "oportunidad abierta" y las pruebas de T27 |

**Recomendación: a.** Toca la persistencia, no el motor.

#### 8. ¿Cuánto le falta a una revisión manual?

"Sin historial suficiente" no dice cuántas observaciones tenía ni cuántas pedía.

| Opción | Comentario |
|---|---|
| a. Que el motor lo guarde en la evaluación | Exacto, pero cambia el motor |
| **b. Mostrar los datos crudos** (observaciones usadas y el parámetro de esa configuración) sin afirmar un conteo | Sin repetir la regla en la UI |

**Recomendación: b** en la UI v1; **a** si la cola crece.

#### 9. ¿Cómo se llama un artículo en pantalla?

`product` no tiene nombre. **Recomendación:** marca y modelo y, si faltan, el título de la
última observación. Agregar un nombre al producto (columna nueva y cambio del cargador) no hace
falta por ahora.

### C. Acceso y seguridad

Todo este bloque es **cambio de seguridad**: lleva revisión independiente.

#### 10. ¿Cómo se llega a la UI?

| Opción | Comentario |
|---|---|
| a. Túnel SSH, como la demo | Fácil en la computadora, incómodo en el teléfono |
| **b. WireGuard del servidor** | Es lo que pide el REQ (§10, "la VPN del servidor de Jesús") y sirve igual en el teléfono; se decide junto con "la única puerta a la red" (arquitectura §14 punto 10, DEC-178) |
| c. Un servicio de VPN de terceros | Otro proveedor con acceso a la red de la casa |

**Recomendación: b**; el túnel SSH, solo para desarrollo.

#### 11. ¿Cómo se entra?

| Opción | Comentario |
|---|---|
| **a. Usuario y contraseña con sesión** (cookie `HttpOnly`, `SameSite=Strict`) para la UI y **token** para la API | El token es lo que pide el REQ §10 para la API; la UI usa su propio usuario en lugar del de Metabase. Hash en `podman secret`; los accesos denegados se registran (C13) |
| b. Solo token, también en el navegador | El token queda en el navegador |
| c. Solo la VPN, sin credenciales | No cumple el REQ §10 ni C13 (b) |

**Recomendación: a.** Pregunta ligada: ¿HTTPS dentro de la VPN? **Recomendación:** HTTP dentro
de WireGuard (el túnel ya cifra) en la UI v1; HTTPS con certificado propio solo si algún día hay
acceso fuera de la VPN.

#### 12. Rol de lectura en `oip` y el pendiente de seguridad del Inc. 1

La nota del Inc. 1 dejó pendiente que los roles heredan los permisos de `PUBLIC` en la base
`oip`.

| Opción | Comentario |
|---|---|
| **a. `REVOKE CONNECT, TEMPORARY ON DATABASE oip FROM PUBLIC` y un rol `oip_lector` con `SELECT` solo en lo que lee la API** | La opción 1 de la nota ya decía que "también sirve para los roles de lectura de la parte C"; va al runbook |
| b. Regla `reject` en `pg_hba.conf` | Toca la configuración de `oip-db` |

**Recomendación: a**, como paso del runbook antes de la primera prueba de la API.

### D. Presentación

#### 13. Códigos que la guía de estilo no cubre

**Alcance: dentro de la UI v1 (postura de Jesús).** `PRECIO_NORMAL`, `NO_APLICA`, `in_stock`,
`listed`, `SIN_NIVEL` y el estado de canal `POR_REVISAR` no están en la guía §7; queda por
decidir su apariencia. **Recomendación:** aceptar la propuesta de
[mapa-de-pantallas.md](mapa-de-pantallas.md) §8 y publicarla como guía v1.1.

#### 14. Gráfica de precio, textos y CSV

| Tema | Opciones | Recomendación |
|---|---|---|
| Gráfica | a. SVG que arma el servidor, sin JavaScript; b. librería pequeña servida por OIP; c. sin gráfica en la UI v1 | **a** en la UI v1; **b** si hace falta zoom o detalle al pasar el dedo |
| Textos y etiquetas | a. Un módulo de textos en Python para la UI, el CSV y los avisos; b. seguir en SQL, como `reporting.sql` | **a**; `reporting.sql` queda solo para la demo |
| CSV | a. Mismas columnas que la pantalla, cifras como números (`1234.50`), UTF-8 con BOM; b. cifras con formato de pantalla (`$1,234.50`) | **a**: se puede calcular en una hoja; las fórmulas inyectadas se neutralizan (api-de-lectura §5) |

### E. Después de la UI v1

#### 15. Seguimiento: vista, comprada, descartada, vendida y notas

Lo que ya existe: `opportunity_outcome` (TAB-09) guarda el **resultado real completo**, la
compra y la venta, con precio y fecha de venta obligatorios. No puede guardar "comprada, todavía
sin vender".

| Opción | Comentario |
|---|---|
| **a. El resultado completo sigue en `opportunity_outcome`; "vista", "comprada (sin vender)" y "descartada" son estados nuevos ligados a la evaluación** | No duplica la venta; el REQ ya pide registrar resultados reales (parte C) |
| b. Una tabla nueva con todos los estados, incluida "vendida" | Dos lugares para el mismo hecho |

**Recomendación: a**, después de la UI v1.

Sobre las **notas**: el texto libre puede terminar con nombres o teléfonos (R-20; por eso la
publicación de un particular no lleva descripción, DEC-212). **Recomendación:** motivos de un
catálogo cerrado en lugar de notas libres, al menos al principio. Será la primera escritura desde
la UI: pide protección contra CSRF y bitácora de quién cambió qué.

---

## Fuera de la UI: "ya no disponible"

Postura de Jesús: se mueve a la **pista de datos** (scraper) y **no bloquea la UI**. RN-009 §11
ya dice cuándo aplica: la oportunidad se agotó o subió el precio, y se marca en el tablero sin
aviso. El mecanismo (qué dato lo dispara) lo define la pista de datos; cuando exista, la UI solo
lo muestra.
