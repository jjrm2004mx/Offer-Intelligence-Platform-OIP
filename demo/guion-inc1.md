# Guion de la demo: "Ver el motor" (5 minutos)

Para quien presenta. Lenguaje de negocio. Antes de empezar: el túnel abierto y el tablero
**"OIP – DEMO (datos de muestra)"** en pantalla.

**Preparación (solo quien presenta, no se dice en la demo).** Metabase usa el puerto 3100 del
servidor. Si está ocupado, se levanta en otro con `MB_PUERTO=3200 demo/inc1.sh metabase` (y el
mismo valor en `tablero`; ver `demo/README.md`). El túnel lleva ese puerto en los dos lados:
`ssh -N -L 3200:127.0.0.1:3200 Agente@10.187.21.30`, y el tablero se abre en
`http://localhost:3200/public/dashboard/...`, el enlace que imprimió `tablero`.

## 0:00 – 0:30 · De qué se trata

> "Esto es OIP por dentro. Le dimos al sistema una lista de ofertas de tiendas de Estados
> Unidos y él solo decidió cuáles conviene comprar para revender, en dónde venderlas y por qué.
> **Los datos son de muestra**: los productos y precios son inventados para la demo, pero las
> decisiones las tomó el sistema real, con las reglas reales."

## 0:30 – 1:15 · El embudo (arriba a la izquierda)

> "Le llegaron 25 renglones. Cuatro venían mal y los apartó sin detenerse: los vemos al final.
> Del resto, seis eran ofertas para evaluar; lo demás es información de apoyo, como el precio
> en Amazon de días anteriores o qué tanto se vende algo aquí. De las seis ofertas, **solo dos
> valen la pena**. Eso es lo que queremos: pocas oportunidades y buenas, no una lista larga."

## 1:15 – 2:45 · Las dos oportunidades (arriba a la derecha)

**Sierra circular en Home Depot: "Comprar ya", para vender en Amazon.**

> "La tienda la anuncia en $22 cuando antes costaba $129. El sistema no se cree el 'antes':
> revisa lo que ha costado en días anteriores. Lo normal ha sido $119, así que el descuento de
> verdad es de 81%. En Amazon se vende en $119 y, después de la comisión de Amazon, el envío,
> el empaque y el impuesto, **deja unos $61 por pieza**. Sugiere comprar 3, que son las que
> tiene la tienda."

**Perfume en Target: "Muy recomendable", para venta local.**

> "Aquí el sistema escogió otro camino: Amazon no nos deja vender perfumes todavía, así que
> propone venderlo aquí en la ciudad, a unos $70, con un descuento real de 73%. **Deja unos
> $34 por pieza.** Lo importante: no solo dice 'compra', dice **dónde vender** y **cuánto queda**."

## 2:45 – 4:00 · Lo que el sistema NO recomendó (tabla de evaluaciones)

> "Igual de importante es lo que descarta:"

- **La misma sierra en Walmart, "antes $229, ahora $112".** "Parece 51% de descuento, pero el
  precio normal es $119: el descuento real es de 6%. Es un **descuento falso** y lo descarta."
- **Una lámpara a $35 que en Amazon se vende en $50.** "Parece buen negocio, pero después de
  la comisión, el envío y el impuesto **se pierden unos $9** por pieza. Descartada."
- **Una consola usada de un particular** y **una batidora con 'antes $180'.** "Aquí no adivina:
  le faltan datos para estar seguro (cuánto se vende una consola usada aquí, o cuánto costaba
  de verdad la batidora) y lo manda a **revisión manual**, para que lo mire una persona."

> "En cada fila se ve el motivo y cómo quedó cada canal: Amazon y la venta local."

## 4:00 – 4:30 · Los renglones con error (abajo)

> "Cuatro renglones venían mal: un precio en cero, un enlace que no es de la tienda, un precio
> en pesos sin tipo de cambio y un renglón que no sabemos qué es. El sistema los aparta, dice
> en qué renglón y por qué, y **sigue con lo demás**: un error no detiene la carga."

## 4:30 – 5:00 · Cierre

> "Hoy ya tenemos el cerebro: recibe ofertas, separa las buenas de las falsas, calcula cuánto
> queda en cada canal y explica por qué. Lo que sigue es conectarlo a ofertas reales y que
> avise por Telegram cuando aparezca algo como esta sierra."

Preguntas probables:

- *¿Son ofertas reales?* No, son de muestra; las reglas y los cálculos sí son los reales.
- *¿Por qué solo 3 sierras?* Porque la tienda solo tiene 3. Aunque tuviera más, en un
  producto nuevo para nosotros el sistema pone un tope a la primera compra.
- *¿Y si el precio cambia?* El sistema vuelve a evaluar la oportunidad y, si deja de convenir,
  la cierra.
