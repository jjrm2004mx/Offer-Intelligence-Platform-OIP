"""Los valores que Jesús cambia desde el tablero (CMP-88 a CMP-92, CMP-94, CMP-95 y CMP-97;
DEC-361, DEC-362).

- ``catalogo``: qué parámetros de la configuración versionada (design.md §7, PAR-01 a PAR-18) se
  pueden cambiar, con su nombre, su ayuda, su unidad y sus límites, agrupados por sección.
- ``edicion``: del formulario a una configuración nueva, validada por el mismo esquema del archivo.
- ``cambios``: qué cambió entre dos configuraciones, en las palabras del catálogo.
- ``impacto``: qué pasaría hoy con los valores nuevos, con el mismo motor de evaluación.
- ``servicio``: lo que piden las pantallas: proponer, medir, guardar, volver e historial.
- ``recalculo``: las ofertas vigentes, al día con los valores nuevos (lo corre ``oip-ingesta``).
- ``vigente``: cada servicio usa la versión activa de la base sin reiniciarse.
- ``archivo``: un archivo nuevo no borra en silencio lo que se cambió en el tablero.

Lo que no está en el catálogo no se cambia desde el tablero: los datos que cuidan la consulta
responsable (RN-010), el chat de Telegram y las versiones de las reglas.
"""
