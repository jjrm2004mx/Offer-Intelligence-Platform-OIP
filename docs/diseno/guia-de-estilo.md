# Guía de estilo — OIP

**Qué es:** la guía de estilo que pide `flujo-general.md` §12.1. La citan `oip-analista` y `oip-disenador` en cada propuesta con interfaz, `oip-developer` al construir y `oip-tester` al verificar.
**Versión:** 1.5 — 2026-12-23 (DEC-360: rediseño de todas las pantallas, §1 a §9; DEC-361: componentes de Configuración, §6.1) · 1.4 — 2026-12-18 (DEC-358: color de marca, §2.4) · 1.3 — 2026-12-17 (DEC-355: 🛑 del descubrimiento detenido, §10.1) · 1.2 — 2026-12-16 (DEC-351: 🔎 de la búsqueda por artículo, §10.1) · 1.1 — 2026-12-06 (DEC-342) · **Estado:** VIGENTE (aprobada por Jesús en DEC-184 a DEC-190; las "Propuesta" de este documento quedaron decididas allí)
**Origen:** el sistema visual de `prometheus-automation-shopper`, tomado de su **código** y no de sus `.md`. De él quedan la tipografía, los tokens como único lugar del color y las reglas de accesibilidad. Desde la v1.5 OIP tiene identidad propia (DEC-360): menú lateral índigo, superficies claras y componentes hechos para decidir con números. Los valores heredados de las versiones 1.0 a 1.4 quedan en el historial de git.
**Alcance por incremento:**

- **Inc. 1:** solo aplica el **§10, avisos de Telegram**, porque el tablero es Metabase.
- **Inc. 2:** con interfaz propia, aplica todo.

**Tecnología:** las pantallas usan FastAPI, Jinja2 y HTMX (DEC-337, DEC-338), con una sola hoja, `src/oip/web/estaticos/oip.css`. Los tokens son variables CSS y servirían igual con otra tecnología. Esta guía describe lo que esa hoja hace: si cambia una, cambia la otra.
**Convención de certeza (§10 a §12):** **Verificado** = así está en el código del shopper · **Propuesta** = nuevo para OIP.

---

## 1. Principios

| # | Principio | Porqué |
|---|---|---|
| E-1 | **El color tiene tres trabajos y ninguno más:** la **marca** (índigo) dice qué se toca, dónde estás y qué tan alto es el nivel; el **estado** (verde, ámbar, rojo y azul) dice cómo va algo; las **series** distinguen comercios en la gráfica | Si todo tiene color, nada destaca. Hasta la v1.3 la base era monocroma (DEC-185); Jesús pidió color y lo precisaron DEC-358 y DEC-360 |
| E-2 | **Ningún color literal en el código**: todo pasa por tokens | El modo oscuro y los ajustes de la paleta cambian en un solo lugar: el bloque `:root` de `oip.css` |
| E-3 | **El estado nunca se comunica solo con color**: siempre lleva texto y, si ayuda, un ícono | Daltonismo, pantallas al sol en la tienda física y capturas en blanco y negro |
| E-4 | **Cifras tabulares y alineadas a la derecha** | OIP es un producto de números |
| E-5 | **Accesibilidad no negociable**: contraste AA (≥ 4.5:1 en texto), foco visible, zoom nunca bloqueado, respeto a `prefers-reduced-motion` | Lo comprueba `tests/test_t79_colores.py` con los tokens de verdad |
| E-6 | **Primero el teléfono** en todo lo que se usa fuera de casa: avisos, oportunidad, visita a tienda y búsqueda por artículo | El dueño decide en la tienda, en la garita o en el auto |
| E-7 | **Primero la respuesta, luego la cuenta.** Cada pantalla abre con la cifra o la frase que decide; el cálculo, las fuentes y lo técnico van abajo o plegados | Se entra a OIP a decidir si se compra, no a leer un expediente (DEC-360) |
| E-8 | **Antes de guardar se ve qué pasaría, y después se puede volver** | Un porcentaje mal puesto cambia qué se compra; ver el efecto y poder deshacer quita el miedo a moverlo (DEC-361) |
| E-9 | **Sin scripts también funciona.** HTMX mejora la misma página: filtros, orden, "Ver más" y guardar son enlaces y formularios normales | La CSP no deja scripts en línea y una red mala no debe dejar una pantalla a medias |

---

## 2. Tokens

Viven solo en el bloque `:root` de `src/oip/web/estaticos/oip.css`, cada uno con su valor claro y su valor oscuro juntos en `light-dark()`. Las tablas dan los valores en HSL. Los contrastes son el cálculo WCAG de esos mismos valores y los repite `tests/test_t79_colores.py`.

### 2.1 Superficies y texto (DEC-360)

| Token | Claro | Oscuro | Uso |
|---|---|---|---|
| `--background` | `225 35% 97%` | `228 26% 8%` | Fondo de la página |
| `--surface` | `0 0% 100%` | `228 22% 12%` | Tarjetas, tablas, campos y menús |
| `--surface-2` | `225 34% 96%` | `228 20% 15%` | Encabezado de tabla, insignia neutra, notas |
| `--accent` | `226 65% 97%` | `228 26% 17%` | Fondo al pasar el ratón |
| `--foreground` | `228 34% 13%` | `225 22% 93%` | Texto principal |
| `--text-secondary` | `225 14% 34%` | `225 14% 75%` | Texto de apoyo |
| `--text-tertiary` | `225 11% 42%` | `225 11% 63%` | Etiquetas, ayudas y horas |
| `--border` | `225 22% 89%` | `228 16% 21%` | Divisores y borde de tarjeta |
| `--border-fuerte` | `225 14% 55%` | `228 12% 48%` | Borde de lo que se puede escribir o elegir (≥ 3:1) |

Contraste, claro / oscuro: `foreground` sobre el fondo 15.90 / 15.80 y sobre `surface` 17.18 / 14.48; `text-secondary` sobre `surface` 7.95 / 8.96; `text-tertiary`, en su peor caso, 5.22 (sobre `surface-2`) / 5.53 (sobre `accent`); `border-fuerte` sobre `surface` 3.71 / 3.60.

### 2.2 Estado

Cada estado tiene tres pasos: el **fuerte** para texto, ícono y borde; el **suave** (`-soft`) para el fondo de la insignia o del mensaje, y el **medio** (`-media`) para rellenar una barra que lleva su cifra al lado.

| Token | Claro (fuerte · suave · medio) | Oscuro (fuerte · suave · medio) | Contraste sobre `surface` / sobre su suave (claro · oscuro) | Significado |
|---|---|---|---|---|
| `--success` | `152 72% 25%` · `150 50% 93%` · `152 48% 45%` | `150 52% 58%` · `152 38% 14%` · `152 45% 42%` | 6.32 / 5.64 · 8.60 / 6.97 | Ganancia, confirmado, confianza Alta, buena calidad del precio, guardado |
| `--warning` | `28 90% 31%` · `40 94% 92%` · `35 90% 50%` | `36 92% 64%` · `34 52% 14%` · `36 80% 50%` | 6.38 / 5.70 · 9.54 / 8.04 | Requiere atención: revisión manual, confianza Media, existencia limitada, cuestionable |
| `--danger` | `0 68% 42%` · `0 78% 96%` · `0 65% 58%` | `0 86% 73%` · `0 42% 16%` · `0 60% 55%` | 6.57 / 5.79 · 6.76 / 6.24 | Bloqueo o pérdida: fuente pausada, agotado, confianza Baja, descartada, valor que no se puede guardar |
| `--info` | `206 84% 31%` · `206 84% 95%` · — | `204 82% 70%` · `206 48% 16%` · — | 7.44 / 6.64 · 8.59 / 7.22 | Dato informativo: estimado, simulado, trabajo en curso, modo desarrollo |

Regla: el color de estado **solo** aparece en insignias, íconos, cifras de ganancia o pérdida, barras y mensajes. **Nunca** en fondos de sección ni en botones principales. `--success-media` y `--warning-media` no llegan a 3:1 sobre blanco, así que nunca van sin su cifra escrita al lado.

### 2.3 Implementación

```css
:root {
  color-scheme: light dark;
  --surface: light-dark(hsl(0 0% 100%), hsl(228 22% 12%));
  /* … cada token, una sola vez, con sus dos valores */
}
:root[data-tema="claro"] { color-scheme: light; }
:root[data-tema="oscuro"] { color-scheme: dark; }
```

- **Un solo punto de escritura:** el selector de tema del menú (`POST /tema`) guarda la preferencia en una cookie y el servidor escribe `data-tema` en `<html>`. Sin preferencia manda el sistema (DEC-188).
- **Transparencias:** con `color-mix(in srgb, var(--token) 40%, transparent)`; nunca un color nuevo.
- **Íconos:** una tira SVG (`iconos.svg`, de Lucide) usada como máscara, así que toman el color del texto. La arma `scripts/armar_iconos.py` y se usan con la macro `icono("nombre")`.

### 2.4 Color de marca y menú lateral (DEC-358, DEC-360)

| Token | Claro | Oscuro | Uso |
|---|---|---|---|
| `--primary` / `--primary-foreground` | `226 70% 45%` / `0 0% 100%` | `226 92% 76%` / `228 50% 10%` | Botón principal, enlaces, elección activa, "Comprar ya" |
| `--primary-fuerte` | `226 72% 36%` | `226 95% 84%` | El mismo botón o enlace al pasar el ratón |
| `--marca-suave` | `226 88% 96%` | `227 42% 19%` | Fondo de lo elegido: pestaña, opción, renglón y campo cambiado |
| `--marca-media` | `226 70% 89%` | `227 38% 30%` | Riel de las barras y costos en la cascada |
| `--nivel-2` | `226 55% 56%` | `226 62% 64%` | Relleno de "Muy recomendable" |
| `--encabezado` / `--encabezado-texto` | `228 48% 15%` / `0 0% 100%` | `228 30% 10%` / `225 25% 96%` | Menú lateral y pantalla de entrar |
| `--encabezado-activo` / `--encabezado-tenue` | `227 44% 25%` / `226 35% 80%` | `227 34% 20%` / `226 18% 74%` | Pantalla en la que estás; las demás |
| `--encabezado-acento` / `--encabezado-borde` | `226 95% 76%` / `228 48% 15%` | `226 92% 76%` / `228 16% 18%` | Marca de la pantalla activa; línea del menú en oscuro |

Contraste, claro / oscuro: `primary` sobre `surface` 7.55 / 7.18 y sobre `marca-suave` 6.63 / 6.25; texto sobre `primary` 7.55 / 7.74 y sobre `nivel-2` 4.72 / 5.30; texto del menú 16.84 / 16.47 y enlaces tenues 9.55 / 9.03.

Regla: el índigo es de **marca**, no de estado; no sustituye a los colores de §2.2.

### 2.5 Series de la gráfica (DEC-360)

`--serie-1` a `--serie-6`: índigo, naranja, turquesa, ocre, rosa y verde, en ese orden. Todas ≥ 3:1 sobre `surface` en los dos temas y separadas para daltonismo. Se asignan **por comercio** y no por lugar: si un filtro quita uno, los demás no cambian de color. Cada serie lleva además su propio trazo (E-3) y las líneas de referencia van en gris y punteadas, con nombre y cifra.

### 2.6 Medidas

| Token | Valor | Uso |
|---|---|---|
| `--radius` | `0.875rem` | Tarjetas, tablas, estados vacíos |
| `--radius-chico` | `0.625rem` | Botones, campos, íconos de producto y renglones del menú |
| `--sombra-tarjeta` | Dos capas muy suaves | Lo que está sobre el fondo |
| `--sombra-flotante` | Dos capas más marcadas | Lo que tapa: menús, tooltip, barra de guardar |

---

## 3. Tipografía

**Familia:** Inter variable, **servida por OIP** (`/estaticos/fuentes/`, subconjunto latino), con la pila de respaldo `-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif`. El subconjunto no trae `→`: las flechas son íconos.

| Texto | Tamaño · peso | Uso |
|---|---|---|
| Cifra de portada | 48 px (40 en teléfono) · 650 | La ganancia posible de Inicio |
| `h1` | 26 px (24 en teléfono) · 650 · −0.024em | Título de la pantalla, uno solo |
| `.cifra-valor` | 24 px · 650 · −0.03em · tabular (la principal, 34 px) | Cifras que deciden: ganancia, precio, descuento |
| `h2` | 17 px · 650 | Bloques de una pantalla |
| `h3` | 15 px · 650 | Tarjetas dentro de un bloque |
| Texto base | 15 px · 400 · interlínea 1.5 | Frases y ayudas principales |
| `.body-sm` | 14 px · `text-secondary` | Descripciones |
| `.data` / `.data-strong` | 14 px · 400 / 600 · tabular | Celdas y cifras en listas |
| `.cifra-nota`, `.data-xs`, encabezados de tabla | 12.5 px · 400 a 600 · tabular | "hace 3 h", tienda, unidades |
| Insignia | 12 px · 600 | §6 |

Nada va en mayúsculas sostenidas: los encabezados se escriben normal ("Ganas por unidad"). Los títulos parten el renglón en partes parejas (`text-wrap: balance`).

---

## 4. Espacio y retícula

| | Tablero de OIP |
|---|---|
| Estructura | Menú lateral fijo de 220 px (192 px de 1,280 a 1,439) y el lienzo a la derecha. De 768 a 1,279 px el menú es un riel de íconos de 68 px. En el teléfono es una barra arriba con el botón "Menú" (§8). En una pantalla baja, como la de una laptop, sus renglones se juntan para que se vea completo |
| Contenedor | 78rem en pantallas de lectura y 120rem en listas (DEC-358) |
| Separación de bloques | 32 px entre bloques, 16 px entre tarjetas |
| Tarjeta | Relleno de 20 px, borde de 1 px, `--radius` y `--sombra-tarjeta` |
| Alto de lo que se toca | 40 px en la computadora (32 px en botones chicos) y **44 px con el dedo** (`pointer: coarse`). Un enlace de texto chico (tienda, Amazon, Buscar) no cambia de tamaño: crece su área, hacia abajo si arriba tiene el nombre, que abre otra cosa |
| Cortes | 640 (dos columnas) · 768 (menú fijo) · 900 y 1,100 (columnas de contenido) · 1,100 (tablas) · 1,280 (menú con nombres) · 1,440 (más aire a los lados y entre columnas). Por debajo de 1,100 px **las tablas se vuelven tarjetas** (§8): sus columnas ya no caben sin encimarse |
| Laptop | De 1,280 px de ancho por 720 de alto se ven al menos cinco ofertas en Oportunidades: pestañas, vista, filtros y orden caben en dos renglones y cada oferta, en uno de 84 px |

---

## 5. Componentes de base

| Componente | Forma | Reglas |
|---|---|---|
| **Menú lateral** | Tres grupos con nombre: **Decidir** (Oportunidades, Artículos, Viajes, Tiendas), **Buscar** (Descubiertos, Solicitudes) y **Controlar** (Revisión manual, Cargas, Configuración), con Inicio arriba. Ícono y nombre; la pantalla activa lleva fondo, texto claro y una marca a la izquierda. Al pie, el tema y Salir | Un solo menú en todas las pantallas. En el riel, el nombre queda para lectores de pantalla y como `title` |
| **Botón** | Rectángulo de `--radius-chico`, con ícono a la izquierda si ayuda. `boton-primario` relleno; el normal con borde; `boton-suave` sin borde | **Un solo primario por pantalla**: la acción que decide |
| **Tarjeta** | `surface`, borde de 1 px, `--radius` y sombra suave | Agrupa una sola idea |
| **Ficha de producto** | Ícono de su categoría en un cuadro índigo, marca y modelo en negritas, título del comercio en un renglón y sus datos debajo | La misma en todas las listas: así se reconoce un artículo en cualquier pantalla |
| **Campo** | Etiqueta, control y unidad **dentro** del campo (`%`, `$`, `km`, `h`), con la cifra a la derecha | 16 px en el teléfono, para que no haga zoom al tocarlo |
| **Interruptor** | Casilla con forma de interruptor y "Sí" o "No" escrito | Para lo que se prende o se apaga |
| **Opciones** | Casillas dentro de una píldora con borde; la elegida, en `marca-suave` | Para elegir varias de una lista corta |
| **Pestañas con cuenta** | Píldoras con el nombre y cuántas hay | Para partir una lista por lo que más se pregunta: nivel, estado, motivo |
| **Vistas** | Control de dos a cuatro partes (Vigentes / Historial; 7, 30, 60 y 90 días) | Para la misma información vista de otra forma |
| **Filtros** | Un botón por filtro que abre un menú con sus opciones; se aplican solos al cambiar. Lo elegido sale debajo como fichas que se quitan con un toque | Sin scripts sale el botón "Aplicar". El botón de un filtro en uso lleva su cuenta |
| **Tooltip** | Tarjeta flotante con la fecha y una cifra por serie | Sale al pasar el ratón **y** al llegar con el teclado. Nunca es el único lugar del dato: abajo está "Ver los valores" |

---

## 6. Componentes de OIP

| Componente | Forma | Reglas |
|---|---|---|
| **Insignia de estado** | Píldora pequeña (12 px, 600), fondo `*-soft` y texto en el color fuerte | Siempre con texto. Hasta 2 insignias por fila |
| **Insignia de nivel** | Escala del índigo por intensidad (§7.1) | El nivel no usa color de estado: es una jerarquía, no una alarma |
| **Cifras** | De tres a cinco cifras en un renglón: etiqueta, número y una nota corta de qué significa | La principal, más grande. "Recuperas en 37 días" dice más que "Rendimiento mensual" |
| **Barra de porcentaje** | `<progress>` de 6 px con su cifra arriba | Descuento real y avance. Nunca sin la cifra |
| **Cascada de la ganancia** | Una barra por paso: en cuánto se vende, cada costo restado y, en verde, lo que queda | En cada canal, a la misma escala. La cuenta sale del desglose guardado (DEC-340); la pantalla no calcula |
| **Escalera de precios** | Barras del precio de hoy y de sus referencias, a la misma escala | Se ve de golpe si el "antes" está inflado |
| **Por qué** | Cada motivo en contra con su ícono, su nombre y una frase que lo explica; a lo que le falta historial, dos barras: "4 de 5" precios y en cuántos días. Debajo, la tabla con lo que pide cada nivel y si la oferta lo cumple. Todo con la configuración **con la que se evaluó** | El nombre del motivo nunca va solo: "Sin canal disponible" no dice qué hacer. Si lo decide un valor, trae el enlace a cambiarlo; si depende de un dato, no |
| **Por qué ninguna conviene** | Tarjeta con un renglón por motivo, del más común al menos: frase, barra y cuántas ofertas lo tienen | Va en Inicio y en Oportunidades cuando no hay ninguna abierta. Cada renglón abre esas ofertas |
| **Gráfica de precios** | Una línea de 2 px por comercio, puntos de 8 px con borde del fondo, referencias punteadas y rejilla tenue | Un solo eje. Leyenda siempre; etiquetas al final de la línea si caben sin encimarse |
| **Franja de disponibilidad** | Una barra por comercio con los tramos en que hubo | Lleva su estado y desde cuándo |
| **Tabla** | Encabezado en `surface-2`, renglones de 44 px o más, orden por columna con `aria-sort` y cifras a la derecha | El renglón entero lleva al detalle; los enlaces de adentro siguen siendo suyos. En Oportunidades son nueve columnas (DEC-360 precisa DEC-356) |
| **Marca de tiempo relativa** | "hace 3 h"; la hora exacta en `title` | Pasa a `warning` cuando el dato se acerca a su ventana de confianza (RN-007) y a `danger` cuando la excede |
| **Barra de aviso** | Franja de ancho completo arriba, en `*-soft` | **Obligatoria** en `modo_red: desarrollo` (DEC-121), en `info`, y cuando una fuente está pausada por bloqueo, en `danger`. No se puede cerrar mientras dure la condición |
| **Desglose de cifras** | Lista `dl` en dos columnas: concepto, monto tabular y el total con una raya arriba | Margen (RN-001) y viaje (RN-008) |
| **Estado vacío** | Borde punteado, un ícono, qué pasa y qué se puede hacer | "Sin oportunidades hoy" no es un error: se dice con calma. Si el sistema sabe la razón, se dice ahí mismo |
| **Mensaje** | Ícono, frase y su acción ("Deshacer"), en `*-soft` | Lo que acaba de pasar o hay que saber. Con `role="status"` |
| **Ver más** | Botón "Ver 50 más" al pie y "Se ven 50 de 145" | Alarga la misma lista y conserva filtros y orden |

### 6.1 Configuración (DEC-361)

| Componente | Forma | Reglas |
|---|---|---|
| **Índice** | Trece tarjetas en cuatro grupos por lo que deciden: Qué te conviene, Cuánto te queda, Viajes y avisos, Qué se busca. Cada una enseña tres de sus valores | Con un buscador por la palabra que use el dueño ("envío", "tope"), no por el nombre interno |
| **Ajuste** | Nombre, una línea que dice **qué cambia si lo mueves** y el campo con su unidad | Nunca el nombre de la clave. Los porcentajes se escriben como se leen: 40, no 0.40 |
| **Tabla de ajustes** | Un renglón por nivel, categoría, tienda o rango | Lo que se compara entre sí va junto |
| **Campo cambiado** | Fondo `marca-suave`, borde `primary` y "Antes: 70 %" debajo | Se ve de un vistazo qué está por guardarse |
| **Campo con error** | Borde `danger` y la frase debajo: qué pasa y contra qué ("No puede pedir más que Muy recomendable (40 %)") | El valor escrito se conserva. La barra lista los errores con enlace a cada campo |
| **Barra de guardar** | Pegada abajo: cuántos cambios, cuántas ofertas subirían o bajarían de nivel, cuántas llegarían como aviso, "Ver qué ofertas", una nota opcional, Descartar y Guardar | Se calcula al cambiar un campo, antes de guardar. Con errores, Guardar no se puede tocar |
| **Guardado** | Mensaje verde con cada cambio ("80 % → 70 %", el anterior tachado) y **Deshacer** | Deshacer guarda una versión nueva; nada se borra. Al encender o apagar un comercio no sale: se deshace con su interruptor (DEC-367) |
| **Recálculo** | Mensaje azul con su avance: "12 de 32 ofertas al día" | Se actualiza solo y desaparece al terminar |
| **Historial** | Línea del tiempo: quién, cuándo, la nota y cada cambio; la versión en uso, marcada | "Volver a estos valores" enseña antes qué cambiaría |

---

## 7. Mapa de estados a apariencia

### 7.1 Eje 2: nivel de oportunidad de reventa (RN-009)

| Nivel | Insignia | Aviso |
|---|---|---|
| **Comprar ya** | Relleno `primary`, texto `primary-foreground` y un ícono de rayo | Inmediato |
| **Muy recomendable** | Relleno `nivel-2` y texto `primary-foreground` | Inmediato |
| **Recomendable** | Fondo `marca-suave`, borde y texto `primary` | Resumen de las 8:00 y las 18:00 |
| **Vigilar** | Solo borde `border-fuerte` y texto `text-secondary` | Solo en el tablero |

Son un solo tono, el de la marca, de más a menos intensidad: el nivel se lee por su fuerza y siempre lleva su nombre. Cómo avisa cada nivel se cambia en Configuración › Qué comprar.

### 7.2 Eje 1: calidad del precio (RN-012)

| Clase | Color | Texto |
|---|---|---|
| Oferta excepcional | `success`, ícono de estrella | "Oferta excepcional" |
| Buena oferta | `success`, sin ícono | "Buena oferta" |
| Precio competitivo | Neutro (`text-secondary`) | "Precio competitivo" |
| Descuento cuestionable | `warning`, ícono de alerta | "Descuento cuestionable" |

Los dos ejes se ven **a la vez**, sin mezclarse (DEC-131): el nivel usa la escala de la marca y la calidad, los colores de estado.

### 7.3 Resultado, confianza, disponibilidad y marcas

| Concepto | Valor | Color | Regla |
|---|---|---|---|
| Resultado (RN-009) | Descartada | `danger` (atenuado en la lista) | Solo en filtros o en el historial |
| | Solo referencia | Neutro | — |
| | **Revisión manual** | `warning` | Muestra el motivo: sin historial, no confirmada, vendedor externo, riesgo |
| Confianza (RN-007) | Alta / Media / Baja | `success` / `warning` / `danger` | Siempre junto a la marca de tiempo |
| Disponibilidad (DEC-134) | Disponible confirmada · existencia limitada · no confirmada · agotado | `success` · `warning` · neutro · `danger` | — |
| Marcas | Vendedor externo | `warning` | Nunca recomendada por defecto (DEC-135) |
| | Estimado (precio de venta local) | `info` | DEC-140 |
| | Coincidencia no confirmada | `warning` | RN-013 |
| | Requiere cuenta especial / membresía | Neutro con un ícono de candado | RN-011 |
| | Simulado (respuesta simulada, sin dato real) | `info` | DEC-124 |
| Fuente (RN-010) | Activa / pausada por bloqueo / `browser_stealth` | Neutro / `danger` / `warning` | Activar stealth es G5; se muestra quién y cuándo |
| Códigos que el motor produce (DEC-342, mapa de pantallas §8) | `PRECIO_NORMAL` (RN-012): "Precio normal" | Neutra, como "Precio competitivo" | — |
| | `NO_APLICA` (usados, DEC-215): "No aplica (usado)" | Neutra, sin insignia en la lista | — |
| | `in_stock`: "En existencia" | `success`, sin ícono | — |
| | `listed` (DEC-223): "Publicado (particular)" | Neutra | — |
| | `SIN_NIVEL`: "Sin nivel" | Neutra | Solo en filtros e historial |
| | `POR_REVISAR` (estado de canal): "Por revisar" | `warning`, como la revisión manual | — |

---

## 8. Móvil

- **Menú:** una barra arriba con la marca y el botón "Menú", que abre el mismo menú lateral encima del contenido. Se cierra con el botón, tocando afuera o con Escape.
- **Encabezado:** el título y sus botones van en el mismo renglón. Los botones quedan solo con su ícono, de 44 × 44 px, y su nombre sigue ahí para los lectores de pantalla.
- **Tablas:** por debajo de 1,100 px cada renglón es una **tarjeta**: una por renglón en el teléfono y de dos o tres en una tableta, según quepan:
  1. Arriba, la ficha del producto; a su derecha, el precio y hace cuánto (`en-cel-lado`, `en-cel-lado-2`).
  2. En medio, los datos que deciden, con su etiqueta y de tres en tres (de dos en dos con `cel-2`).
  3. Lo largo, como el motivo o qué hacer, a lo ancho (`en-cel-fila`); lo secundario, al pie (`en-cel-pie`).
  4. Una celda vacía o que repite otra no sale (`en-cel-no`).
- **Filtros y pestañas:** en un renglón que se desliza con el dedo. La pestaña elegida va primero, para que siempre se vea.
- **Renglón que abre algo:** se toca en cualquier parte, no solo en su nombre.
- **Configuración:** el nombre y su valor en el mismo renglón; en las tablas, una tarjeta por nivel, tienda o rango, con sus campos alineados. La barra de guardar queda pegada abajo, al alcance del pulgar.
- **Listas largas:** de 50 en 50, con "Ver 50 más".
- **Toque:** áreas de al menos **44 × 44 px** y nada que dependa de pasar el ratón.
- **Zoom:** nunca bloqueado. De 320 px en adelante no hay scroll horizontal.

## 9. Modo oscuro

- **Cuándo:** sigue la preferencia del sistema y se puede forzar con el selector del menú: claro, oscuro o como el sistema (§2.3). Se usa de noche, en el auto o en la garita.
- **Contraste:** los valores oscuros de §2 son propios, no una inversión de los claros, y pasan AA.
- **Íconos y gráfica:** toman los tokens y cambian solos.
- **Profundidad:** en claro, una tarjeta se separa del fondo con su borde y una sombra suave; en oscuro la sombra casi no se ve y separan el borde y `surface`, un paso más clara que el fondo. Desde la v1.5 sí hay sombras (antes, "nada de sombras").

---

## 10. Avisos de Telegram (Inc. 1)

Es lo único de esta guía que aplica desde el Inc. 1. Telegram no tiene colores, así que la jerarquía se da con **emoji, negritas y orden**.

### 10.1 Emoji por nivel (Propuesta)

| Nivel | Emoji | Motivo |
|---|---|---|
| Comprar ya | ⚡ | Urgencia sin usar rojo (el rojo significa problema, §2.2) |
| Muy recomendable | ✅ | — |
| Recomendable (solo en el resumen) | 👍 | — |
| Vigilar | (no se avisa) | Solo en el tablero |
| Revisión manual | (no se avisa) | RN-009 |
| Problema operativo (fuente pausada, Worker caído, descubrimiento detenido por un `ALTO`) | 🛑 | Lo único que usa una señal de alarma. El del descubrimiento (DEC-355) dice el comercio, el motivo en palabras y cómo reanudar: `oip-worker descubrimiento reanudar --por <nombre>`. El de un comercio en pausa enlaza a **Comercios en pausa**, donde se reanuda (DEC-375) |
| Búsqueda por artículo lista (parte D) | 🔎 | DEC-351 punto 21; sin el alias del cliente. Si pasa la hora sin terminar, 🛑 |
| Modo desarrollo activo | 🧪 | DEC-121 |

> Esto **reemplaza** los 🔴🟠🟡⚪ de la arquitectura v1.3 §2.4, que eran de los nombres anteriores de los niveles.

### 10.2 Estructura del aviso inmediato

Modo de formato: **HTML** de Telegram (`<b>`, `<i>`, `<code>`, `<a>`), sin Markdown, porque se rompe con los símbolos de los precios.

Ejemplo **ilustrativo**: el nivel, el descuento real y el margen % son los del ejemplo A de RN-009; el resto de las cifras son inventadas para mostrar el formato.

```
✅ <b>Muy recomendable</b> · Amazon FBM
<b>Sierra circular</b>
Home Depot · Chula Vista (Zona 1)

Compra   <code>$  49.00</code>
Venta    <code>$ 199.00</code>
Margen   <code>$  70.12</code>  (143.1 %)
Desc. real 75.6 % · Rinde 61.2 %/mes · 3 u.

Buena oferta · Confianza Alta · hace 2 h
<a href="…">Ver en el comercio</a> · <a href="…">Abrir en OIP</a>
```

| Regla | Detalle |
|---|---|
| Orden fijo | Nivel y canal → producto → dónde → cifras → calidad, confianza y antigüedad → enlaces |
| Cifras | USD con 2 decimales y porcentajes con 1 decimal (DEC-060). Los montos en `<code>`, alineados a la derecha con espacios, porque Telegram usa letra de ancho fijo en `<code>` |
| Un aviso por cadena | Varias sucursales del mismo comercio van en un aviso, ordenadas por cercanía a la garita, con su confianza (RN-009 §4.4) |
| Marcas | Al final, en una línea: `⚠️ Estimado` (venta local) · `⚠️ No confirmada` |
| Botones (teclado en línea) | **Re-consultar tienda** (obligatorio en tienda física, arquitectura §6.3.1) y **Registrar visita** (encontrado / no encontrado / precio distinto) |
| Prohibido | Datos de clientes, tokens, IP y texto del HTML del comercio (P-09 del insumo del stack de tickets) |

### 10.3 Resumen (8:00 y 18:00) y agrupación

Ejemplo ilustrativo, con cifras inventadas:

```
👍 <b>Resumen 18:00</b> · 4 recomendables

1. <b>Licuadora Ninja BN701</b> · Walmart en línea
   Margen <code>$ 31.40</code> (38.2 %) · Rinde 22.0 %/mes
2. …

<a href="…">Ver todas en OIP</a>
```

- Ordenado por **rendimiento mensual** (RN-005).
- Si hay más de 10 avisos inmediatos en una hora (RN-009), se agrupan en un solo mensaje con este mismo formato y el encabezado `⚡ 12 oportunidades en la última hora`.
- **Modo desarrollo:** cada mensaje empieza con `🧪 <b>MODO DESARROLLO</b> — datos de prueba`.

---

## 11. Formato de cifras y textos

| Dato | Formato | Ejemplo |
|---|---|---|
| Monto | `$` + miles con coma + 2 decimales, siempre USD (DEC-011) | `$1,234.50` |
| Porcentaje | 1 decimal al mostrar; sin redondear al calcular (DEC-060) | `75.6 %` |
| Antigüedad | Relativa ("hace 3 h", "hace 2 días"), con la hora exacta de Tijuana en `title` | `hace 3 h` |
| Fecha | `16 nov 2026, 18:00` | — |
| Tiempo | Horas y minutos; nunca horas con decimales ("4.20 h" se lee como 4 horas 20) | `4 h 12 min` |
| Ausencia de dato | Raya larga `—`, nunca `0` ni vacío | `—` |
| Textos | En un solo archivo de textos, como `copy.ts` del shopper (Verificado), para no repetir frases | — |
| Tono | Español llano, frases cortas y los nombres exactos de las RN | "Revisión manual: vendedor externo" |

---

## 12. Qué no se toma del shopper

| Del shopper | Por qué no |
|---|---|
| Tema por tenant en tiempo de ejecución (`applyTheme(tenant)`, multitenant) | OIP es de un solo usuario. Se conserva la idea de **un solo punto de escritura** de los tokens, solo para claro y oscuro |
| Espaciado de marketing (`py-16 sm:py-24`), escala `display` | Un tablero necesita densidad (§4) |
| Prerender, SEO, Open Graph, presupuesto de JS público | OIP no es público (`noindex`, uso interno) |
| Botón de WhatsApp, contenido comercial | Otro producto |
| Fuente desde `rsms.me` | Se sirve local (§3) |
| Base monocroma, tarjetas sin sombra y menú arriba | Desde la v1.5 (DEC-358, DEC-360): se usa a diario para decidir, y pide un menú siempre a la vista y un color que guíe |
| Los `.md` de `docs/` del shopper | Fueron generados y tienen errores (rutas que no existen, afirmaciones sin sustento). La fuente es el código |

---

## 13. Lista para `oip-tester`

- [ ] Ningún color literal: los `hsl(` solo están en el bloque `:root` de `oip.css`; ni `#hex` ni `rgb(` en el código de la interfaz.
- [ ] Ningún estado se distingue solo por color.
- [ ] El contraste AA pasa en claro y en oscuro, también en `text-tertiary` y en las insignias (`tests/test_t79_colores.py`).
- [ ] Las cifras usan `tabular-nums` y van alineadas a la derecha. Un dato ausente muestra `—`.
- [ ] El foco es visible en todo lo que se puede tocar; lo activo lleva `aria-current` o `aria-pressed`; las tablas, `aria-sort`.
- [ ] De 320 a 1,920 px no hay scroll horizontal ni texto encima de otro; por debajo de 1,100 px las tablas se ven como tarjetas, y con el dedo las áreas de toque miden 44 px o más.
- [ ] Sin scripts, los filtros, el orden, "Ver más" y guardar en Configuración siguen funcionando.
- [ ] Todo valor de Configuración trae nombre, qué cambia si se mueve, unidad y límites, y su efecto se ve antes de guardar.
- [ ] La barra de modo desarrollo se ve cuando `modo_red = desarrollo`.
- [ ] Los avisos de Telegram siguen el §10: orden, formato de cifras, emoji, botones y nada prohibido.

---

## 14. Decisiones propuestas

Las primeras siete se decidieron con la v1.0; las demás precisan la guía desde entonces. El texto completo está en el [registro de decisiones](../proceso/registro-de-decisiones.md).

| ID | Decisión |
|---|---|
| DEC-184 | OIP adopta esta guía de estilo, de la **misma familia** visual que `prometheus-automation-shopper`. La guía es agnóstica de la tecnología de la interfaz |
| DEC-185 | Monocromo por defecto; color **solo** para estado, con 4 familias (`success`, `warning`, `danger`, `info`) que pasan AA; el estado nunca solo con color. Precisada por DEC-358 y DEC-360: la marca y las series también llevan color |
| DEC-186 | Niveles de RN-009 en una escala de un solo tono por intensidad; calidad del precio de RN-012 con color, visibles a la vez |
| DEC-187 | `--text-tertiary` al 44 % (el 60 % del shopper no pasa AA) |
| DEC-188 | Modo oscuro desde el Inc. 2, por preferencia del sistema y con selector manual |
| DEC-189 | Formato de los avisos de Telegram del §10. Los emoji ⚡ ✅ 👍 🛑 🧪 reemplazan los 🔴🟠🟡⚪ de la arquitectura §2.4 |
| DEC-190 | Inter servida localmente; tablero denso; tablas como tarjetas por debajo de `md` |
| DEC-358 | Color de marca índigo, filtros plegables y listas a lo ancho |
| DEC-360 | Rediseño de todas las pantallas: menú lateral, pantalla de Inicio, paleta, componentes y tarjetas del teléfono de esta v1.5 |
| DEC-361 | Sección de Configuración: cada valor explicado, con su efecto antes de guardar y vuelta atrás |
