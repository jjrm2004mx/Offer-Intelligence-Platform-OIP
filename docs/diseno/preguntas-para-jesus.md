# Preguntas para Jesús: sesión de diseño de la UI (7 de dic.)

**Qué es:** las decisiones que tomar el **7 de diciembre de 2026** para la primera interfaz
propia de OIP, cada una con sus opciones y una recomendación. Salen de
[mapa-de-pantallas.md](mapa-de-pantallas.md), [htmx-vs-react.md](htmx-vs-react.md) y
[api-de-lectura.md](api-de-lectura.md).
**Estado:** BORRADOR · 2026-12-01 · issue #71.
**Después de la sesión:** cada respuesta se registra como DEC en
`docs/proceso/registro-de-decisiones.md` y entra por el proceso (REQ, inspección, OpenSpec).

**Ya decidido, no se vuelve a abrir:** la guía de estilo (monocromo con color solo para estado,
dos ejes visibles, Inter servida localmente, tablas que se vuelven tarjetas, modo oscuro;
DEC-184 a DEC-190), los niveles y su orden (RN-009), el formato de las cifras (DEC-060) y que
nada consulta comercios desde la casa (DEC-041).

---

## A. Alcance

### 1. ¿La UI propia reemplaza a Metabase como el tablero de la parte C?

Hoy el REQ-2026-0001 v2.9 dice que el tablero de la parte C es **Metabase** (§3.3 punto 5,
DEC-024) y la arquitectura deja la UI propia para el **Inc. 2** (§12).

| Opción | A favor | En contra |
|---|---|---|
| a. Metabase en la parte C; UI propia en el Inc. 2 (como hoy) | Sin cambiar el REQ; la demo ya probó Metabase | Se construye y se asegura un tablero que después se reemplaza; "cómo se evaluó" y el teléfono quedan pobres en Metabase |
| **b. La UI propia es el tablero de la parte C** | La API de lectura es de la parte C de todos modos y la UI es una capa delgada sobre ella; un solo tablero que asegurar; usa la guía ya aprobada | Nueva versión del REQ (§3.3 punto 5, §6, §8 y §10 nombran a Metabase), una DEC, arquitectura v2.3 (§9.1 y §12) y reinspección de la parte C |
| c. Las dos: Metabase ya y la UI propia en paralelo | Algo visible pronto | Doble trabajo, doble superficie de acceso |

**Recomendación: b.** Metabase puede quedarse como herramienta interna de análisis, sin
compromiso del REQ.

### 2. ¿En qué orden se construye la parte C?

| Opción | Comentario |
|---|---|
| a. Avisos y viajes primero; tablero después | El REQ dice que sin avisos las ofertas fuertes se pierden en horas, pero sin la parte A los datos llegan por archivo, no al minuto |
| **b. API de lectura y UI primero; avisos y viajes después** | Con los datos por archivo, ver y entender lo evaluado es lo que hoy da valor; los avisos ganan valor cuando la parte A traiga datos frescos |

**Recomendación: b**, salvo que la parte A vaya a arrancar antes que la parte C.

### 3. ¿Qué entra en el MVP de la UI y en qué orden?

| Opción | Comentario |
|---|---|
| a. Las cinco pantallas de una vez | Un solo PR grande de revisar |
| **b. Por cortes que se pueden mostrar:** (1) Oportunidades y Detalle; (2) Revisión manual y Cargas y rechazos; (3) Artículos | Cada corte es una demo; Artículos al final porque pide la gráfica y luce más con historial de la parte A |
| c. Solo Oportunidades y Detalle; lo demás después del MVP | Más rápido, pero no cumple todo lo que pide el REQ al tablero (cola de revisión, CSV) |

**Recomendación: b.** El seguimiento (vista, comprada, descartada, vendida, notas) queda fuera
del MVP (pregunta 15).

### 4. ¿HTMX o React?

**Recomendación: HTMX**, con la API JSON diseñada desde el principio. Justificación en
[htmx-vs-react.md](htmx-vs-react.md) §4: menos código que revisar, dinero formateado solo en
Python con `oip.dinero`, las mismas herramientas y gates, y seguridad más simple.

## B. Datos que faltan

### 5. Evaluación vigente por publicación, con cualquier resultado

La necesitan la cola de revisión manual, "Solo referencia" y Artículos. Hoy la vista
`open_opportunity` (TAB-12, "ahora") y la consulta `oportunidades_abiertas(instante)` del
repositorio aplican el orden de DEC-291, pero solo devuelven oportunidades.

| Opción | Comentario |
|---|---|
| **a. Una sola consulta temporal en `oip.persistencia`**: la de `oportunidades_abiertas(instante)`, con el filtro de resultado como opción, para el repositorio y la API | Una sola definición de "vigente", también a un instante pasado; una prueba la compara con TAB-12 a "ahora" |
| b. Una vista nueva en una migración nueva | Solo sirve para "ahora": la API a un instante necesitaría la consulta temporal de todos modos (dos definiciones) |
| c. Cambiar TAB-12 para que traiga todos los resultados | Cambia el significado de "oportunidad abierta" y las pruebas de T27 |

**Recomendación: a**, dentro de la parte C. Toca la persistencia, no el motor.

### 6. ¿Desglose de costos en el detalle?

El motor calcula impuesto, envío y traslado de la compra, y comisión y envío de Amazon, pero solo
guarda los totales (`purchase_cost`, `selling_cost`).

| Opción | Comentario |
|---|---|
| a. Guardar los componentes junto al canal (migración nueva y cambio del motor) | Lo que se ve es lo que se calculó. **Cambio de dinero: revisión independiente** |
| b. Recalcularlos al leer, con las funciones del motor y la entrada guardada | Nada nuevo en la base, pero la lectura depende de módulos internos del motor: frágil |
| **c. En el MVP solo totales; decidir a o nada después** | El margen y su porqué ya se entienden con los totales |

**Recomendación: c** en el MVP; **a** si el desglose hace falta. Nunca b.

### 7. ¿Cómo se marca "ya no disponible"?

El REQ lo pide en el tablero (§3.3 punto 5) y RN-009 §11 ya dice cuándo: la oportunidad
desaparece porque **se agotó o subió el precio**; se marca en el tablero y no se avisa. Lo que
falta es el **mecanismo**: qué dato lo dispara y cómo convive con la evaluación de la observación
nueva, que ya puede cerrar la oportunidad por sí sola.

| Opción | Comentario |
|---|---|
| **a. Fiel a RN-009 §11:** la observación más reciente de la publicación, posterior a la evaluación, dice "agotado" o trae un precio mayor | Datos que ya existen (TAB-05 y TAB-06); el detalle va al diseño de la parte C |
| b. Solo "agotado" | Más simple, pero **estrecha RN-009 §11**: pediría cambiar la RN |
| c. "Agotado" o subida mayor a un porcentaje | Pide un parámetro nuevo y su valor |

**Recomendación: a.** Si se quiere b o c, es un cambio de RN-009 y pasa por el experto.

### 8. ¿Cuánto le falta a una revisión manual?

"Sin historial suficiente" no dice cuántas observaciones tenía ni cuántas pedía.

| Opción | Comentario |
|---|---|
| a. Que el motor lo guarde en la evaluación | Exacto, pero cambia el motor |
| **b. Mostrar los datos crudos** (observaciones usadas y el parámetro de esa configuración) sin afirmar un conteo | Sin repetir la regla en la UI |

**Recomendación: b** en el MVP; **a** si la cola crece.

### 9. ¿Cómo se llama un artículo en pantalla?

`product` no tiene nombre. **Recomendación:** marca y modelo y, si faltan, el título de la
última observación. Agregar un nombre al producto (columna nueva y cambio del cargador) no hace
falta por ahora.

## C. Acceso y seguridad

Todo este bloque es **cambio de seguridad**: lleva revisión independiente.

### 10. ¿Cómo se llega a la UI?

| Opción | Comentario |
|---|---|
| a. Túnel SSH, como la demo | Fácil en la computadora, incómodo en el teléfono |
| **b. WireGuard del servidor** | Es lo que pide el REQ (§10, "la VPN del servidor de Jesús") y sirve igual en el teléfono; se decide junto con "la única puerta a la red" (arquitectura §14 punto 10, DEC-178) |
| c. Un servicio de VPN de terceros | Otro proveedor con acceso a la red de la casa |

**Recomendación: b**; el túnel SSH, solo para desarrollo.

### 11. ¿Cómo se entra?

| Opción | Comentario |
|---|---|
| **a. Usuario y contraseña con sesión** (cookie `HttpOnly`, `SameSite=Strict`) para la UI y **token** para la API | Lo que pide el REQ §10, cambiando "usuario de Metabase" por "usuario de la UI"; hash en `podman secret`; los accesos denegados se registran (C13) |
| b. Solo token, también en el navegador | El token queda en el navegador |
| c. Solo la VPN, sin credenciales | No cumple el REQ §10 ni C13 (b) |

**Recomendación: a.** Pregunta ligada: ¿HTTPS dentro de la VPN? **Recomendación:** HTTP dentro
de WireGuard (el túnel ya cifra) en el MVP; HTTPS con certificado propio solo si algún día hay
acceso fuera de la VPN.

### 12. Rol de lectura en `oip` y el pendiente de seguridad del Inc. 1

La nota del Inc. 1 dejó pendiente que los roles heredan los permisos de `PUBLIC` en la base
`oip`.

| Opción | Comentario |
|---|---|
| **a. `REVOKE CONNECT, TEMPORARY ON DATABASE oip FROM PUBLIC` y un rol `oip_lector` con `SELECT` solo en lo que lee la API** | La opción 1 de la nota ya decía que "también sirve para los roles de lectura de la parte C"; va al runbook |
| b. Regla `reject` en `pg_hba.conf` | Toca la configuración de `oip-db` |

**Recomendación: a**, como paso del runbook antes de la primera prueba de la API.

## D. Presentación

### 13. Códigos que la guía de estilo no cubre

`PRECIO_NORMAL`, `NO_APLICA`, `in_stock`, `listed`, `SIN_NIVEL` y el estado de canal
`POR_REVISAR` no están en la guía §7. **Recomendación:** aceptar la propuesta de
[mapa-de-pantallas.md](mapa-de-pantallas.md) §8 y publicarla como guía v1.1.

### 14. Gráfica de precio, textos y CSV

| Tema | Opciones | Recomendación |
|---|---|---|
| Gráfica | a. SVG que arma el servidor, sin JavaScript; b. librería pequeña servida por OIP; c. sin gráfica en el MVP | **a** en el MVP; **b** si hace falta zoom o detalle al pasar el dedo |
| Textos y etiquetas | a. Un módulo de textos en Python para la UI, el CSV y los avisos; b. seguir en SQL, como `reporting.sql` | **a**; `reporting.sql` queda solo para la demo |
| CSV | a. Mismas columnas que la pantalla, cifras como números (`1234.50`), UTF-8 con BOM; b. cifras con formato de pantalla (`$1,234.50`) | **a**: se puede calcular en una hoja; las fórmulas inyectadas se neutralizan (api-de-lectura §5) |

## E. Después del MVP

### 15. Seguimiento: vista, comprada, descartada, vendida y notas

Lo que ya existe: `opportunity_outcome` (TAB-09) guarda el **resultado real completo**, la
compra y la venta, con precio y fecha de venta obligatorios. No puede guardar "comprada, todavía
sin vender".

| Opción | Comentario |
|---|---|
| **a. El resultado completo sigue en `opportunity_outcome`; "vista", "comprada (sin vender)" y "descartada" son estados nuevos ligados a la evaluación** | No duplica la venta; el REQ ya pide registrar resultados reales (parte C) |
| b. Una tabla nueva con todos los estados, incluida "vendida" | Dos lugares para el mismo hecho |

**Recomendación: a**, después del MVP.

Sobre las **notas**: el texto libre puede terminar con nombres o teléfonos (R-20; por eso la
publicación de un particular no lleva descripción, DEC-212). **Recomendación:** motivos de un
catálogo cerrado en lugar de notas libres, al menos al principio. Será la primera escritura desde
la UI: pide protección contra CSRF y bitácora de quién cambió qué.
