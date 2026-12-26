# Design

Diseño del primer cambio de la parte C del REQ-2026-0001 v2.10 (la parte C no cambió desde la v2.9): **tablero y API de solo lectura** (C12, C13). El **qué** está en `proposal.md` y en las dos specs; este documento dice **cómo** se construye, qué se reutiliza, qué se crea, dónde vive cada parámetro y qué se prueba en cada nivel. Sigue el contenido mínimo de `oip-disenador` (DEC-228, DEC-229) y está escrito para que **cada tarea de `tasks.md` se le pase a GitHub Copilot** sin decisiones abiertas: los nombres, tipos y reglas que una tarea necesita están aquí.

Convención de identificadores (sigue la de la parte B, sin repetir números): `CMP-24` en adelante componente, `CTR-08` en adelante contrato o esquema, `MIG-0006` migración, `RNF-n` requisito no funcional de este `proposal.md`. No hay tablas nuevas (`TAB-xx`) ni secciones nuevas de la configuración versionada (`PAR-xx`).

## Context

- **La parte B está en `main`** (H1 a H12, PR #87): motor puro (`oip.evaluacion`), entradas por archivo (`oip.entradas`), persistencia con SQLAlchemy Core y Alembic (`oip.persistencia`, `head` = `0005_tab12_por_observacion`), CLI `oip`, despliegue en Rocky con Podman y runbook. Todo lo que el tablero muestra ya está guardado en TAB-02 (`load_run`, `load_rejection`), TAB-03 a TAB-09 y el registro de evaluación TAB-10 (`evaluation`) y TAB-11 (`evaluation_channel`).
- **Decisiones de Jesús del 2026-12-06:** dos cambios para la parte C, el tablero primero (DEC-335); la UI propia reemplaza a Metabase como tablero, con Metabase de puente hasta que este cambio esté en `main`, sin nueva versión del REQ ni de la arquitectura (DEC-336); pantallas con **HTMX y plantillas Jinja2** que arma el servidor, no React (DEC-337); dependencias web **FastAPI, Uvicorn y Jinja2 sin extras**, con `httpx` solo en `[dev]` y la prueba que fija las dependencias actualizada en el primer PR web (DEC-338); acceso solo por la **VPN WireGuard** del servidor (su puerto UDP es la única puerta a la red), con usuario y contraseña en las pantallas, token en la API y HTTP dentro del túnel (DEC-339); el desglose de costos se **recalcula al leer** con las funciones del motor y se muestra solo si cuadra con los totales guardados (DEC-340); la pantalla de **Artículos** con su gráfica entra como último hito (DEC-341); y el lote de 12 decisiones menores de `docs/proceso/registro-de-decisiones.md` §9.27 (DEC-342): rol `oip_lector` con `REVOKE` en MIG-0006, guía v1.1, nombre del artículo, orden por el rendimiento del canal del nivel, gráfica SVG del servidor, textos en Python, CSV con cifras como números, "cuánto le falta" con datos crudos, DEC-332 sin mostrar, requisitos sin escenario en el texto, alcance de la API y numeración T36+. Todas se registran en el registro de decisiones §9.27.
- **Insumos de diseño** (PR #74, `docs/diseno/`): `mapa-de-pantallas.md` (cinco pantallas, campos del motor, datos que faltan), `api-de-lectura.md` (puerto de lectura, endpoints, convenciones y seguridad), `htmx-vs-react.md`, `preguntas-para-jesus.md` y la guía de estilo v1.0. Maqueta visual: artifact "OIP — Maqueta: Oportunidades y Detalle" (tableros "Parte C · primer cambio").
- **Primera superficie de red del Core.** Hasta hoy el Core no expone ningún puerto. Este cambio agrega un servicio HTTP (solo lectura) detrás de la VPN y con autenticación: todo lo de acceso es **cambio de seguridad** y lleva revisión independiente (R-C4).
- **La parte C no consulta comercios** (DEC-041, DEC-173, DEC-194): solo lee la base de OIP. "Ver en el comercio" es un enlace que abre la persona en su navegador.
- **CI sin base de datos** (como en B): las pruebas contra PostgreSQL llevan el marcador `integracion` y se corren en Rocky por el runbook §1.8.

## Goals / Non-Goals

**Goals**
- Un **puerto de lectura** (`ConsultasLectura`) con dos adaptadores (memoria y PostgreSQL) y una sola batería de pruebas de contrato, que la API y las pantallas comparten.
- Una **API JSON y CSV de solo lectura** (`/api/v1`) con lo mismo que el tablero (DEC-218).
- **Pantallas HTML** con HTMX: Oportunidades (vigentes e historial, solo referencia, ya no recomendadas), Detalle "cómo se evaluó", Revisión manual, Cargas y rechazos y, como último hito, Artículos (DEC-341).
- **Acceso:** solo por la VPN, usuario y contraseña para las pantallas y token para la API; accesos negados registrados (C13).
- Una sola definición de **"evaluación vigente a un instante"** para el repositorio de B y la lectura de C.
- Despliegue con un contenedor más (`oip-web`), un rol de base de datos de solo lectura y su runbook, sin tocar el motor.

**Non-Goals** (de diseño; el alcance funcional está en `proposal.md`)
- **Ninguna escritura desde la web:** ni seguimiento, ni capturas, ni notas (DEC-200). La única petición que no es `GET` es entrar y salir. *Precisión de DEC-361:* desde T79 se guardan los valores de Configuración (§17); lo demás sigue sin escribirse desde la web.
- **El motor no cambia:** `oip.evaluacion` no se toca (T79 agrega solo `con_otra_configuracion`, que repite el cálculo con otros valores; §17). Si una pantalla necesita un dato que el motor no guarda, se muestra `—` o se lista en Pendientes.
- Sin avisos de Telegram, viajes, llamada, re-consulta ni registros de Jesús: son del segundo cambio (`req-2026-0001-c-avisos-viajes`).
- Sin "en espera", "aviso no entregado" ni "ya no disponible": el tablero deja su lugar y los muestra el cambio que produce su dato.
- Sin React, sin Node ni paso de compilación de JavaScript (DEC-337).

## Decisions

### 1. Componentes y límites entre módulos

Todo vive en el **Core** (DEC-120, DEC-173). Arquitectura hexagonal, como la pide `api-de-lectura.md` §2: `oip.web` (adaptador de entrada) → `oip.lectura` (aplicación) ← `oip.persistencia.lectura` (adaptador de salida). `oip.lectura` no importa FastAPI ni SQLAlchemy; `oip.evaluacion` no importa nada de esto.

**Reutiliza, extiende, crea:**

| Reutiliza (sin cambios) | Extiende | Crea |
|---|---|---|
| `oip.catalogos` (códigos cerrados y su orden), `oip.configuracion` (PAR-01 `timezone`, PAR-02 comercios), `oip.persistencia.tablas` (metadatos), `oip.persistencia.repositorios._evaluaciones.evaluacion_de_filas` (reconstruye un `RegistroEvaluacion`), `conexion.url_de_conexion` y `traducir_error` (secreto y errores sin datos), `RepositorioMemoria` (datos de las pruebas) | `oip.dinero` (formato de montos), `RepositorioPostgres.oportunidades_abiertas` y `RepositorioMemoria.oportunidades_abiertas` (usan la consulta de vigentes de CMP-25 sin cambiar su resultado), `oip.cli` (comandos `web` y `acceso`), `deploy/` y el runbook, `scripts/check-egress.sh` (también plantillas y estáticos), `tests/test_t01_tester.py` (lista de dependencias) | `oip.lectura`, `oip.persistencia.lectura`, `oip.web`, `MIG-0006` |

| ID | Componente (ruta) | Hace | No hace | Depende de |
|---|---|---|---|---|
| CMP-24 | `oip/dinero.py` (extiende) | `formatear_monto(valor: Decimal) -> str`: `$1,234.50`; negativos con el signo menos tipográfico U+2212 (`−$9.21`); un valor con más de 2 decimales (el `sale_price` de Amazon sin oferta hoy, 4 decimales, S-02) se muestra con 2 por `ROUND_HALF_UP` **solo para mostrar**, nunca para calcular ni guardar. `formatear_porcentaje` ya existe (1 decimal) | Redondear montos que se guardan o comparan | — |
| CMP-25 | `oip/persistencia/vigente.py` (crea) | `consulta_vigentes(instante, *, resultados=None, id_producto=None)`: el `Select` de los ids de la **evaluación vigente de cada publicación a un instante**, con el orden de DEC-291 (sin las que ya tienen reevaluación hasta ese instante; oferta observada más reciente, después `evaluated_at`, después `id`) y el filtro de resultado como opción. `vigentes_en_memoria(evaluaciones, observaciones, instante, *, resultados=None, id_producto=None)`: lo mismo sobre datos en memoria | Decidir; leer columnas además de los ids | CMP-19 de B |
| CMP-26 | `oip/lectura/modelos.py` | Modelos de lectura inmutables (CTR-08): filas, detalle, canal leído, carga, rechazo, resumen, página | Leer la base; dar formato | `oip.catalogos` |
| CMP-27 | `oip/lectura/filtros.py` | `FiltroEvaluaciones`, `FiltroRevision`, `FiltroCargas`, `Orden` y `Pagina` (CTR-09): validan cada código contra `oip.catalogos` y el comercio contra PAR-02 más `particular`; el orden solo de una lista permitida | Construir SQL | CMP-26, `oip.configuracion` |
| CMP-28 | `oip/lectura/puerto.py` | Protocolo `ConsultasLectura` (CTR-11) | Implementarlo | CMP-26, CMP-27 |
| CMP-29 | `oip/lectura/textos.py` | **El único archivo de textos** (guía §11, DEC-199): etiqueta en español de cada código de `oip.catalogos` y de cada comercio; "qué significa" de cada motivo de rechazo; "qué la resolvería" de cada motivo de revisión manual; plantilla de "En una frase"; textos de pantalla (títulos, estados vacíos, barra de aviso). Punto de partida: las etiquetas de `demo/sql/reporting.sql` y del `mapa-de-pantallas.md` §5 y §8 | Lógica | `oip.catalogos` |
| CMP-30 | `oip/lectura/formato.py` | Envoltorios de presentación (CTR-08): `Monto`, `Porcentaje`, `Codigo`, `Momento` (UTC, texto en la zona de PAR-01 y "hace N") a partir de valores guardados, con CMP-24 y CMP-29 | Redondear de nuevo; calcular reglas | CMP-24, CMP-29 |
| CMP-31 | `oip/lectura/columnas.py` y `oip/lectura/csv.py` | La **especificación de columnas** de cada lista (CTR-10), una sola para la tabla HTML y para el CSV; el CSV (UTF-8 con BOM, cifras como números, neutraliza fórmulas) | Consultar | CMP-26, CMP-30 |
| CMP-32 | `oip/persistencia/lectura/postgres.py` | `ConsultasLecturaPostgres`: implementa CTR-11 con SQLAlchemy Core sobre el rol `oip_lector` (CTR-15); cada consulta en una transacción `READ ONLY`; vigentes con CMP-25; reconstruye el registro con `evaluacion_de_filas` | Escribir; decidir | CMP-25, CMP-28, B: `tablas`, `_evaluaciones`, `conexion` |
| CMP-33 | `oip/persistencia/lectura/memoria.py` | `ConsultasLecturaMemoria`: implementa CTR-11 leyendo un `RepositorioMemoria`; misma semántica que CMP-32 (la comprueba la batería de contrato) | Escribir | CMP-25, CMP-28, `RepositorioMemoria` |
| CMP-34 | `oip/web/ajustes.py` | `AjustesWeb` (CTR-13): lee del entorno los parámetros del servicio; **sin valores por defecto en el código**: si falta uno, el servicio no arranca y dice cuál (RNF-8) | Leer secretos (lo hace CMP-35) | pydantic |
| CMP-35 | `oip/web/acceso.py` | Autenticación (CTR-12): usuarios con contraseña en hash `scrypt` y tokens en hash SHA-256, leídos de archivos de `podman secret`; sesión en memoria con cookie; límite de intentos; **registro de accesos negados** sin credenciales | Autorizar por rol (todos leen lo mismo) | CMP-34, biblioteca estándar (`hashlib`, `hmac`, `secrets`) |
| CMP-36 | `oip/web/app.py` | `crear_app(consultas, ajustes, acceso, reloj)`: arma FastAPI sin `/docs`, `/redoc` ni `/openapi.json`; cabeceras de seguridad; errores en `application/problem+json` sin eco del valor; monta CMP-37, CMP-38 y los estáticos | Lógica de lectura | CMP-34, CMP-35, CMP-37, CMP-38 |
| CMP-37 | `oip/web/api.py` | Rutas `GET /api/v1/...` (CTR-14), JSON y `formato=csv` | Escribir | CMP-27, CMP-28, CMP-31 |
| CMP-38 | `oip/web/vistas.py`, `oip/web/plantillas/`, `oip/web/estaticos/` | Pantallas HTML con Jinja2 (escape automático) y HTMX (servido por OIP, versión fijada y su huella en `estaticos/VENDOR.md`); CSS con los tokens de la guía §2 en variables, claro y oscuro; fuente Inter servida local (guía §3) | JavaScript propio, React, CDN | CMP-27 a CMP-31 |
| CMP-39 | `oip/web/grafica.py` (DEC-341) | SVG de la gráfica de precio por publicación, armado en el servidor, sin JavaScript; si después hace falta zoom o detalle al pasar el dedo, se agrega una isla de JavaScript acotada sobre este SVG (§10) | Recalcular referencias | CMP-26 |
| CMP-40 | `oip/lectura/desglose.py` (DEC-340) | Recalcula al leer el desglose de costos con las funciones públicas del motor (`oip.evaluacion.canales`: `costo_compra`, `comision_amazon`, `envio_amazon`, `costo_entrega`) y el `input_snapshot`; lo entrega **solo si sus partes suman exactamente** los totales guardados (`purchase_cost`, `selling_cost`) | Guardar; mostrar un desglose que no cuadra | `oip.evaluacion.canales`, CMP-26 |
| CMP-41 | `oip/cli.py` (extiende) | `oip web` (arranca Uvicorn con CMP-34); `oip acceso contrasena <usuario>` (pide la contraseña sin eco con `getpass` y escribe la línea del hash); `oip acceso token <nombre>` (genera un token, lo muestra **una vez** y escribe la línea de su hash) | Guardar secretos (los guarda Jesús con `podman secret create`) | CMP-34, CMP-35, CMP-36 |
| CMP-42 | `deploy/` y runbook (extiende) | `deploy/quadlet/oip-web.container`, `Containerfile` con las dependencias web, sección del runbook "Tablero y API" (rol, secretos, VPN, C13), `check-egress.sh` también sobre `*.html`, `*.css` y `*.js` de `src/` | — | CMP-41, MIG-0006 |
| MIG-0006 | `migrations/versions/0006_rol_lector.py` | Crea el rol `oip_lector` (`NOLOGIN`) si no existe; `REVOKE CONNECT, TEMPORARY ON DATABASE <actual> FROM PUBLIC`; `GRANT CONNECT` al dueño y al lector; `SELECT` solo en lo que lee CMP-32 (CTR-15); `default_transaction_read_only`, `statement_timeout` y límite de conexiones del rol. La reversión quita los permisos y devuelve `CONNECT, TEMPORARY` a `PUBLIC`; **no borra el rol** (es de todo el servidor) | Poner la contraseña (paso del runbook) | ADR-028 |

```mermaid
flowchart LR
    subgraph WEB["oip.web (FastAPI, adaptador de entrada)"]
        APP["CMP-36 app"] --> ACC["CMP-35 acceso"]
        APP --> API["CMP-37 api /api/v1"]
        APP --> VIS["CMP-38 vistas HTMX"]
        AJU["CMP-34 ajustes"] -.-> APP
    end
    subgraph LEC["oip.lectura (aplicación)"]
        PUE["CMP-28 puerto ConsultasLectura"]
        FIL["CMP-27 filtros"]
        MOD["CMP-26 modelos"]
        FOR["CMP-30 formato"] --> TXT["CMP-29 textos"]
        COL["CMP-31 columnas y CSV"]
        DES["CMP-40 desglose"]
    end
    subgraph PER["oip.persistencia"]
        PG["CMP-32 lectura postgres"] --> VIG["CMP-25 vigente"]
        ME["CMP-33 lectura memoria"] --> VIG
        REP["CMP-20 repositorios (B)"] --> VIG
    end
    API --> PUE & FIL & COL
    VIS --> PUE & FIL & COL & FOR
    PG -.->|implementa| PUE
    ME -.->|implementa| PUE
    FOR --> DIN["CMP-24 dinero"]
    DES --> MOT["oip.evaluacion.canales (B, sin cambios)"]
    PG --> DB[("PostgreSQL, rol oip_lector (MIG-0006)")]
    CLI["CMP-41 cli: oip web / oip acceso"] --> APP
```

**Reglas para las tareas:** un módulo que pase de ~400 líneas se divide en un subpaquete con el mismo nombre, sin cambiar su interfaz. Ninguna tarea importa `fastapi`, `starlette` ni `jinja2` fuera de `oip/web/`, ni `sqlalchemy` fuera de `oip/persistencia/`.

### 2. Flujos

**Una consulta del tablero** (el único flujo que no es obvio: quién valida, quién fija el instante y qué se registra):

```mermaid
sequenceDiagram
    actor J as Jesús (navegador en la VPN)
    participant A as CMP-36 app
    participant S as CMP-35 acceso
    participant V as CMP-38 vistas
    participant F as CMP-27 filtros
    participant P as CMP-32 lectura postgres
    J->>A: GET /oportunidades?resultado=NIVEL_ASIGNADO
    A->>S: ¿sesión válida?
    alt sin sesión o vencida
        S-->>A: no
        A->>A: registra acceso negado (ruta, causa, origen; sin credenciales)
        A-->>J: 303 a /entrar
    else con sesión
        A->>V: petición
        V->>F: parámetros de la URL
        F-->>V: filtro validado (o error 400 sin eco del valor)
        V->>V: fija "al" = ahora si no viene (y lo pone en la URL)
        V->>P: evaluaciones(filtro, orden, pagina, al)
        P-->>V: Pagina[FilaEvaluacion]
        alt cabecera HX-Request
            V-->>J: solo el fragmento de la tabla (HTMX lo cambia y actualiza la URL)
        else
            V-->>J: página completa
        end
    end
```

**Un cliente de la API** sigue el mismo camino con `Authorization: Bearer <token>`: sin token o con uno inválido responde `401` (`application/problem+json`, cabecera `WWW-Authenticate: Bearer`) y registra el acceso negado.

### 3. "A un instante" y paginación

- Toda lista y toda serie acepta `al` (ISO 8601 con desfase). Si no viene, la vista toma "ahora" del reloj inyectado (`reloj: Callable[[], datetime]`) y lo **escribe en la URL** de la página y en el enlace de "siguiente", para que la página 2 y el CSV salgan del mismo instante.
- Nada posterior a `al` entra: `evaluated_at`, `observed_at`, `captured_at`, `started_at` y `loaded_at` ≤ `al`. "Vigente" se calcula a ese instante con CMP-25 (una reevaluación posterior a `al` no oculta la que estaba vigente en `al`). Las rutas por id (`/evaluaciones/{id}`) devuelven un registro que no cambia.
- **Paginación por cursor sobre un instante fijo:** como ninguna fila posterior a `al` entra, el conjunto de filas a un `al` dado no cambia; el cursor (`despues_de`) es un texto opaco (base64 URL de `{"al": ..., "desplazamiento": n}`) y la paginación por desplazamiento es estable. `limite` por omisión y máximo vienen de CTR-13. Un cursor que no se puede leer o cuyo `al` no coincide da `400`.
- **CSV:** todas las filas del filtro, sin paginar, hasta `OIP_WEB_CSV_MAX_FILAS`; si se pasa, `400` con "acota los filtros" (sin exportar a medias).

### 4. Modelo de datos

**Sin tablas nuevas.** Este cambio solo lee TAB-01 a TAB-11 y la vista TAB-12. La única migración es `MIG-0006` (permisos).

**Qué lee cada lista** (las columnas exactas por pantalla están en `docs/diseno/mapa-de-pantallas.md` §2 a §6; las fija CTR-10):

| Lista o detalle | Tablas | Regla |
|---|---|---|
| Evaluaciones, vista **vigentes** | `evaluation` (vigentes a `al` por CMP-25), `evaluation_channel` (dos uniones externas, una por canal), `listing`, `product`, `price_observation` de la oferta | La oferta es la fila de `price_observation` con `observation_id = evaluation.offer_observation_id` y el menor `observed_at` (como `leer_observacion`) |
| Evaluaciones, vista **historial** | Las mismas, todas las evaluaciones con `evaluated_at` en `[desde, hasta]` y ≤ `al` | Incluye reevaluadas y `SIN_NIVEL` |
| Ya no recomendadas | Vigentes a `al` con `no_longer_recommended = true` | Sin ventana de tiempo propia: se ve mientras sea la vigente (no se inventa un parámetro) |
| Solo referencia | Vigentes a `al` con `result = SOLO_REFERENCIA` | — |
| Revisión manual | Vigentes a `al` con `result = REVISION_MANUAL`; "desde" = `evaluated_at` de la primera evaluación de su cadena que ya era `REVISION_MANUAL` (por `previous_evaluation_id`) | — |
| Resumen (embudo) | `load_run` (suma de `loaded` y `rejected`), `evaluation` (sin `RECHAZADA_VALIDACION` ni reevaluaciones), vigentes `NIVEL_ASIGNADO`, último `observed_at` | Igual que `reporting.embudo` de la demo |
| Detalle | TAB-10 y TAB-11 de la evaluación, la oferta, `config_version` (versión, huella, `loaded_at`), la anterior y la siguiente de su cadena | Un `RECHAZADA_VALIDACION` solo muestra motivo, carga y renglón (DEC-250) |
| Cargas | `load_run`, `load_rejection`, `config_version.version`, evaluaciones con `load_run_id` | Sin contenido de los renglones (DEC-181, DEC-250) |

**Nombre del artículo en pantalla:** `product.brand` + `product.model` si existen los dos; si no, el `title` de la observación de la oferta (en listas de evaluaciones) o de la observación más reciente del producto (en Artículos). Sin columna nueva (DEC-342).

**Orden por omisión de las evaluaciones** (RN-009 §4.3 con RN-005): resultado `NIVEL_ASIGNADO` primero; dentro, por nivel del aviso (`alert_level`: `COMPRAR_YA`, `MUY_RECOMENDABLE`, `RECOMENDABLE`, `VIGILAR`, en el orden de `oip.catalogos.Nivel`); dentro de cada nivel, por `monthly_yield_pct` **del canal del nivel** (`alert_channel`, S-33) de mayor a menor, nulos al final; desempate final por `evaluation.id`. Lectura técnica de este diseño: el nivel que se muestra es el del canal del aviso, así que el rendimiento que ordena es el de ese canal (DEC-342).

**Índices:** los que ya existen alcanzan para el volumen de B (`ix_evaluation_listing_id_evaluated_at`, `ix_evaluation_product_id_result`, `ix_price_observation_listing_id_observed_at` y los de TAB-06 y TAB-07). El índice de la consulta de vigentes para el volumen de la parte A queda en Pendientes (R-C3).

### 5. Acceso a datos

- **SQLAlchemy 2 Core** sobre psycopg 3, como B (sin ORM). Cada método de CMP-32 abre una conexión, ejecuta `SET TRANSACTION READ ONLY` y cierra; sin estado entre peticiones.
- **Rol propio de solo lectura** `oip_lector` (CTR-15, MIG-0006): la web **nunca** se conecta como el dueño `oip`. Dos capas: solo rutas `GET` en la app y un rol que no puede escribir (`default_transaction_read_only = on`, sin `INSERT`, `UPDATE`, `DELETE`, `CREATE` ni `TEMPORARY`). *Precisión de DEC-361:* Configuración guarda con **otra** conexión, la del rol `oip_config` (MIG-0013, §17); todo lo que se lee sigue con `oip_lector`.
- **Conexión:** `OIP_LECTURA_DATABASE_URL` (sin contraseña, misma regla que `OIP_DATABASE_URL` de B) y la contraseña del secreto montado en `/run/secrets/oip_lector_password`. Se reutiliza `conexion.url_de_conexion(variable=..., archivo_secreto=...)`: si su firma actual no acepta otra variable o archivo, la tarea la **extiende con parámetros opcionales** sin cambiar su comportamiento por omisión. Los errores se traducen con `traducir_error` (sin SQL, URL ni valores, DEC-181).
- **Una sola definición de "vigente"** (CMP-25): `RepositorioPostgres.oportunidades_abiertas` pasa a usar `consulta_vigentes(instante, resultados={NIVEL_ASIGNADO}, id_producto=...)` y `RepositorioMemoria.oportunidades_abiertas`, `vigentes_en_memoria(...)`. Las pruebas de T27 de la parte B siguen pasando sin cambios, y una prueba nueva compara `consulta_vigentes(ahora, resultados={NIVEL_ASIGNADO})` con la vista TAB-12 en PostgreSQL.
- **El adaptador de memoria** (CMP-33) lee los datos de un `RepositorioMemoria` por sus atributos internos o por un método de solo lectura que la tarea agrega a `RepositorioMemoria` si hace falta (sin cambiar el `Protocol` `Repositorio`).

### 6. Contratos y esquemas

| ID | Contrato | Definición |
|---|---|---|
| CTR-08 | **Modelos de lectura** (`oip.lectura.modelos`, `oip.lectura.formato`) | `@dataclass(frozen=True, slots=True)`. Valores: `Monto(valor: Decimal, texto: str)`; `Porcentaje(valor: Decimal, texto: str)` (valor sin redondear, texto con 1 decimal); `Codigo(codigo: str, texto: str)`; `Momento(utc: datetime, texto: str, relativo: str)` (texto `30 nov 2026, 09:00` en la zona de PAR-01; relativo `hace 2 h` contra `al`). Ausente = `None` (la UI muestra `—`). Filas: `FilaEvaluacion(id, producto: str, comercio: Codigo, sucursal: str \| None, precio: Monto \| None, descuento_real: Porcentaje \| None, resultado: Codigo, nivel: Codigo \| None, canal_del_nivel: Codigo \| None, canal_elegido: Codigo \| None, amazon: CanalLeido \| None, local: CanalLeido \| None, calidad_precio: Codigo \| None, confianza: Codigo \| None, motivo_principal: Codigo \| None, marcas: tuple[Codigo, ...], ya_no_recomendada: bool, observada: Momento \| None, evaluada: Momento, enlace_comercio: str \| None)`; `CanalLeido(canal: Codigo, estado: Codigo, causas: tuple[Codigo, ...], precio_venta, costo_venta, margen_neto, margen_ajustado: Monto \| None, margen_neto_pct, margen_ajustado_pct, rendimiento_mensual: Porcentaje \| None, devoluciones, castigo, ganancia_total: Monto \| None, unidades: int \| None, dias_para_recuperar: int \| None, nivel, nivel_calculado: Codigo \| None, marcas: tuple[Codigo, ...], elegido: bool)`; `FilaRevision(..., precio: Monto \| None, ..., motivos: tuple[Codigo, ...], que_la_resolveria: str \| None, desde: Momento)`; `DetalleEvaluacion` (bloques del mapa §3: veredicto, en una frase, motivos y marcas, eje 1 con las referencias de `evaluation.references`, los dos canales, datos usados, historia, versión de la configuración); `FilaCarga`, `DetalleCarga`, `FilaRechazo(renglon, tipo, motivo: Codigo, campo, que_significa)`; `Resumen(cargados, rechazados, evaluadas, abiertas, ultimo_dato: Momento \| None)`; `Pagina[T](filas: tuple[T, ...], al: Momento, siguiente: str \| None)`. Artículos (T47): `FilaArticulo`, `DetalleArticulo`, `PublicacionLeida`, `DisponibilidadLeida`, `SeriePrecios`, `SerieDisponibilidad`, `PuntoPrecio`, `PuntoAmazon` y `CapturasArticulo` (con `IdentificadorLeido`, `EvaluacionDeArticulo`, `ComparableLeido`, `EstimadoLeido`, `MsrpLeido` y `DemandaLeida`), con las mismas envolturas y ausente en `None`; las capturas no llevan carga, huella ni gtin, marca o modelo. `enlace_comercio` solo si el esquema es `http` o `https`; si no, `None` **Precisión de DEC-356 y DEC-357:** `FilaEvaluacion` y `DetalleEvaluacion` agregan `antes`, `enlace_amazon` y `gtin` (solo para la pantalla y el JSON; no son columnas de CTR-10) |
| CTR-09 | **Filtros, orden y página** (`oip.lectura.filtros`) | `FiltroEvaluaciones(vista: Literal["vigentes","historial"], resultados, niveles, canales, comercios, categorias, calidades, confianzas, motivos: frozenset[str], desde, hasta: datetime \| None, ya_no_recomendada: bool \| None)`. Semántica: `niveles` sobre `alert_level`; `canales` sobre `chosen_channel`; `comercios` sobre `listing.retailer_code`; `categorias` sobre `product.category`; `motivos` = la evaluación tiene el código en `reasons`; fechas sobre `evaluated_at`. Por omisión de la pantalla Oportunidades: `vista=vigentes`, `resultados={NIVEL_ASIGNADO}`. Validación: cada código contra su enum de `oip.catalogos` (comparación exacta, con los espacios y acentos del código); el comercio contra los códigos de PAR-02 de la configuración activa más `particular`; `desde ≤ hasta`; fechas con desfase. Un valor inválido levanta `FiltroInvalido(parametro)` con un mensaje en español **sin el valor recibido**. `Orden`: lista permitida `nivel`, `rendimiento`, `ganancia`, `margen_pct`, `descuento`, `observada`, `evaluada`, con `-` para descendente; por omisión `nivel,-rendimiento`. `Pagina(limite: int, despues_de: str \| None)`. Artículos (T47): `FiltroArticulos(texto: str \| None, categorias, comercios: frozenset[str], con_oportunidad, en_revision: bool \| None)` (`texto` sin distinguir mayúsculas en marca, modelo o identificadores, hasta 100 caracteres); `CLAVES_ARTICULOS = ("visto", "nombre", "descuento")`, por omisión `-visto` (`ORDEN_ARTICULOS`); `validar_serie(desde, hasta, comercio, configuracion)` valida el rango de una serie y su comercio |
| CTR-10 | **Columnas de las listas** (`oip.lectura.columnas`) | Una tupla de `Columna(clave, encabezado, subcolumnas)` por lista. La tabla HTML pinta los encabezados de `Columna`; el CSV escribe **las mismas columnas en el mismo orden**, aplanando cada `subcolumna` (por ejemplo, la columna "Amazon" de la pantalla, con margen ajustado, rendimiento, unidades y ganancia en una celda de dos renglones, son cuatro columnas en el CSV: `Amazon margen ajustado`, `Amazon rendimiento mensual`, `Amazon unidades`, `Amazon ganancia total`). Lista de evaluaciones: Producto · Comercio · Sucursal · Precio · Descuento real · Resultado · Nivel · Canal del nivel · Canal elegido · Amazon (estado o nivel, margen ajustado, rendimiento mensual, unidades, ganancia total) · Venta local (ídem) · Calidad del precio · Confianza · Motivo principal · Observada · Evaluada · Ya no recomendada. Revisión manual, Solo referencia y Cargas, como el mapa §5, §2 y §6. Una prueba compara los encabezados HTML con los del CSV (C12). **Precisión de DEC-356:** la pantalla Oportunidades ya no pinta estas columnas sino las de la maqueta aprobada (`COLUMNAS_PANTALLA` de `oip.web.vistas.oportunidades`); el CSV y la API siguen con las de esta lista, y C12 compara cada una con lo suyo |
| CTR-11 | **Puerto `ConsultasLectura`** (`oip.lectura.puerto`, `typing.Protocol`) | `resumen(al) -> Resumen`; `evaluaciones(filtro, orden, pagina, al) -> Pagina[FilaEvaluacion]`; `evaluaciones_todas(filtro, orden, al, maximo) -> tuple[FilaEvaluacion, ...]` (para el CSV; levanta `DemasiadasFilas` si pasa de `maximo`); `evaluacion(id: UUID, *, al: datetime \| None = None) -> DetalleEvaluacion \| None`; `entrada(id: UUID) -> Mapping[str, Any] \| None` (el `input_snapshot` tal cual); `revision_manual(filtro, orden, pagina, al)`; `cargas(filtro, pagina, al)`; `carga(id: UUID, *, al: datetime \| None = None) -> DetalleCarga \| None`; `configuracion(id: int, *, al: datetime \| None = None)` (en las tres, `al` es opcional y solo por nombre: limita lo que se ve y es contra lo que se mide "hace N"; sin él, "hace N" se mide contra la propia evaluación, carga o versión); y para Artículos (DEC-341, T47): `articulos(filtro: FiltroArticulos, orden, pagina, al) -> Pagina[FilaArticulo]`, `articulos_todos(filtro, orden, al, maximo) -> tuple[FilaArticulo, ...]` (para el CSV; levanta `DemasiadasFilas`), `articulo(id: UUID, al) -> DetalleArticulo \| None`, `precios(id, desde, hasta, comercio, al) -> tuple[SeriePrecios, ...] \| None`, `disponibilidad(id, desde, hasta, comercio, al) -> tuple[SerieDisponibilidad, ...] \| None`, `amazon(id, desde, hasta, al) -> tuple[PuntoAmazon, ...] \| None` y `capturas(id, al) -> CapturasArticulo \| None`. Reglas: solo lee; nada posterior a `al`; un id del tipo equivocado levanta `TypeError` sin el valor; ningún mensaje lleva SQL, URL, contraseñas ni valores de un registro; no decide nada. **Precisión de T42:** `comercios() -> tuple[Codigo, ...]` (al final del puerto y de los dos adaptadores): los comercios de PAR-02 de la configuración activa en orden alfabético y `particular` al final, con su nombre; lo usa `/api/v1/catalogos` |
| CTR-12 | **Acceso** (`oip.web.acceso`) | **Usuarios:** archivo del secreto `oip_web_usuarios` (`/run/secrets/oip_web_usuarios`), una línea por usuario: `<usuario>:scrypt$<n>$<r>$<p>$<sal_b64>$<hash_b64>` (`hashlib.scrypt`, n = 2**15, r = 8, p = 1, sal de 16 bytes, hash de 32 bytes). **Tokens de la API:** secreto `oip_api_tokens`, una línea por token: `<nombre>:sha256$<hex>`; el token es `secrets.token_urlsafe(32)`. Comparación con `hmac.compare_digest`. **Sesión:** id `secrets.token_urlsafe(32)` en un diccionario en memoria del proceso (un solo proceso de Uvicorn), con vencimiento absoluto de `OIP_WEB_SESION_HORAS`; cookie `oip_sesion` con `HttpOnly`, `SameSite=Strict`, `Path=/` y sin `Secure`, porque el acceso es HTTP dentro de la VPN (DEC-339); reiniciar el servicio cierra las sesiones. **Entrar:** `GET /entrar` (formulario) y `POST /entrar` con `application/x-www-form-urlencoded`, leído con `urllib.parse.parse_qs` del cuerpo (sin `python-multipart`); si la cabecera `Origin` viene y no es la del propio servicio, `403`. **Límite de intentos:** más de `OIP_WEB_INTENTOS` fallidos desde una dirección en `OIP_WEB_VENTANA_INTENTOS_MIN` minutos → `429` hasta que pase la ventana. **Salir:** `POST /salir`. **Registro de accesos negados:** logger `oip.acceso`, una línea JSON por evento: `{"evento": "acceso_negado", "instante": <UTC ISO>, "ruta": <ruta sin query>, "metodo", "causa": "sin_credencial" \| "credencial_invalida" \| "sesion_vencida" \| "demasiados_intentos" \| "origen_invalido", "origen": <IP del cliente>}`; también `acceso_concedido` al entrar (con el usuario) y `salida`. **Nunca** el token, la contraseña, el usuario intentado ni la query. Rutas sin credenciales: solo `/entrar` y `/estaticos/*` (sin datos) |
| CTR-13 | **Ajustes del servicio** (`oip.web.ajustes`, variables de entorno del Quadlet) | `OIP_WEB_HOST` (dirección de escucha **dentro** del contenedor, `0.0.0.0`; lo que se expone lo decide `PublishPort`), `OIP_WEB_PUERTO` (8000), `OIP_LECTURA_DATABASE_URL`, `OIP_CONFIG` (ruta del YAML de la configuración, para PAR-01 y PAR-02), `OIP_WEB_LIMITE` (50), `OIP_WEB_LIMITE_MAX` (200), `OIP_WEB_CSV_MAX_FILAS` (10000), `OIP_WEB_SESION_HORAS` (12), `OIP_WEB_INTENTOS` (5), `OIP_WEB_VENTANA_INTENTOS_MIN` (15), `OIP_WEB_AVISO` (`ninguno` \| `muestra` \| `desarrollo`: barra de aviso de la guía §6). Los números entre paréntesis son los valores iniciales que van en el Quadlet, **no** en el código. Pydantic estricto; un valor faltante o inválido detiene el arranque con el nombre de la variable |
| CTR-14 | **API** (`/api/v1`) | Rutas, parámetros y convenciones de `docs/diseno/api-de-lectura.md` §3 y §4, con estas precisiones: solo `GET`; JSON UTF-8 con los envoltorios de CTR-08 (`{"valor": "61.44", "texto": "$61.44"}`, `{"codigo": ..., "texto": ...}`); filtros con varios valores por parámetro repetido; `formato=csv` en toda lista (CTR-10); errores `application/problem+json` (`{"type": "about:blank", "title", "status", "detail"}`) sin eco del valor; `404` si el id no existe; `401` con `WWW-Authenticate: Bearer` sin token válido. Las rutas `/articulos*` entran con T47 (DEC-341) |
| CTR-15 | **Rol `oip_lector`** (MIG-0006) | `CREATE ROLE oip_lector NOLOGIN` si no existe; `ALTER ROLE oip_lector SET default_transaction_read_only = on`, `SET statement_timeout = '5s'`, `CONNECTION LIMIT 5` (`oip-web` abre 4 a lo más, `CONEXIONES_LECTURA`: con muchas pestañas a la vez, las páginas de más esperan su turno en vez de dar error); `REVOKE CONNECT, TEMPORARY ON DATABASE <actual> FROM PUBLIC`; `GRANT CONNECT ON DATABASE <actual> TO oip, oip_lector`; `GRANT USAGE ON SCHEMA public TO oip_lector`; `GRANT SELECT` solo en `config_version`, `load_run`, `load_rejection`, `product`, `product_identifier`, `listing`, `price_observation`, `availability_observation`, `amazon_listing_observation`, `local_comparable`, `local_estimate`, `msrp_capture`, `local_demand`, `evaluation`, `evaluation_channel` y `open_opportunity`. **No** sobre `ingest_receipt`, `store_visit`, `opportunity_outcome` ni `client_request` (no los lee este cambio; `client_request` lleva alias de clientes). La base se nombra con `current_database()` dentro de un bloque `DO` (no se escribe `oip`). La contraseña y `LOGIN` los pone el runbook leyendo el secreto dentro del contenedor `oip-db` (nunca en la línea de comandos) |

### 7. Configuración

- **Sin secciones nuevas en la configuración versionada.** La zona de las fechas en pantalla es `general.timezone` (PAR-01) y los comercios válidos para el filtro, PAR-02, de la configuración **activa** al arrancar (`OIP_CONFIG`); desde T79, de la versión activa de la base, al día sin reiniciar (DEC-361, §17). Las evaluaciones se muestran con lo que guardaron (sus etiquetas no dependen de la configuración).
- **Los parámetros técnicos del servicio** (CTR-13) no son parámetros del REQ §6: van en el Quadlet `deploy/quadlet/oip-web.container`, versionado en el repo, y no en `config/oip-config.yaml`, para que cambiar un límite de página no cree una versión de configuración ni entre en el `input_snapshot` de cada evaluación (RNF-8).

### 8. Dinero

- La web **no calcula dinero**: muestra los montos guardados (ya redondeados por el motor) y los porcentajes sin redondear con 1 decimal (DEC-060, DEC-207, DEC-222).
- Un solo lugar da formato: `oip.dinero.formatear_monto` (CMP-24) y `formatear_porcentaje`. Ningún otro módulo de C llama a `quantize` ni a `round`. El CSV lleva el **valor guardado tal cual** como texto decimal (`134.19`, `116.1290…`), sin formato de pantalla.
- El desglose de costos (DEC-340) no crea montos: llama a las funciones del motor y coteja que sumen los totales guardados; si no cuadran, solo se muestran los totales.
- Por tocar `oip.dinero`, la tarea de CMP-24 es **cambio de dinero**: revisión independiente.

### 9. Catálogos y textos

- Los códigos son los de `oip.catalogos` (B). C no agrega códigos al motor.
- Toda etiqueta sale de CMP-29. Una prueba recorre cada enum de `oip.catalogos` (`Resultado`, `Motivo`, `MotivoRechazo`, `Marca`, `Canal`, `EstadoCanal`, `CausaCanalCerrado`, `CausaCanalPorRevisar`, `Nivel`, `CalidadPrecio`, `Confianza`, `EstadoDisponibilidad`, `Categoria`, `TipoRegistro`) y exige una etiqueta para cada miembro, y las marcas con dato (`ESTIMADO (peso)`) se etiquetan con su dato.
- Apariencia de los códigos que la guía v1.0 no cubre (`PRECIO_NORMAL`, `NO_APLICA`, `in_stock`, `listed`, `SIN_NIVEL`, `POR_REVISAR`): la propuesta del mapa §8, publicada como guía de estilo v1.1 en la misma tarea de la base visual (DEC-342, T43).

### 10. Pantallas

Las pantallas, sus campos, filtros, acciones y bocetos son los de `docs/diseno/mapa-de-pantallas.md` §1 a §6, con lo decidido aquí. La maqueta del artifact es la referencia visual.

| Pantalla | Ruta HTML | Del mapa | Notas |
|---|---|---|---|
| Entrar | `/entrar` | — | Usuario y contraseña; mensaje genérico de error ("Usuario o contraseña incorrectos") |
| Inicio (T79) | `/` | §17 | Lo más importante del día: ganancia posible, las mejores, lo que toca revisar, clientes, viaje, descuentos por evaluar y estado del Worker |
| Oportunidades | `/oportunidades` (y `/` hasta T79) | §2 | Embudo; pestañas **Oportunidades** y **Solo referencia** (desde T79, una por nivel y **No convienen**, §17); vistas **Vigentes** e **Historial**; bloque **Ya no recomendadas**; chips de filtro; orden; **Exportar CSV** con los mismos filtros y el mismo `al`. Lugar reservado (oculto) para "en espera", "aviso no entregado" y "ya no disponible" |
| Detalle | `/evaluaciones/{id}` | §3 | Veredicto, en una frase, motivos y marcas, eje 1, **los dos canales lado a lado** (RN-018) con el elegido marcado solo en `NIVEL_ASIGNADO` y `SIN_NIVEL` (DEC-306), y por separado el canal de mejor ganancia y el de mejor nivel cuando difieren (S-33); desglose (DEC-340, T46); datos usados; historia; "Descargar entrada (JSON)" |
| Revisión manual | `/revision-manual` | §5 | Nivel calculado de cada canal (S-30), motivo, "qué la resolvería" (texto de CMP-29), desde cuándo |
| Cargas | `/cargas` y `/cargas/{id}` | §6 | Conteos, rechazos por motivo y por renglón con "qué significa", evaluaciones de la carga |
| Artículos | `/articulos` y `/articulos/{id}` | §4 | Último hito (DEC-341): lista, ficha, gráfica SVG del servidor (CMP-39), publicaciones, disponibilidad, Amazon, venta local y evaluaciones del artículo |
| Configuración (T79) | `/configuracion`, `/configuracion/{seccion}` y `/configuracion/historial` | §17 | Los valores de las reglas: qué hace cada uno, qué pasaría al cambiarlo, guardar, deshacer y volver |

**HTMX:** se usa solo para filtrar, ordenar y paginar sin recargar la página: el formulario de filtros es un `GET` normal (funciona sin JavaScript) con `hx-get`, `hx-target` al contenedor de resultados y `hx-push-url="true"`; si llega la cabecera `HX-Request`, la vista devuelve solo el fragmento. Configuración por `<meta name="htmx-config">` con `{"allowEval": false, "includeIndicatorStyles": false, "selfRequestsOnly": true}` para cumplir la CSP sin `unsafe-inline` ni `unsafe-eval`. Sin atributos `hx-on`.

**JavaScript adicional, acotado** (precaución de Jesús del 2026-12-06): HTMX cubre filtros, orden, paginación y detalle; una interacción que HTMX no cubre bien (zoom o detalle al pasar el dedo en la gráfica de precio, arrastrar, editores) se resuelve con una **isla** de JavaScript: un archivo propio en `estaticos/` o una biblioteca pequeña servida por OIP (nunca desde un CDN), cargada solo en la pantalla que la usa, sin código en línea (CSP), con su versión y su huella en `estaticos/VENDOR.md`, y la pantalla sigue siendo legible sin ella (la gráfica SVG del servidor es la base). Cada isla nueva es una decisión registrada y entra en la lista de dependencias que revisa el PR. En este cambio no hay ninguna.

**Base visual:** tokens de la guía §2 como variables CSS en `estaticos/oip.css` (claro y oscuro con `prefers-color-scheme`); tabla densa (§6) con `aria-sort`; insignias de nivel monocromas (§7.1) y de calidad de color (§7.2), nunca solo color (E-3); `—` para la ausencia; cifras con `tabular-nums` a la derecha; en 375 px las tablas se ven como tarjetas (§8); foco visible; barra de aviso según `OIP_WEB_AVISO`.

### 11. Requisitos no funcionales

| RNF | Cómo lo cumple el diseño | Tarea |
|---|---|---|
| RNF-1 VPN y autenticación; accesos negados registrados | `oip-web` publica en `127.0.0.1` por omisión y en la dirección de la VPN solo con el *drop-in* del runbook; sesión o token en toda ruta salvo `/entrar` y estáticos; registro `oip.acceso` (CTR-12); prueba de host C13 por runbook | T41, T45 |
| RNF-2 La IP de casa nunca consulta comercios | Sin clientes HTTP en dependencias (prueba de T01 actualizada); `check-egress.sh` también sobre plantillas y estáticos; enlaces a comercios solo como `href` con `rel="noopener noreferrer"` | T40, T45 |
| RNF-3 Secretos como `podman secret` | `oip_lector_password`, `oip_web_usuarios`, `oip_api_tokens`; CLI que genera las líneas sin escribirlas en disco ni en logs | T41, T45 |
| RNF-4 Datos personales | El rol no lee `client_request`; de un particular solo se muestran los campos guardados de la publicación; el registro de accesos no guarda usuarios intentados ni credenciales | T41, T45 |
| RNF-5 USD, 2 decimales y 1 decimal | CMP-24 y CMP-30; CSV con el valor guardado | T37, T42 |
| RNF-6 Stack sin cambios | FastAPI, Uvicorn y Jinja2 sin extras (DEC-338); Python 3.12; PostgreSQL; Podman y Quadlets | T40 |
| RNF-7 Pruebas, salvo C13 por host | C12 con `@pytest.mark.scenario("C12")` en memoria y en PostgreSQL; C13 (a), (b) y (c) por runbook con evidencia en el PR; además, pruebas automáticas de que toda ruta exige credenciales | T41, T43, T45 |
| RNF-8 Parámetros fuera del código | CTR-13 en el Quadlet; PAR-01 y PAR-02 de la configuración versionada | T40, T45 |

### 12. Estrategia de pruebas

Las escribe quien implementa cada tarea (Copilot) y las revisa Jesús en G4. Ninguna prueba abre una URL ni consulta un comercio.

| Nivel | Qué | Dónde |
|---|---|---|
| Escenario | **C12** con `@pytest.mark.scenario("C12")`: con B1, B2, B5 y B7 guardados (datos de CTR-08 sembrados con los números del REQ), el filtro `NIVEL_ASIGNADO` da B1 y B2 en ese orden; la revisión manual da B5 con `nivel_calculado` Muy recomendable (Amazon); "Solo referencia" da B7; el CSV con ese filtro tiene las mismas filas (en el mismo orden) y las mismas columnas que la tabla. Se corre sobre `ConsultasLecturaMemoria` (CI) y sobre `ConsultasLecturaPostgres` (`integracion`), y de punta a punta por `TestClient` (HTML y CSV) | `tests/test_c12_tablero.py` |
| Escenario (host) | **C13** (a), (b), (c): pasos del runbook con evidencia en el PR (REQ §12; DEC-210). No se marca con `scenario` en pytest | `docs/operacion/runbook.md` |
| Contrato del puerto | La misma batería para los dos adaptadores: filtros (cada uno), orden por omisión, paginación estable con `al`, nada posterior a `al`, vigente con reevaluación posterior a `al`, `TypeError` sin valor, mensajes sin datos | `tests/test_lectura_contrato.py` |
| Unitarias | `formatear_monto` (miles, negativos con U+2212, 4 decimales con `ROUND_HALF_UP` solo al mostrar, `float` rechazado); `Momento` (zona de PAR-01, relativo); textos completos por enum; filtros (código fuera de catálogo, comercio fuera de PAR-02, fechas sin desfase, orden no permitido) sin eco del valor; cursor (ida y vuelta, alterado, `al` distinto); CSV (BOM, cifras como números, `=`, `+`, `-`, `@`, tabulador y retorno neutralizados con apóstrofo, encabezados = CTR-10) | `tests/test_lectura_*.py`, `tests/test_dinero.py` |
| Web | Con `TestClient` y `ConsultasLecturaMemoria`: **toda ruta registrada en la app** (se recorre `app.routes`) responde `401` o `303` sin credenciales, salvo `/entrar` y `/estaticos`; cada negado deja una línea en `oip.acceso` sin token, contraseña ni query; sesión vencida; límite de intentos (`429`); `Origin` ajeno en `POST /entrar` (`403`); cabeceras de seguridad en toda respuesta; `/docs`, `/redoc` y `/openapi.json` dan `404`; errores `problem+json` sin eco; solo `GET` en `/api/v1` (`405` para otros métodos); HTMX: con `HX-Request` devuelve el fragmento, sin él la página completa | `tests/test_web_*.py` |
| Integración | `consulta_vigentes(ahora, {NIVEL_ASIGNADO})` = TAB-12; T27 de B sigue en verde; MIG-0006 sube y baja (la batería de migraciones de B); el rol `oip_lector` lee lo de CTR-15 y **no** puede `INSERT`, `CREATE TEMP TABLE` ni leer `client_request` | `tests/test_lectura_integracion.py`, `tests/test_migraciones_integracion.py` |
| Gates | `ruff`, `pytest`, `check-egress.sh src` (ahora también plantillas y estáticos), `bandit`, `pip-audit`, `openspec validate` | CI (`gates.yml`) |

### 13. Fixtures

- **Sintéticos** (DEC-194), sin consultar ningún comercio. `tests/lectura_datos.py`: constructor que guarda en un `RepositorioMemoria` (y, en integración, en PostgreSQL con el repositorio de B) el producto, la publicación, la observación de la oferta y el `RegistroEvaluacion` de **B1, B2, B5 y B7** con los números del REQ (los mismos que ya prueban las tareas de B), a un instante fijo (`2026-11-18T17:00:00Z`, como B). URLs de ejemplo con dominios de prueba de `tests/fixtures/` o `example.com`.
- Usuarios y tokens de prueba: generados en la prueba con las funciones de CMP-35 sobre archivos temporales (`tmp_path`); ningún hash ni token fijo en el repo.

### 14. Convenciones

- Paquetes: `src/oip/lectura/`, `src/oip/persistencia/lectura/`, `src/oip/web/` (con `plantillas/` y `estaticos/` como datos del paquete en `pyproject.toml`: `[tool.setuptools.package-data] "oip.web" = ["plantillas/*.html", "estaticos/*", "estaticos/fuentes/*"]`).
- Nombres en español, como B. Rutas HTML en español (`/oportunidades`, `/revision-manual`); parámetros de la API en español y `snake_case`.
- Pruebas `tests/test_c12_*.py`, `tests/test_lectura_*.py`, `tests/test_web_*.py` y, por tarea, `tests/test_t<NN>_*.py` como en B.
- Tareas numeradas a continuación de la parte B (**T36** en adelante) e hitos desde **H13**, para que ningún ID se repita entre cambios.
- Commits con `Change: req-2026-0001-c-tablero` y `Refs: #2`.

### 15. Tabla de ADR

| ADR | Tema | Este diseño |
|---|---|---|
| ADR-001 | Python / FastAPI | Respeta (FastAPI llega con la primera superficie HTTP) |
| ADR-005 | Producto ≠ publicación | Respeta (vigente por publicación; artículo = producto) |
| ADR-006, ADR-018 | Oportunidad por margen y por canal; orden por rendimiento | Respeta (solo muestra; orden por rendimiento dentro del nivel) |
| ADR-009, ADR-019 | Tienda física, viaje, confianza | Respeta (muestra la confianza guardada; el viaje es del segundo cambio) |
| ADR-012 | Telegram + tablero, guía de estilo | Respeta (el tablero sigue la guía; Telegram es del segundo cambio). Que el tablero sea la UI propia y no Metabase lo decide DEC-336, que cambia el texto de la arquitectura §9.1 sin tocar el ADR |
| ADR-013 | PostgreSQL + TimescaleDB | Respeta (solo lectura; sin agregados nuevos) |
| ADR-014, ADR-025 | Podman rootless + Quadlets en Rocky | Respeta (`oip-web.container`) |
| ADR-017, ADR-022, ADR-024 | La casa nunca consulta comercios; Core sin spiders; firewall | Respeta (sin clientes HTTP; gate ampliado) |
| ADR-027 | Contratos versionados | Respeta (no cambia el contrato de ingesta) |
| ADR-028 | Migraciones versionadas | Respeta (MIG-0006 con reversión y prueba) |
| ADR-002, 003, 004, 007, 008, 010, 011, 015, 016, 020, 021, 023, 026 | Adquisición, referencias, cola, IA | No aplican |

**Ningún ADR se toca.** No hace falta `oip-arquitecto` (DEC-172).

### 16. Seguridad

Todo este cambio es **cambio de seguridad** (primera superficie de red): lleva revisión independiente antes de G4 de T41 y T45.

| Tema | Regla |
|---|---|
| Modo local | En la PC de Jesús o en una laptop de pruebas, el tablero corre igual (`oip web` o el Quadlet sin *drop-in*) y se abre en `http://127.0.0.1:8000` desde esa misma máquina, sin VPN, con `OIP_WEB_AVISO=desarrollo` y las mismas credenciales. Desde otra máquina de la casa, por túnel SSH. El tablero solo lee la base: no consulta comercios |
| Red | `oip-web` publica `127.0.0.1:8480` en el Quadlet del repo (puerto del host; el 8000 del servidor lo usa otro servicio, T45; dentro del contenedor, 8000); la dirección de la VPN se agrega en el servidor con un *drop-in* (`oip-web.container.d/vpn.conf`), nunca `0.0.0.0`; la única puerta a la red es el puerto UDP de WireGuard (DEC-178, DEC-339). Desde internet no hay respuesta (C13 a) |
| Autenticación | CTR-12; toda ruta salvo `/entrar` y `/estaticos` |
| Base | Rol `oip_lector` (CTR-15); `REVOKE ... FROM PUBLIC` (cierra el pendiente de la nota del Inc. 1) |
| Escritura | Solo `GET` (más `POST /entrar`, `/salir` y `/tema`, que no escriben en la base) y rol de solo lectura. *Precisión de DEC-361:* los `POST` de Configuración guardan con el rol `oip_config`, que solo inserta en `config_version` y `config_change` (§17). La API sigue solo con `GET` |
| HTML | Escape automático de Jinja2 (los títulos y enlaces vienen de los comercios: no son confiables); enlaces solo `http`/`https` con `rel="noopener noreferrer"` y `target="_blank"` |
| Cabeceras | `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Cache-Control: no-store` en respuestas con datos, `X-Robots-Tag: noindex` |
| CSV | Celdas de texto que empiezan con `=`, `+`, `-`, `@`, tabulador o retorno llevan un apóstrofo delante; las cifras se escriben como números |
| Errores y logs | Sin SQL, URL, valores ni trazas al usuario (DEC-181); `oip.acceso` sin credenciales |
| Salud | `HealthCmd` del Quadlet abre un socket TCP a `127.0.0.1:8000` con Python (sin cliente HTTP, sin ruta abierta) |
| Comercios | Sin clientes HTTP; ningún dominio de comercio en `src/` (Python, plantillas, CSS ni JS) |
| Datos personales | R-20: el rol no lee `client_request`; un particular solo con su publicación |

### 17. Rediseño y Configuración (T79; DEC-360 a DEC-363)

El tablero de T36 a T48 enseñaba los datos; este paso lo convierte en la herramienta con la que Jesús decide y calibra. Son tres cosas que se apoyan: pantallas nuevas (DEC-360), los valores de las reglas a la vista y editables (DEC-361) y las ofertas al día con esos valores (DEC-362). **El motor no cambia sus reglas:** `oip.evaluacion` gana `con_otra_configuracion`, que repite el cálculo con otros valores; el campo `recalculado_en` de la entrada, que solo se escribe en esas evaluaciones (CTR-06 de la parte B), y dos nombres propios (`cumple_umbral` y `diarias_del_habitual`) para cuentas que ya hacía, para que el Detalle use las mismas.

**Componentes:**

| ID | Componente (ruta) | Hace | No hace |
|---|---|---|---|
| CMP-85 | `oip/web/vistas/inicio.py`, `oip/web/vistas/_motivos.py` | Pantalla Inicio (`/`): junta lo que ya muestran las demás, con lo más urgente primero. Por qué no conviene una oferta, en palabras: también en Oportunidades y en el Detalle | Calcular montos o reglas |
| CMP-86 | `oip/web/barras.py` | Geometría de la cascada de la ganancia, la del viaje y la escalera de precios, a partir de cifras guardadas | HTML; montos nuevos |
| CMP-87 | `oip/lectura/requisitos.py` | "Qué pide cada nivel": los mínimos de la configuración **con la que se evaluó** y si la oferta los cumple, con la comparación del motor. A una sin historial suficiente, cuántos precios de días anteriores lleva de los que se piden | Volver a asignar el nivel |
| CMP-88 | `oip/configurable/catalogo.py` | Qué parámetros se cambian desde el tablero: nombre, qué cambia si se mueve, unidad y límites, en 13 secciones (12 hasta T83) | Guardar; HTML |
| CMP-89 | `oip/configurable/edicion.py` | Del formulario a una `ConfiguracionVersionada`: valida cada campo, los niveles en orden y el esquema del archivo | Repetir lo escrito en un error |
| CMP-90 | `oip/configurable/cambios.py` | Qué cambió entre dos versiones, en palabras | Mostrar el chat de Telegram o el equipo autorizado (DEC-211) |
| CMP-91 | `oip/configurable/impacto.py` | Vuelve a calcular las vigentes sin guardar nada y cuenta cuántas suben, bajan y llegarían como aviso. Hasta 3 s; si no alcanza, dice cuántas revisó | Guardar evaluaciones |
| CMP-92 | `oip/configurable/recalculo.py` | El mismo cálculo, guardado: lo corre `oip-ingesta` hasta 20 s por vuelta y anota el avance | Consultar comercios; leer datos nuevos |
| CMP-93 | `oip/persistencia/configurable/` | `RepositorioCambios` (CTR-36) en memoria y en PostgreSQL, con la misma batería de contrato | Decidir |
| CMP-94 | `oip/configurable/servicio.py` | Lo que piden las pantallas: proponer, medir, guardar, volver, buscar e historial | HTTP; plantillas |
| CMP-95 | `oip/configurable/vigente.py` | Entrega a cada servicio la versión activa de la base sin reiniciarlo | Detener un servicio: si la base falla o la versión no le sirve, sigue con la anterior y lo registra |
| CMP-96 | `oip/web/vistas/configuracion.py` | Las pantallas de Configuración (`GET` y `POST`) | Reglas |
| CMP-97 | `oip/configurable/archivo.py` | Qué valores del tablero perdería un archivo y cómo unirlos | Guardar sin avisar |

**Contrato CTR-36, cambios de configuración:**

| Parte | Definición |
|---|---|
| Puerto | `RepositorioCambios` (`Protocol`): `puede_guardar`; `activa(instante)`, `version(id)`, `historial(instante, maximo)`, `cambio(id)`; `guardar(configuracion, CambioNuevo, ahora)`, que levanta `BaseCambiada` si la activa ya no es la que se veía y `NoSePuedeGuardar` sin permiso de escribir; `anotar_avance(id, Avance)`; `ofertas(instante)` y `contextos(ids)` para volver a calcular |
| TAB-01 | Cada cambio es una fila nueva de `config_version`: `source_file = 'tablero'`, `version = 'AAAA-MM-DD.T<n>'` (n = el id de la versión que se veía, más 1) y el contenido completo. Nunca se edita ni se borra |
| TAB-32 `config_change` | `config_version_id` (PK), `base_version_id`, `kind` (`CAMBIO` \| `REGRESO`), `restored_version_id`, `author` (el usuario de la sesión), `note` (hasta 500 letras), `created_at`, `recalculates`, `recalc_total`, `recalc_done`, `recalc_changed`, `recalc_finished_at`. Se guarda en la misma transacción que su versión |
| MIG-0013 `0013_configuracion` | Crea TAB-32 y el rol `oip_config`: `NOLOGIN` hasta instalarlo, `CONNECTION LIMIT 2`, `statement_timeout` de 5 s y solo `SELECT` e `INSERT` en `config_version` y `config_change`. `oip_ingesta` puede leer TAB-32 y actualizar **solo** sus cuatro columnas de avance; `oip_lector`, leer `config_change` y `worker_heartbeat` |
| Entorno | `OIP_CONFIG_DATABASE_URL` (sin contraseña) y el secreto `oip_config_password`. Sin esa variable, Configuración se ve pero no se guarda |
| Rutas | `GET /configuracion` (índice y buscador), `/configuracion/{seccion}`, `/configuracion/historial`, `/configuracion/historial/{id}` y `/configuracion/avance`. `POST /configuracion/{seccion}/vista-previa` (no guarda), `/configuracion/{seccion}` y `/configuracion/regresar` |
| Respuestas | `303` al guardar; `422` con los errores junto a su campo; `409` si alguien guardó antes, con lo escrito y los valores nuevos; `403` con un token de la API, con otro `Origin` o sin permiso de guardar |
| CLI | `oip config cargar` se detiene si el archivo pisaría valores del tablero; `--conservar-tablero` los deja encima; `--descartar-tablero` usa solo el archivo; `oip config exportar` imprime la activa en YAML (CTR-07 de la parte B) |

**Guardar un cambio y ver las ofertas al día:**

```mermaid
sequenceDiagram
    actor J as Jesús
    participant W as CMP-96 pantallas (oip-web)
    participant S as CMP-94 servicio
    participant B as TAB-01 y TAB-32
    participant I as CMP-92 recálculo (oip-ingesta)
    J->>W: cambia un campo (HTMX)
    W->>S: proponer(sección, versión que veía, lo escrito)
    S->>S: valida (CMP-89) y mide el impacto (CMP-91), sin guardar
    S-->>J: "3 suben de nivel, 1 baja, 2 llegarían como aviso"
    J->>W: Guardar
    W->>B: versión nueva y su cambio, como oip_config
    alt otra pestaña guardó antes
        B-->>J: 409 con lo escrito y los valores nuevos; nada se pisa
    else
        B-->>J: 303 a la sección, con "Deshacer"
        loop cada vuelta de oip-ingesta, hasta 20 s
            I->>B: vigentes con sus mismos datos; guarda solo las que cambian
            I->>B: avance (12 de 32)
        end
    end
```

**Reglas:**

- **Los valores de la base mandan.** `oip-web` revisa la versión activa cada 15 s (y al guardar), `oip-avisos` y `oip-ingesta` al empezar cada vuelta. El archivo solo vale si la base no tiene ninguna versión.
- **Nada se pierde:** deshacer y volver guardan otra versión; un archivo no pisa el tablero en silencio.
- **Lo que se ve antes es lo que queda después:** la vista previa y el recálculo usan la misma función, `con_otra_configuracion`, sobre la entrada guardada (`input_snapshot`).
- **La antigüedad de los datos no cambia por recalcular:** se mide contra la lectura original, así que lo que se mueve es efecto del valor y no de las horas.
- **Los avisos no se repiten:** una oferta ya avisada solo vuelve a avisar si sube de nivel.
- **Lo guardado se sigue leyendo (DEC-363):** cada evaluación y cada versión llevan la configuración como era ese día. Un parámetro opcional que se agregó después falta en ellas y se lee como no escrito; al volver a una versión vieja, ese parámetro se queda como está. Una que de verdad no se pueda leer se cuenta aparte y no detiene a las demás.
- **Qué recalcula:** todo lo que entra en la evaluación. No recalculan la búsqueda (`acquisition`), los avisos (`alerts`), las búsquedas de clientes (`client_search`), los viajes (`trips`) ni las tiendas, salvo su tope de piezas.
- **Qué no se cambia aquí:** cómo se consulta un comercio (G5; encender y apagar los preparados sí, §18), la fase, el equipo autorizado, el ritmo y los bloqueos del Worker, el chat y los reintentos de Telegram, la zona horaria, la moneda y las versiones de las RN.

**Lectura (precisa CTR-08 y CTR-11).** `titulo` y `categoria` en las filas y los detalles, también en el JSON de la API; `id_producto` y `datos_de` en el detalle; `producto`, `nivel` y `motivo_principal` en las evaluaciones de una carga; `Resumen.por_nivel`; y, en el puerto, `hoy(al) -> Hoy`, que usa solo Inicio, y `no_convienen(al) -> NoConvienen`, de Inicio y Oportunidades: cuántas da `FiltroEvaluaciones.no_convienen()` y cuántas tienen cada motivo (las dos, sin ruta en la API). La batería de contrato lo prueba en los dos adaptadores.

**Pantallas.** La guía de estilo v1.5 fija los tokens, los componentes, el teléfono, la tableta (tarjetas por debajo de 1,100 px) y el modo oscuro. Las vistas pasan de un módulo a un paquete (`oip/web/vistas/`, una por pantalla). HTMX sigue siendo el único JavaScript: menús, tarjetas, tooltip de la gráfica y barra de guardar son HTML y CSS, y sin scripts todo se puede usar.

**Seguridad (precisa §16).** Lo que se agrega es escribir configuración, y va acotado en cuatro capas: sesión de usuario (un token solo lee), mismo `Origin` y cookie `SameSite=Strict`, un rol que solo inserta en dos tablas y la validación completa del esquema en el servidor. La autoría sale de la sesión, nunca del formulario. Las secciones no enseñan secretos, el chat de Telegram ni el equipo autorizado, tampoco en el historial.

**Pruebas:** `tests/test_t79_*.py` (catálogo, edición, cambios e impacto, repositorio en los dos adaptadores, servicio, servicios sin reiniciar y avisos, migración y permisos, pantallas de Configuración, Inicio, lectura, contraste de los colores y lo guardado con cada forma que ha tenido la configuración), más las de pantalla ya existentes con el HTML nuevo.

### 18. Encender y apagar comercios (T83; DEC-367)

Sección nueva **Comercios** del catálogo (CMP-88), en el tema "Qué se busca". No hay contrato, tabla ni rol nuevos: guarda por el mismo camino de §17 (CTR-36, `oip_config`).

| Pieza | Comportamiento |
|---|---|
| `catalogo.esta_preparado` | Un comercio está preparado si tiene `tracking.sources` o, para la ficha de Amazon, `amazon.source`. Solo esos llevan `active` y `terms_reviewed_on` |
| `edicion.editar(hoy=…)` | Encendido sin fecha de términos, o con una fecha futura: error en su campo. `_ajustar` pone `access_mode: api` a todo comercio encendido con servicio externo |
| `Seccion.regresa` | En falso para Comercios: `con_los_valores_de` no toca sus valores y la pantalla no ofrece "Deshacer" |
| `impacto.mueve_la_evaluacion` | `active`, `access_mode` y `terms_reviewed_on` no recalculan ofertas; `chain` sí |
| Vista previa | Qué se enciende o se apaga, y las consultas de SerpApi al día (suma de `daily_cap` de los encendidos) y al mes, contra las 250 del plan gratis |

El planificador lee la configuración activa en cada vuelta (§17): apagado, no crea ni entrega trabajos de ese comercio; lo ya descubierto se queda.

### 19. Compras y ventas (T85; DEC-370)

| ID | Pieza | Qué hace |
|---|---|---|
| CMP-101 | `oip/registros/compras.py` | Puro: revisa lo escrito, reparte lo pagado entre las piezas y compara lo real con lo calculado. Las partes son diferencias de acumulados redondeados: al vender todo suman lo pagado |
| CMP-102 | `oip/persistencia/compras/` | `RepositorioCompras` (CTR-38) en memoria y PostgreSQL |
| CMP-103 | `oip/persistencia/lectura/_compras.py` | `compras(al) -> Compras` y `oferta(id, al)` en el puerto de lectura, para los dos adaptadores |
| CMP-104 | `oip/web/vistas/compras.py` y plantillas | `/compras`, `/compras/nueva`, `/compras/{id}` y sus vistas previas; "Ya lo compré" en el Detalle; bloque en Inicio; `GET /api/v1/compras` en JSON y CSV |

- **CTR-38:** `comprar`, `vender`, `quitar_compra` y `quitar_venta`, cada uno en una transacción y con un candado por compra: dos ventas a la vez no pasan de lo comprado (`NoAlcanzan`). El `id` lo pone el formulario: enviarlo dos veces guarda una vez, y dos ventas iguales el mismo día son dos. `corrige` quita y guarda juntos.
- **TAB-33 `purchase`:** `evaluation_id`, `units`, `total_paid`, `purchased_on`. **TAB-34 `purchase_sale`:** `purchase_id`, `channel`, `units`, `unit_price`, `selling_costs`, `sold_on`. Las dos llevan `recorded_at/by` y `removed_at/by`.
- **TAB-09:** cada venta crea su `load_run` (archivo `tablero`) y su `opportunity_outcome` con el `id` de la venta y el costo de compra por pieza. El motor no cambia.
- **MIG-0016 `0016_compras`:** crea las tablas; `oip_config` lee y agrega en ellas, solo cambia `removed_at` y `removed_by`, y en TAB-09 agrega y quita sin poder leer más que el `id`; `oip_lector` las lee. Bajarla borra las compras y deja los resultados reales.
- **Límites:** solo se registra lo que OIP evaluó. Una evaluación rechazada no tiene cuenta con qué comparar, así que no ofrece el botón.

### 20. Venta local desde el tablero (T89; DEC-374)

| ID | Pieza | Qué hace |
|---|---|---|
| CMP-105 | `oip/registros/locales.py` | Puro: revisa el estimado y el anuncio tal como se escribieron |
| CMP-106 | `oip/persistencia/locales/` | `RepositorioLocales` (CTR-39) en memoria y PostgreSQL |
| CMP-107 | `oip/configurable/locales.py` y `reevaluacion.con_otros_precios_locales` | `medir` (vista previa, sin guardar) y `RecalculadorLocal`, un paso de la vuelta de `oip-ingesta` antes del recálculo por configuración |
| CMP-108 | `oip/web/vistas/locales.py` y plantillas | `/articulos/{id}/venta-local`, `/venta-local/anuncio`, sus vistas previas y la banda del recálculo; entradas desde la ficha, el Detalle y el motivo que lo pide |

- **CTR-39:** `guardar` y `quitar`, cada uno en una transacción y con un candado por artículo; `pendientes`, `vigentes` y `marcar`, para el recálculo. El `id` lo pone el formulario: enviarlo dos veces guarda una vez y, si trae otros datos, `YaSeUso` (volver atrás en el navegador no pierde un cambio en silencio).
- **TAB-35 `local_price`:** `product_id`, `kind` (`local_estimate` o `local_comparable`), `condition`, `price`, `currency`, `exchange_rate`, `city`, `sold`, `date`, `recorded_at/by`, `removed_at/by` y `recalculated_at` (nulo: falta recalcular).
- **TAB-09:** cada precio crea su `load_run` (archivo `tablero`) y su `local_estimate` o `local_comparable` con el mismo `id`; quitarlo borra ese renglón. El motor no cambia.
- **Recálculo:** la oferta conserva sus datos y su `instante`; cambian los estimados, los comparables y la configuración activa. Se guarda aunque el resultado sea igual, para que un cambio de configuración posterior ya use esos precios; si la vigente ya los tenía, no. Un precio que se quita mientras se calcula sigue pendiente. Una oferta evaluada en ese mismo instante espera a la siguiente vuelta.
- **Lectura:** `capturas` agrega `del_tablero` a cada estimado y comparable, `por_recalcular` y `ultimo_tipo_de_cambio`; también salen en `GET /api/v1/articulos/{id}/capturas`.
- **MIG-0018 `0018_precios_locales`:** crea la tabla; `oip_config` la lee, agrega y solo cambia `removed_at`, `removed_by` y `recalculated_at`, y en TAB-09 agrega y quita sin leer más que el `id`; `oip_ingesta` la lee y anota `recalculated_at`; `oip_lector` la lee. Bajarla deja los precios vigentes en TAB-09. Va sobre `0017_reanudar_comercio`.

### 21. Reanudar un comercio en pausa (T90; DEC-375)

| ID | Pieza | Qué hace |
|---|---|---|
| CMP-109 | `oip/persistencia/adquisicion/reanudar.py` | `RepositorioReanudar` (CTR-40) en memoria y PostgreSQL |
| CMP-110 | `oip/web/vistas/pausas.py` y plantilla | `GET /pausas` y `POST /pausas/reanudar`; enlaces en Inicio, Configuración › Comercios y el aviso 🛑 |

- **CTR-40:** `reanudar(comercio, inicio, quien, ahora) -> bool`. Un solo `UPDATE` de `authorized_at` y `authorized_by` en TAB-23, con la condición de `Pausa.vigente`: `False` si esa pausa no existe, ya terminó o ya se autorizó, sin cambiar quién ni cuándo.
- **Lectura:** `Hoy.pausas` trae además el inicio, la tasa, si el comercio está encendido y lo que duraría la pausa siguiente (`pausas.duracion_si_repite`, la misma escalera con que decide CMP-60).
- **MIG-0017 `0017_reanudar_comercio`:** solo permisos de `oip_config` sobre `retailer_pause`: leer `retailer`, `started_at`, `until` y `authorized_at`, y cambiar `authorized_at` y `authorized_by`. Bajarla no borra lo autorizado.
- `oip-ingesta` no cambia: lee las pausas en cada vuelta y las consultas anteriores a la reanudación ya no cuentan en la tasa.

### 22. La PC se ajusta desde el tablero (T93; DEC-378)

| ID | Pieza | Qué hace |
|---|---|---|
| CMP-111 | `oip/adquisicion/equipo.py` | Lo que la PC debe usar según la configuración activa, si ya lo tomó y qué día se acaban las consultas |

- **Sección "Tu PC"** (`/configuracion/pc`): los tres valores de `acquisition.worker` con el historial, deshacer y vista previa de siempre, y arriba lo que la PC reporta.
- **CTR-24 v1.4, `POST /v1/ajustes`** (mismo token): el Worker manda `{"consultas": {"dia", "usadasHoy", "usadasMes", "diario", "clientes", "mensual"} | null, "horario": {"desde", "hasta"} | null}` y recibe `{"consultas": {"diario", "clientes", "mensual"} | null, "horario": {"desde", "hasta"} | null}`. `null` (también en `mensual`) = la PC conserva lo suyo. `hasta` es excluida; 24 = medianoche.
- **TAB-36 `worker_report`:** un solo renglón, el último reporte. Sin IP ni nombre del equipo.
- **MIG-0019 `0019_reporte_worker`:** crea la tabla; `oip_ingesta` la escribe y `oip_lector` la lee.

## Risks / Trade-offs

- **R-C1:** el REQ v2.10 nombra a Metabase (§3.3 punto 5, §6, §8, §10). DEC-336 lo resuelve sin nueva versión; el REQ se actualiza después, solo si hace falta. El acceso del REQ §10 ("usuario de Metabase") se lee como "usuario del tablero".
- **R-C2:** el desglose recalculado al leer (DEC-340) repite una suma del motor fuera de él; se mitiga mostrándolo solo si cuadra, y T46 lo prueba con B1 y B2.
- **R-C3:** la consulta de vigentes con cualquier resultado necesitará índice con el volumen de la parte A.
- **R-C4:** primera superficie de red del Core: revisión independiente de seguridad; C13 por runbook.
- **Sesión en memoria:** un reinicio cierra las sesiones y obliga a un solo proceso de Uvicorn. Aceptable para uno a tres usuarios; si algún día hay varios procesos, la sesión pasa a la base (escritura) o a una cookie firmada.
- **HTTP dentro de la VPN:** WireGuard cifra el túnel; la cookie no lleva `Secure`. Si algún día hay acceso fuera de la VPN, HTTPS es obligatorio antes.
- **Paginación por desplazamiento:** estable porque el instante está fijo; con volúmenes grandes (parte A) conviene cursor por clave.

## Migration Plan

1. `MIG-0006` con el contenedor `oip-migraciones` (runbook §1.5), después del respaldo de siempre.
2. Runbook "Tablero y API": crear los tres secretos, poner `LOGIN` y la contraseña a `oip_lector` leyendo su secreto dentro de `oip-db`, instalar `oip-web.container`, el *drop-in* de la VPN y la regla de firewalld (DEC-339).
3. Prueba de host C13 (a), (b), (c) con evidencia en el PR de T45.
4. Con este cambio en `main` y C13 aprobado, se apaga el puente de Metabase (DEC-336): `demo/inc1.sh borrar` y la nota del Inc. 1 actualizada.

Vuelta atrás: detener `oip-web`, `alembic downgrade 0005` (devuelve los permisos de `PUBLIC`), borrar los secretos.

## Open Questions

Todas las decisiones de diseño están tomadas (DEC-335 a DEC-342; DEC-356 a DEC-358 y DEC-360 a DEC-363 para lo que vino después). Pendientes que no bloquean:

- Índice para la consulta de vigentes con el volumen de la parte A (R-C3).
- "Cuánto le falta" a una revisión manual: se muestran los datos usados, sin afirmar un conteo (mapa §7 punto 5); guardarlo es un cambio del motor.
- Seguimiento (vista, comprada, descartada) y notas: después del MVP, con protección CSRF (mapa §7 punto 7).
