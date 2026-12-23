# RN-010 — Consulta responsable a los comercios

```yaml
id: RN-010
titulo: Consulta responsable a los comercios
grupo: común
estado: EN_REVISION
version: 4
fecha: 2026-12-16
responsable: Jesús
revisor_negocio: Experto en negocios internacionales
depende_de: []
origen: Sesión 1 con el experto (2026-11-09) — DEC-115, DEC-116, DEC-121
```

> **Qué cambió en la v4 (2026-12-16):** **esquema mixto para Home Depot en la fase 1** (DEC-355): Home Depot bloquea al programa de consulta (prueba de concepto del 2026-12-16), así que, mientras tanto, **las ofertas las descubre una tarea de Claude in Chrome en el navegador de Jesús**, como un visitante, con su propio ritmo y **deteniéndose al primer bloqueo**, y **el seguimiento de cada producto lo trae un servicio de terceros (SerpApi)** con un presupuesto mensual. La consulta directa del programa de consulta queda en espera, no descartada. Ni Claude en los hilos del proyecto ni el servidor de OIP consultan comercios. Solo toca §2, §4.5, §4.6 (nueva), §11 y §13. La v3 queda en el historial: [RN-010 v3](https://github.com/jjrm2004mx/Offer-Intelligence-Platform-OIP/blob/1f89dc2/docs/negocio/reglas/RN-010-consulta-responsable.md).
>
> **Qué cambió en la v3 (2026-12-15):** **fase 1 desde la casa** (DEC-348): mientras no haya VPS, las consultas salen del programa de consulta (Worker) en la computadora de Jesús, con la conexión de la casa; la versión final (fase 2) sale del VPS. Para proteger la conexión de la casa, en la fase 1 la **primera** pausa por bloqueo ya espera la autorización de Jesús, hay un **tope diario** de consultas por comercio y un **horario** (DEC-349). Ni Claude ni el servidor de OIP consultan comercios en ninguna fase. Cambio decidido por Jesús fuera del cambio en bloque de DEC-209 porque solo toca §1, §4.3, §4.5, §11 y §13. La v2 queda en el historial: [RN-010 v2](https://github.com/jjrm2004mx/Offer-Intelligence-Platform-OIP/blob/ef22939/docs/negocio/reglas/RN-010-consulta-responsable.md).
>
> **Qué cambió en la v2 (2026-11-16):** todos los valores son **iniciales y configurables**; **robots.txt se respeta por defecto**; los **términos de uso** se revisan comercio por comercio; la pausa por bloqueo exige **al menos 10 consultas** en la hora y es **escalonada** (24 h, 48 h, luego espera autorización de Jesús); el **cliente pasa primero**; antes de salir a una tienda **siempre** se re-consulta; Keepa queda diferido (DEC-124). Propuestas de Claude aceptadas por Jesús como valores iniciales configurables, [sesión 2](/sesiones/sesion-2-respuestas.md), bloque 10. La v1 queda en el historial: [RN-010 v1](https://github.com/jjrm2004mx/Offer-Intelligence-Platform-OIP/blob/1c1d4e04d5e5e2401dbb565782bf11061d8813f7/docs/negocio/reglas/RN-010-consulta-responsable.md).

## 1. ¿Qué queremos lograr?
Que OIP consulte los comercios **sin generar tráfico excesivo, sin ocultarse y sin evadir restricciones**, y que la conexión de la casa de Jesús solo se use en la fase 1, con controles extra, y nunca en la versión final (VPS). Automatizar búsquedas no significa infringir reglas.

## 2. ¿Qué incluye y qué no?
**Incluye:**
- Cuántas consultas se hacen y a qué velocidad, por comercio.
- Reutilización de información ya obtenida (caché).
- Qué hacer ante errores, lentitud o bloqueos.
- Desde dónde salen las consultas, tanto en la prueba de concepto como en operación.
- La postura sobre técnicas para "pasar desapercibido".
- Las fuentes de la fase 1 distintas del programa de consulta: el navegador de Jesús y los servicios de terceros (§4.6).

**No incluye:**
- Qué se busca y cómo se decide una oportunidad (RN-001 a RN-009 y RN-011).
- Detalles técnicos de servidores y redes (documento de arquitectura).

## 3. ¿Cómo funciona, en palabras?
OIP se comporta como un visitante tranquilo: hace pocas consultas, con pausas entre una y otra, de una en una por comercio. Si una información ya la tiene y es reciente, no la vuelve a pedir. Si algo falla, espera cada vez más antes de reintentar, y si un comercio empieza a bloquear, se detiene con ese comercio y avisa. Las consultas a los comercios siempre salen desde un servidor contratado en la nube, nunca desde la casa.

## 4. La regla

**4.1 Límites por comercio**

| Control | Qué significa | Valor inicial | ¿Confirmado? |
|---|---|---|---|
| Límite de consultas | Máximo de consultas por minuto a un mismo comercio | 6 por minuto | Aceptado por Jesús (configurable) |
| Pausa entre consultas | Espera aleatoria entre una consulta y la siguiente al mismo comercio | Entre 10 y 15 segundos | Aceptado por Jesús (configurable) |
| Consultas simultáneas | Cuántas consultas al mismo tiempo a un mismo comercio | 1 (comercios distintos sí en paralelo) | Por confirmar |
| Tiempo de espera de respuesta | Página normal / página que requiere navegador | 30 s / 60 s | Por confirmar |

**4.2 Reutilizar información (caché)**

| Información | Se reutiliza durante | ¿Confirmado? |
|---|---|---|
| Precio y disponibilidad de una publicación, búsqueda automatizada | 6 horas | Por confirmar |
| Precio y disponibilidad, **búsqueda por artículo para un cliente** (RN-011) | 1 hora: el cliente necesita datos frescos; siempre se muestra "consultado hace X" | Aceptado por Jesús (configurable) |
| Datos de la ficha de Amazon (precio, ranking, vendedores) | 6 horas en la búsqueda automatizada; 1 hora para un cliente | Por confirmar |
| Re-consulta antes de salir a una tienda (RN-007) | **Nunca se reutiliza**: siempre se consulta de nuevo | Aceptado por Jesús |

**4.3 Errores y reintentos**
- Ante un error temporal (el comercio no responde o tarda de más) se reintenta **hasta 3 veces**, esperando **1, 5 y 15 minutos** (espera creciente). Si sigue fallando, se registra y se pasa a lo siguiente.
- **Pausa automática por bloqueo:** si en la última hora hubo **al menos 10 consultas** a un comercio y **más del 20%** fueron bloqueadas (por ejemplo, una página de verificación de "no soy un robot"), OIP deja de consultar ese comercio y avisa a Jesús por Telegram. Con menos de 10 consultas no se pausa: una sola consulta bloqueada no detiene todo el comercio.
- **Pausas escalonadas:**
  - 1.ª pausa: **24 horas**; se reanuda sola.
  - Si vuelve a bloquear en los **7 días** siguientes: 2.ª pausa de **48 horas**; se reanuda sola.
  - A la 3.ª: el comercio queda **pausado hasta que Jesús lo autorice**.
  - **Fase 1 (desde la casa):** la **1.ª** pausa ya queda hasta que Jesús lo autorice. Además, cada comercio tiene un **tope diario** de consultas (300, configurable) y solo se consulta dentro del **horario** configurado.

**4.3.1 Prioridad**
- Si un cliente pide un artículo (RN-011) mientras OIP revisa ofertas en ese mismo comercio, **el cliente pasa primero**, respetando los mismos límites por comercio.

**4.4 Postura**
- OIP **no pretende ocultarse ni evadir restricciones**.
- Las técnicas de navegación "invisible" (stealth) existen como opción, pero están **deshabilitadas por defecto**. Solo Jesús puede activarlas, comercio por comercio, y queda registrado cuándo y por qué (decisión G5).
- No se resuelven pruebas de "no soy un robot" con servicios de terceros.
- **robots.txt** (las indicaciones que cada sitio publica para los programas automáticos) **se respeta por defecto**. Una excepción para un comercio solo la decide Jesús, y queda registrada con fecha y motivo, igual que el cambio a stealth (G5).
- **Términos de uso:** se revisan **comercio por comercio** antes de activarlo, y la decisión queda registrada. Solo Jesús enciende o apaga un comercio, en Configuración › Comercios: la pantalla pide la fecha de esa revisión y guarda quién lo hizo y cuándo (DEC-367). Siempre se prefiere la vía oficial (API o programa de afiliados, DEC-133) cuando exista. Lo que se acepte queda como riesgo R-09 de la arquitectura.

**4.5 Desde dónde salen las consultas**
- **Fase 1 (mientras no hay VPS, DEC-348):** las consultas salen del **programa de consulta (Worker) en la computadora autorizada de Jesús**, con la conexión de la casa. Los comercios ven la dirección de la casa. Se aplican los controles extra de §4.3.
- **Fase 2 (versión final):** toda consulta a un comercio sale desde el **servidor en la nube (VPS)**. Los comercios ven la dirección del servidor, no la de la casa.
- **En las dos fases:** solo el programa de consulta consulta comercios, salvo las fuentes de §4.6 en la fase 1. El servidor de OIP en la casa (Rocky) y Claude en los hilos del proyecto **nunca** consultan comercios.
- Antes de cada trabajo, el programa de consulta **verifica que corre donde debe** (fase 1: la computadora autorizada; fase 2: la dirección autorizada del VPS). Si no, no consulta nada y avisa.
- **Modo desarrollo** (opcional): se prueba con datos guardados o simulaciones.

**4.6 Fuentes de la fase 1 para Home Depot (DEC-355)**

Mientras Home Depot bloquee al programa de consulta, la información llega por dos caminos. Lo que traen entra a OIP por el programa de consulta, con el mismo formato sin importar de dónde venga.

| Camino | Qué trae | Controles |
|---|---|---|
| **Descubrimiento con el navegador de Jesús** (tarea programada de Claude in Chrome, en su computadora autorizada y con la conexión de la casa) | Las ofertas de las páginas de ofertas por categoría: identificador, modelo, nombre, precio tachado y precio actual, en la tienda de Jesús | Solo en el horario (inicial: 9 a 21 h); una página por categoría por hora y una pausa entre páginas (inicial: 30 s), con un tope por corrida y por día **siempre menor que el tope diario de §4.3**; sin iniciar sesión, sin resolver pruebas de "no soy un robot", sin cambiar la tienda y sin abrir fichas; solo páginas que robots.txt permite. **Al primer bloqueo se detiene** (no reintenta) y no vuelve hasta que Jesús lo reactive; avisa. Todos los valores son configurables |
| **Seguimiento con un servicio de terceros** (SerpApi) | Por cada producto descubierto que vale la pena: código de barras, precio, precio tachado, tipo de oferta y existencia en la tienda | Un **presupuesto** de consultas al mes y al día (inicial: 250 al mes, plan gratuito); al agotarse, espera al día o al mes siguiente. No sale de la conexión de la casa hacia el comercio, así que no cuenta en el tope diario ni en el horario de §4.3. Cambiar de plan es decisión de Jesús (dinero). Los términos del servicio se revisan como los de un comercio (§4.4) |

- Claude en los hilos del proyecto y los agentes **no** usan estos caminos: la tarea del navegador la programa y la arranca Jesús.
- La consulta directa del programa de consulta a Home Depot **queda en espera**: se retoma con una decisión de Jesús, por ejemplo con una API oficial.

## 5. ¿Cómo sabremos que funciona? — Ejemplos con números

**Ejemplo A — Recorrido de 300 productos en Home Depot**
- Con el límite de 6 por minuto, 300 consultas tardan **al menos 50 minutos** (300 ÷ 6).
- Con pausas de 10 a 15 segundos (12.5 s en promedio), tardan unos **62.5 minutos** (300 × 12.5 ÷ 60).
- Con la pausa mínima de 10 s, nunca se pasa de 6 por minuto (60 ÷ 10): pausa y límite coinciden.

**Ejemplo B — Se activa la pausa por bloqueo**
- En la última hora hubo 30 consultas a Walmart y **8** fueron bloqueadas: 8 ÷ 30 = **26.7%**, que es más de 20%.
- OIP deja de consultar Walmart por 24 horas y avisa a Jesús.

**Ejemplo C — No se activa**
- 30 consultas y **5** bloqueadas: 5 ÷ 30 = **16.7%**, que es menos de 20%. OIP sigue, con sus límites normales.

**Ejemplo D — Caché**
- El precio de un taladro se consultó a las 10:00 para la búsqueda automatizada. A las 13:00 se necesita otra vez: tiene 3 horas (menos de 6) y **se reutiliza**, sin consultar al comercio.
- A las 13:00 un cliente pide ese mismo taladro (RN-011): el dato tiene 3 horas (más de 1) y **se consulta de nuevo**.

**Ejemplo F — Pocas consultas, no se pausa**
- En la última hora hubo **4** consultas a Target y **2** bloqueadas (50%), pero son menos de 10 → **no se pausa**; se sigue midiendo.

**Ejemplo G — Pausas escalonadas**
- Lunes: 1.ª pausa a Walmart, 24 h; se reanuda el martes. Jueves: vuelve a bloquear (dentro de 7 días) → 2.ª pausa de 48 h; se reanuda el sábado. Domingo: vuelve a bloquear → queda en pausa hasta que Jesús lo autorice.

**Ejemplo E — Desde la casa**
- En modo desarrollo, una prueba intenta consultar homedepot.com desde la casa: **la consulta se bloquea** y queda registrada. La misma prueba contra datos guardados sí funciona.

## 6. ¿Qué información necesitamos?
- Lista de comercios con sus límites (si alguno necesita valores distintos).
- Registro de cada consulta: hora, comercio, resultado (correcta / error / bloqueada).
- Dirección autorizada del servidor en la nube.

## 7. ¿Qué obtenemos?
- Consultas espaciadas y controladas por comercio.
- Avisos de pausa por bloqueo.
- Registro de bloqueos por comercio, que sirve para decidir el método de acceso a cada comercio.

## 8. ¿Quién participa?
- OIP aplica los límites.
- Jesús ajusta valores, activa técnicas opcionales (G5) y recibe avisos.
- El experto valida que la postura sea la adecuada para el negocio.

## 9. ¿De qué depende?
- Del servidor en la nube contratado (sin él no se puede consultar ningún comercio).
- Del documento de arquitectura (cómo se implementa).

## 10. Limitaciones
- Con estos límites el volumen diario es moderado. Por ejemplo, un solo comercio no pasa de unas 8,640 consultas al día (6 × 60 × 24), y en la práctica serán muchas menos. Si se necesita más volumen, se revisa esta regla y sus costos (por ejemplo, proxies residenciales, que no se descartan: DEC-117).
- La dirección de un servidor en la nube puede ser bloqueada más fácilmente que una doméstica. Se mide con la pausa automática.

## 11. ¿Qué pasa si…?
| Situación | Qué hace OIP |
|---|---|
| El programa de consulta no está disponible (en la computadora de Jesús en la fase 1, o en el VPS en la fase 2) | No consulta comercios; avisa. El servidor de OIP **nunca** consulta como respaldo |
| La verificación de dirección falla | No consulta; avisa |
| El navegador de Jesús encuentra un bloqueo al descubrir (fase 1) | Se detiene en esa página, apaga el descubrimiento y avisa; vuelve solo cuando Jesús lo reactive |
| Se agota el presupuesto del servicio de terceros | No pide más seguimiento hasta el día o el mes siguiente; lo descubierto se sigue guardando |
| Un comercio está en pausa y llega una búsqueda por artículo | Ese comercio se marca "no consultado (en pausa)" en el resultado; se consultan los demás |
| Se necesita un dato urgente con el caché vigente | Se usa el caché, salvo en la búsqueda por artículo, que exige datos de 1 hora o menos |

## 12. Preguntas para el experto
1. ¿Le parecen bien estos valores iniciales (6 consultas por minuto, 1 hora para clientes, pausas de 24 h y 48 h, mínimo de 10 consultas)? Todos son configurables. (propuestas aceptadas por Jesús)
2. ¿Le parece bien respetar robots.txt por defecto y revisar los términos de uso comercio por comercio? (propuesta aceptada por Jesús)

## 13. Decisiones tomadas
| Fecha | Decisión | Quién |
|---|---|---|
| 2026-11-09 | Consulta responsable con límites, caché, reintentos y tiempos de espera | Jesús y experto |
| 2026-11-09 | OIP no pretende ocultarse; stealth deshabilitado por defecto | Jesús y experto |
| 2026-11-09 | Las consultas a comercios salen del servidor en la nube, también en la prueba de concepto; modo desarrollo con lista permitida | Jesús |
| 2026-11-09 | Proxies residenciales: no en el MVP, pero no se descartan | Jesús |
| 2026-11-16 | Todos los valores son iniciales y configurables | Jesús |
| 2026-11-16 | robots.txt se respeta por defecto; excepciones solo por decisión de Jesús, registradas | Jesús (propuesta de Claude) |
| 2026-11-16 | Términos de uso revisados comercio por comercio; se prefiere la vía oficial | Jesús (propuesta de Claude) |
| 2026-11-16 | Pausa con al menos 10 consultas y más de 20% bloqueadas; escalonada 24 h, 48 h, autorización | Jesús (propuesta de Claude) |
| 2026-11-16 | El cliente pasa primero; antes de salir a tienda siempre se re-consulta | Jesús (propuesta de Claude) |
| 2026-12-15 | Fase 1 desde la computadora de Jesús con la conexión de la casa; versión final desde el VPS (DEC-348) | Jesús |
| 2026-12-15 | En la fase 1: 1.ª pausa hasta autorizar, tope diario y horario (DEC-349) | Jesús (propuesta de Claude) |
| 2026-12-16 | Fase 1 para Home Depot: descubrimiento con el navegador de Jesús y seguimiento con SerpApi; la consulta directa queda en espera (DEC-355) | Jesús |

## 14. Revisión de consistencia
- Última revisión: 2026-11-16 (v2) — APROBADO CON OBSERVACIONES
- Detalle: [revisiones/RN-010.md](/revisiones/RN-010.md)
