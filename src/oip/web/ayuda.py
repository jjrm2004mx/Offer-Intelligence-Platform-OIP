"""Ayuda de cada pantalla: el icono ? del encabezado abre este texto sin salir de la página.

Se indexa por la clave de sección del menú (``activa`` en las vistas). Los textos describen
lo que la pantalla hace hoy, en español y en pocas líneas. No consulta comercios ni cambia datos.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

AYUDA: Final[MappingProxyType[str, MappingProxyType[str, str]]] = MappingProxyType(
    {
        "inicio": MappingProxyType(
            {
                "titulo": "Inicio",
                "sirve": "Te dice de un vistazo qué conviene hoy y qué falta por revisar.",
                "datos": "El número grande cuenta las ofertas que convienen hoy. Si un comercio "
                "bloqueó demasiadas consultas, aparece como pausa hasta que lo reanudes.",
                "puedes": "Entrar a Oportunidades para ver las ofertas, o reanudar un comercio "
                "en pausa.",
            }
        ),
        "oportunidades": MappingProxyType(
            {
                "titulo": "Oportunidades",
                "sirve": "Muestra qué conviene comprar hoy y qué no, con lo que más rinde arriba.",
                "datos": "Cada fila es una oferta con su nivel de oportunidad, su precio, "
                "su comercio y la reventa calculada. Las que ya no aparecen pasan a Histórico.",
                "puedes": "Filtrar y ordenar la lista, abrir una oferta para ver cómo se evaluó, "
                "ver el comercio y Amazon, o descargar la lista en CSV.",
            }
        ),
        "articulos": MappingProxyType(
            {
                "titulo": "Artículos",
                "sirve": "Muestra los artículos con precio confirmado y en qué comercio están "
                "más baratos.",
                "datos": "El precio es el último confirmado en cada comercio, y la gráfica muestra "
                "cómo ha cambiado. Lo que pidieron tus clientes aparece aparte.",
                "puedes": "Buscar un artículo, revisar su historial de precios y ver su "
                "disponibilidad.",
            }
        ),
        "viajes": MappingProxyType(
            {
                "titulo": "Viajes",
                "sirve": "Dice a qué tiendas conviene ir hoy, descontando lo que cuesta llegar.",
                "datos": "Lo que dejan las ofertas menos lo que cuesta ir, con kilómetros y tu "
                "tiempo. Un viaje sale rentable solo si la cuenta queda positiva.",
                "puedes": "Revisar cada viaje sugerido y ver qué ofertas lo justifican.",
            }
        ),
        "tiendas": MappingProxyType(
            {
                "titulo": "Tiendas",
                "sirve": "Muestra a qué distancia está cada tienda y qué tan cierto resultó su "
                "precio "
                "cuando fuiste.",
                "datos": "La distancia de cada tienda y qué tanto se cumplió su precio anunciado "
                "cuando fuiste.",
                "puedes": "Revisar cada tienda para decidir a cuál ir.",
            }
        ),
        "descubiertos": MappingProxyType(
            {
                "titulo": "Descubiertos",
                "sirve": "Muestra las ofertas que llegaron al descuento mínimo de su tienda, sin "
                "importar la categoría.",
                "datos": "Cada oferta trae su comercio, su precio y su descuento. Lo que no llega "
                "al mínimo no se muestra. Histórico guarda lo que ya no aparece.",
                "puedes": "Ordenar la lista o cambiar el descuento mínimo en Configuración.",
            }
        ),
        "solicitudes": MappingProxyType(
            {
                "titulo": "Solicitudes",
                "sirve": "Muestra lo que te pidieron tus clientes y dónde conviene comprarlo.",
                "datos": "Cada solicitud muestra lo que pidió el cliente y dónde conviene "
                "comprarlo.",
                "puedes": 'Crear una búsqueda nueva con "Nueva búsqueda"; OIP te avisa por '
                "Telegram al terminar. Si ya no hay consultas por hoy, puedes buscar de todos "
                "modos con las que quedan en el mes.",
            }
        ),
        "compras": MappingProxyType(
            {
                "titulo": "Compras y ventas",
                "sirve": "Registra lo que pagaste y en cuánto lo vendiste, y lo compara con lo que "
                "OIP calculó.",
                "datos": "Cada compra muestra su costo, su venta y la diferencia contra el cálculo "
                "de OIP.",
                "puedes": "Registrar una compra o una venta, y revisar su comparación.",
            }
        ),
        "revision_manual": MappingProxyType(
            {
                "titulo": "Revisión manual",
                "sirve": "Reúne ofertas que podrían convenir, pero les falta un dato para "
                "recomendarlas.",
                "datos": "OIP la manda aquí sola cuando le falta un dato para recomendarla; "
                "cada renglón dice cuál. Sale cuando OIP la reevalúa y ya no le falta nada.",
                "puedes": "Revisar el renglón y resolver el dato, o esperar a que llegue.",
            }
        ),
        "cargas": MappingProxyType(
            {
                "titulo": "Cargas",
                "sirve": "Muestra los datos que han entrado a OIP, la carga más nueva arriba.",
                "datos": "Cada carga muestra cuándo entró y si algo se rechazó. Si algo se "
                "rechazó, "
                "aquí dice por qué.",
                "puedes": "Revisar los rechazos de cada carga.",
            }
        ),
        "configuracion": MappingProxyType(
            {
                "titulo": "Configuración",
                "sirve": "Define qué ofertas te convienen, cuánto te queda y cuándo te avisa OIP.",
                "datos": "Cada valor tiene un efecto que se ve en la vista previa. Cada cambio "
                "queda "
                "guardado en el historial.",
                "puedes": "Cambiar un valor, revisar el historial y volver a una versión anterior.",
            }
        ),
    }
)


def ayuda_de(seccion: str) -> MappingProxyType[str, str] | None:
    """La ayuda de una sección del menú, o ``None`` si la pantalla no tiene una."""
    return AYUDA.get(seccion)
