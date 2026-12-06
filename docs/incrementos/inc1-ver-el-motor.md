# Incremento 1: "Ver el motor"

Nota de alcance (incremento visible, sin el proceso formal del REQ; issue #71). Fecha: 2026-11-30.

## Objetivo

Que el PO vea en un tablero que el motor de evaluación ya existe y que **decide bien**:
encuentra las oportunidades buenas, descarta las falsas, pide revisión cuando le faltan datos
y rechaza los renglones mal formados.

## Qué ve el PO (demo de 5 minutos)

Un tablero de Metabase, **"OIP – DEMO (datos de muestra)"**, abierto por un túnel SSH, con:

1. **Embudo:** registros cargados → renglones rechazados → ofertas evaluadas → oportunidades.
2. **Oportunidades abiertas:** producto, comercio, precio de compra, costo de compra, canal
   elegido, margen neto, nivel y una frase con el porqué.
3. **Evaluaciones:** resultado, motivo principal, todos los motivos y el estado de Amazon y de
   la venta local.
4. **Rechazos de carga:** archivo, renglón y motivo.

Guion: [`demo/guion-inc1.md`](../../demo/guion-inc1.md).

## Qué incluye

- 25 renglones **sintéticos** (DEC-194) en `demo/datos/inc1-ver-el-motor.jsonl`, con productos
  inventados y URLs que nunca se abren: 2 oportunidades (una en Amazon y otra en venta local),
  2 descartadas (descuento falso y margen negativo), 2 en revisión manual y 4 rechazos. Los
  resultados esperados están en [`demo/README.md`](../../demo/README.md).
- La base desechable `oip_demo` en `oip-db` (como `oip_poc` en el runbook §1.7), cargada con
  `oip cargar` a un instante fijo para que el resultado sea reproducible.
- Vistas de reporte en el esquema `reporting` de `oip_demo`, con nombres en español, y el rol
  `oip_demo_lector`, de **solo lectura** y solo sobre esas vistas (DEC-180).
- Metabase `v0.65.7.4` (imagen oficial fijada por digest) en `127.0.0.1:3100` (DEC-178), con su
  base interna (H2) en su propio volumen, `oip-demo-metabase-datos`. El script
  `demo/inc1.sh` hace todo: estado, carga, verificación, Metabase, tablero y borrado.

## Qué no incluye

- Nada en la base `oip`, su volumen, su secreto ni sus respaldos.
- Ningún cambio en el motor (`src/oip/evaluacion`) ni en `config/oip-config.yaml`.
- Ninguna consulta a comercios (DEC-041, DEC-122, DEC-194).
- Ni avisos de Telegram, ni API, ni un Metabase permanente (`oip-dashboard` llega con la
  parte C); tampoco usuarios para el PO, que ve el tablero por un enlace público, solo dentro
  del túnel.
- REQ, inspección u OpenSpec: este incremento es una demo, no una funcionalidad nueva.

## Pendiente de seguridad (decide Jesús)

> **Cerrado por MIG-0006 (T45, parte C).** `0006_rol_lector` ejecuta `REVOKE CONNECT,
> TEMPORARY ON DATABASE <actual> FROM PUBLIC` y da `CONNECT` solo al dueño y a `oip_lector`
> (`docs/operacion/runbook.md` §1.12). El puente de Metabase se apaga tras C13 (DEC-336).
> Lo que sigue es el contexto original.

La revisión de seguridad del PR encontró un riesgo medio (confianza 8/10). En PostgreSQL, los
roles son de todo el servidor y heredan los permisos por defecto de `PUBLIC`. Por eso
`oip_demo_lector` **puede conectarse a la base `oip`**: no lee datos, porque nadie le dio
`SELECT`, pero sí ve la estructura (tablas, columnas, definiciones) y puede crear tablas
temporales. Su contraseña está en el `podman secret` y en Metabase. Dentro de `oip_demo` ya
quedó cerrado: solo puede conectarse y leer `reporting.*`. A `oip` no se le cambió nada.

Opciones:

1. **`REVOKE` en `oip`** (una vez, como `oip`): `REVOKE CONNECT, TEMPORARY ON DATABASE oip
   FROM PUBLIC;` y `GRANT CONNECT ON DATABASE oip TO oip;`. No cambia datos, pero sí los
   permisos de `oip`, y conviene anotarlo en el runbook. También sirve para los roles de
   lectura de la parte C.
2. **Regla en `pg_hba.conf`**: antes de la regla general, `host oip oip_demo_lector all
   reject` (o, mejor, `reject` para todo rol distinto de `oip` en la base `oip`). No toca los
   permisos de `oip`, pero cambia la configuración de `oip-db`: vive en su volumen, hay que
   recargar la configuración y debe quedar en el runbook.

Mientras no se decida, `demo/inc1.sh borrar` elimina el rol y su contraseña al terminar la
demo.
