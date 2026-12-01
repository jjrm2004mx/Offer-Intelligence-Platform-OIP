# Demo del Inc. 1: "Ver el motor"

Alcance: [`docs/incrementos/inc1-ver-el-motor.md`](../docs/incrementos/inc1-ver-el-motor.md)
(issue #71). Guion para el PO: [`guion-inc1.md`](guion-inc1.md).

Todo corre en el servidor Rocky, como el usuario de Jesús (rootless) y desde la raíz del clon,
igual que el [runbook](../docs/operacion/runbook.md). **Solo usa la base `oip_demo`**: no toca
`oip`, su volumen, su secreto ni los respaldos.

| Archivo | Qué es |
|---|---|
| `datos/inc1-ver-el-motor.jsonl` | 25 renglones sintéticos (DEC-194): productos "Demo…" inventados y URLs que nunca se abren |
| `inc1.sh` | Todos los pasos: `estado`, `base`, `cargar`, `verificar`, `lector`, `metabase`, `tablero`, `apagar`, `borrar` |
| `sql/reporting.sql` | Vistas `reporting.*` en español y el rol `oip_demo_lector`, de solo lectura y solo sobre ellas (DEC-180) |
| `metabase/tablero.py` | Arma el tablero por la API de Metabase (corre dentro de la imagen del Core, en la red `oip-core`) |

## Pasos

```bash
cd /home/Agente/oip-pruebas
git fetch origin && git switch feat/inc1-ver-el-motor && git pull --ff-only
chmod +x demo/inc1.sh            # por si el clon no conserva el permiso

demo/inc1.sh estado              # 1. git, imagen, migración en head, oip_demo y el puerto
demo/inc1.sh base                # 2. crea oip_demo si falta, la migra y registra la configuración
demo/inc1.sh cargar              # 3. oip cargar del archivo de demo a 2026-11-30T09:00-08:00
demo/inc1.sh verificar           # 4. debe decir COINCIDE; si no, alto y revisar
demo/inc1.sh lector              # 5. secretos, vistas reporting.* y rol de solo lectura
demo/inc1.sh metabase            # 6. Metabase en 127.0.0.1:$MB_PUERTO (3100 si no se da)
demo/inc1.sh tablero             # 7. imprime el enlace del tablero
```

- `estado` debe mostrar la misma revisión en `heads` que en el runbook (§1.5 paso 5). Si la
  imagen es más vieja que `main`, se reconstruye antes (runbook §1.5, pasos 1 y 2).
- Los secretos de la demo (`oip_demo_lector_password`, `oip_demo_mb_admin_password` y
  `oip_demo_mb_cifrado`) se generan al azar directo a `podman secret`, como el de la base
  (runbook §1.3). Ningún paso imprime una contraseña.
- Metabase guarda su configuración en H2, dentro de su propio volumen
  (`oip-demo-metabase-datos`), y entra a `oip_demo` como `oip_demo_lector` por la red `oip-core`.

### Si el puerto 3100 está ocupado

`estado` dice qué puerto usa Metabase y si está libre, en uso por la demo u ocupado por otro
servicio. Para usar otro, da `MB_PUERTO` con el **mismo valor** en `estado`, `metabase` y
`tablero` (o `export MB_PUERTO=3200` una vez en la sesión). Siempre queda en `127.0.0.1`:

```bash
MB_PUERTO=3200 demo/inc1.sh estado
MB_PUERTO=3200 demo/inc1.sh metabase
MB_PUERTO=3200 demo/inc1.sh tablero
```

Si el contenedor de Metabase ya existía con otro puerto, `metabase` lo vuelve a crear en el
nuevo; su configuración sigue en el volumen. `tablero` se niega si el puerto no coincide con el
que publica Metabase, para no imprimir un enlace equivocado.

## Abrir el tablero desde Windows

El túnel lleva el mismo puerto en los dos lados (3100, o el de `MB_PUERTO`):

```powershell
ssh -N -L 3100:127.0.0.1:3100 Agente@10.187.21.30     # puerto por omisión
ssh -N -L 3200:127.0.0.1:3200 Agente@10.187.21.30     # con MB_PUERTO=3200
```

Con el túnel abierto, abre en el navegador el enlace que imprimió `demo/inc1.sh tablero`
(`http://localhost:<puerto>/public/dashboard/<id>`). Es de solo lectura y no pide usuario. Fuera
del túnel no existe: Metabase solo escucha en `127.0.0.1` de Rocky (DEC-178).

## Resultados esperados

Carga: **25 renglones → 21 cargados y 4 rechazados**. El motor evalúa **6 ofertas** y deja
**2 oportunidades abiertas**. Además, cada observación rechazada deja su registro
`RECHAZADA_VALIDACION` sin contenido (DEC-250), así que la tabla de evaluaciones tiene 8 filas.
Las fichas de Amazon, la demanda local y los comparables son datos de referencia: no se
evalúan como ofertas.

| Caso | Renglones | Resultado | Motivo principal | Por qué |
|---|---|---|---|---|
| Sierra circular en Home Depot a $22 (antes $129), en liquidación | 1 a 8 | **NIVEL_ASIGNADO: Comprar ya**, en **Amazon** | — | Precio habitual $119 (mediana de 5 días), descuento real 81.5%. En Amazon a $119: margen neto $61.44, margen ajustado $52.27 (220%), 3 unidades. Venta local cerrada por demanda local baja (r8) |
| La misma sierra en Walmart a $112, "antes $229" | 9 | **DESCARTADA** | MERCADO YA BARATO | Anuncia 51%, pero contra el habitual de $119 el descuento real es 5.9% (también deja margen negativo) |
| Perfume en Target a $25 (antes $95) | 10 a 16 | **NIVEL_ASIGNADO: Muy recomendable**, en **venta local** | — | Descuento real 72.8% contra $92. Amazon cerrado: no permite vender belleza. En venta local a $70.38: margen neto $33.94, 2 unidades |
| Lámpara en Walmart a $35 (antes $60) | 17 y 18 | **DESCARTADA** | MARGEN NEGATIVO | En Amazon a $50, después de comisión, envío, empaque e impuesto se pierden $9.21 (en venta local, $8.96) |
| Consola usada de un particular en Tijuana, $150 | 19 | **REVISION_MANUAL** | SIN REFERENCIA DE USADOS | Faltan los 3 comparables locales para valuar un usado; Amazon cerrado por ser usado |
| Batidora en Walmart a $60 (antes $180) | 20 y 21 | **REVISION_MANUAL** | SIN HISTORIAL SUFICIENTE | No hay historial para comprobar el "antes", y hogar y cocina no tiene tamaño de categoría para medir la demanda en Amazon |
| Control a $0.00 | 22 | Rechazo | PRECIO INVÁLIDO | Precio ≤ 0 |
| "Home Depot" con un enlace de otro sitio | 23 | Rechazo | DOMINIO NO AUTORIZADO | El dominio no es el del comercio en la configuración |
| Comparable en pesos sin tipo de cambio | 24 | Rechazo | CAMPO OBLIGATORIO FALTANTE (exchangeRate) | Un precio en MXN exige el tipo de cambio |
| Renglón de tipo "cupon" | 25 | Rechazo | TIPO DE REGISTRO DESCONOCIDO | No es un tipo de registro de OIP |

Estos resultados salen del motor real con `RepositorioMemoria`, al mismo instante; `verificar`
los compara con lo que quedó en `oip_demo`.

## Apagar y borrar

```bash
demo/inc1.sh apagar              # detiene Metabase y conserva todo (se vuelve a levantar con metabase)
demo/inc1.sh borrar              # borra contenedor, volumen y secretos de la demo, oip_demo y el rol
podman rmi docker.io/metabase/metabase:v0.65.7.4   # opcional: la imagen de Metabase
```

`borrar` solo nombra objetos de la demo (`oip-demo-metabase`, `oip-demo-metabase-datos`,
`oip_demo_*`, `oip_demo`, `oip_demo_lector`). Nunca toca `oip`, `oip-db-datos`,
`oip_db_password` ni `~/oip/respaldos`, y no usa `prune` de volúmenes.
