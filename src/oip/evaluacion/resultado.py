"""Paso 10 de REQ §3.2: reunir los motivos y decidir el resultado (CMP-16; §3.2.3 y §3.2.4).

- ``reunir_motivos``: **todos** los motivos que aplican, sin repetidos y en el orden de
  §3.2.3 (el de ``oip.catalogos.Motivo``).
- ``decidir``: precedencia de §3.2.4. (1) Al menos un motivo que lleva a ``DESCARTADA`` →
  ``DESCARTADA``; (2) si no, ``SOLO REFERENCIA`` → ``SOLO_REFERENCIA``; (3) si no, al menos un
  motivo de ``REVISION_MANUAL`` → ``REVISION_MANUAL``; (4) si no, ``NIVEL_ASIGNADO`` si algún
  canal tiene nivel, o ``SIN_NIVEL``. El **motivo principal** es el primero de §3.2.3 que
  aplica; se guardan todos.

Como §3.2.3 ordena primero los motivos de descarte, luego ``SOLO REFERENCIA`` y luego los de
revisión, el "lleva a" del motivo principal coincide siempre con el resultado.

- ``motivos_de_canales`` (T18): los motivos que salen del estado y los números de los
  canales. ``SIN CANAL DISPONIBLE``: los dos canales **cerrados** (ninguno disponible ni por
  revisar). ``MARGEN NEGATIVO``: margen ajustado < 0 en **todos** los canales disponibles (al
  menos uno) y ningún canal por revisar; se evalúa haya o no descuento real, porque el margen
  ajustado de un canal disponible se calcula siempre (DEC-198; EXT-004). Un canal por revisar
  no entra en ``MARGEN NEGATIVO`` (S-30, S-31). ``MERCADO YA BARATO`` sale del descuento real
  (paso 4, ``descuento.franja``) y la demanda local baja cierra la venta local en el paso 8
  (CMP-13); aquí solo se reúnen. ``DEMANDA DESCONOCIDA`` (T19; REQ §3.2.3, DEC-294): Amazon
  **por revisar** y ningún otro canal con nivel (disponible con ``nivel``; el
  ``nivel_calculado`` de un canal por revisar es informativo, S-30). Incluye el caso de B27
  con la venta local cerrada, que así no queda en ``SIN_NIVEL`` sin canal disponible (REQ
  §3.2.2). Con nivel en la venta local, Amazon solo se muestra "por revisar" (B10 a).

``RECHAZADA_VALIDACION`` no entra en la precedencia: la decide el paso 1 y termina la
evaluación. Este módulo no calcula números ni decide qué motivos aplican.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from oip.catalogos import Canal, EstadoCanal, Motivo, Resultado
from oip.evaluacion.contexto import EvaluacionCanal

__all__ = ["Decision", "decidir", "motivos_de_canales", "reunir_motivos"]

_ORDEN = {motivo: posicion for posicion, motivo in enumerate(Motivo)}

#: Pasos 1 a 3 de §3.2.4, en orden: el primer resultado que tenga un motivo gana.
_PRECEDENCIA = (Resultado.DESCARTADA, Resultado.SOLO_REFERENCIA, Resultado.REVISION_MANUAL)


@dataclass(frozen=True, slots=True)
class Decision:
    """Resultado, motivo principal y todos los motivos, en el orden de §3.2.3."""

    resultado: Resultado
    motivo_principal: Motivo | None
    motivos: tuple[Motivo, ...]


def reunir_motivos(*grupos: Iterable[Motivo]) -> tuple[Motivo, ...]:
    """Une los motivos de todos los pasos sin repetidos y en el orden de REQ §3.2.3.

    Estricto: un valor que no es ``Motivo`` (por ejemplo el texto ``"EVITAR"``) levanta
    ``TypeError``.
    """
    reunidos: set[Motivo] = set()
    for grupo in grupos:
        for motivo in grupo:
            if not isinstance(motivo, Motivo):
                raise TypeError("cada motivo debe ser un Motivo de oip.catalogos")
            reunidos.add(motivo)
    return tuple(sorted(reunidos, key=_ORDEN.__getitem__))


def _demanda_desconocida(canales: Sequence[EvaluacionCanal]) -> bool:
    """Amazon por revisar y ningún otro canal con nivel (REQ §3.2.3, tal como lo dice la
    condición; RN-004, RN-009; DEC-294). La única causa de por revisar de Amazon es
    ``DEMANDA DESCONOCIDA`` (§3.2.1)."""
    amazon_por_revisar = any(
        c.canal is Canal.AMAZON and c.estado is EstadoCanal.POR_REVISAR for c in canales
    )
    otro_con_nivel = any(
        c.canal is not Canal.AMAZON and c.estado is EstadoCanal.DISPONIBLE and c.nivel is not None
        for c in canales
    )
    return amazon_por_revisar and not otro_con_nivel


def motivos_de_canales(canales: Sequence[EvaluacionCanal]) -> tuple[Motivo, ...]:
    """``SIN CANAL DISPONIBLE``, ``MARGEN NEGATIVO`` o ``DEMANDA DESCONOCIDA`` según los
    canales (REQ §3.2.3; DEC-198, DEC-294).

    Sin canales (no se evaluaron) no aplica ninguno. Un canal disponible sin margen ajustado no
    se puede dar por negativo: con él no aplica ``MARGEN NEGATIVO`` (no ocurre en el motor,
    porque un canal sin precio de venta queda cerrado, REQ §3.2.1). Estricto: algo que no es
    ``EvaluacionCanal`` levanta ``TypeError``.
    """
    if isinstance(canales, str | bytes) or not all(isinstance(c, EvaluacionCanal) for c in canales):
        raise TypeError("se esperaba una secuencia de EvaluacionCanal")
    if not canales:
        return ()
    if all(c.estado is EstadoCanal.CERRADO for c in canales):
        return (Motivo.SIN_CANAL_DISPONIBLE,)
    if any(c.estado is EstadoCanal.POR_REVISAR for c in canales):
        # S-30, S-31: un canal por revisar evita MARGEN NEGATIVO.
        return (Motivo.DEMANDA_DESCONOCIDA,) if _demanda_desconocida(canales) else ()
    disponibles = [c for c in canales if c.estado is EstadoCanal.DISPONIBLE]
    if all(c.margen_ajustado is not None and c.margen_ajustado < 0 for c in disponibles):
        return (Motivo.MARGEN_NEGATIVO,)
    return ()


def decidir(motivos: Iterable[Motivo], hay_nivel: bool) -> Decision:
    """Aplica la precedencia de REQ §3.2.4.

    ``hay_nivel``: algún canal disponible tiene nivel (RN-009); decide entre
    ``NIVEL_ASIGNADO`` y ``SIN_NIVEL`` cuando no hay motivos.
    """
    if type(hay_nivel) is not bool:
        raise TypeError("hay_nivel debe ser bool")
    todos = reunir_motivos(motivos)
    for resultado in _PRECEDENCIA:
        if any(motivo.lleva_a is resultado for motivo in todos):
            # El principal es el primero de §3.2.3 que aplica.
            return Decision(resultado, todos[0], todos)
    resultado = Resultado.NIVEL_ASIGNADO if hay_nivel else Resultado.SIN_NIVEL
    return Decision(resultado, None, todos)
