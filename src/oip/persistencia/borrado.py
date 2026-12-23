"""Borrado de los datos de un servicio externo (DEC-359; T70).

Los términos de Keepa piden borrar los datos guardados dentro de los 60 días siguientes a
cancelar el servicio; los análisis hechos con ellos se pueden conservar como registro interno.
``borrar_fuente`` quita, en una transacción, todo lo que llegó con un ``extraction_method``
que empieza con ``metodo`` (``keepa:``):

- las observaciones de TAB-05, TAB-06 y TAB-07, y sus recibos de TAB-08 y TAB-25 (así, si se
  vuelve a contratar, el historial se puede cargar otra vez);
- las publicaciones (TAB-04) que se quedan sin observaciones ni evaluaciones;
- la copia de esas observaciones en ``evaluation.input_snapshot`` (TAB-10): ``historial`` y
  ``fichas_amazon``.

**Se conserva** la evaluación: su resultado, sus referencias calculadas, sus canales y los ids y
fechas de ``observations_used``. ``oip evaluacion recalcular`` de una evaluación que usó esos
datos ya no coincide: su entrada está incompleta a propósito.

Corre como dueño de la base (``oip``): ningún rol de servicio puede borrar (MIG-0009).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from oip.persistencia.repositorios._tipos import ErrorRepositorio
from oip.persistencia.repositorios.conexion import traducir_error

__all__ = ["METODO_KEEPA", "Borrado", "borrar_fuente"]

#: Prefijo de ``extractionMethod`` de lo que trae Keepa (``keepa:product``, ``keepa:history``).
METODO_KEEPA = "keepa:"


@dataclass(frozen=True, slots=True)
class Borrado:
    """Cuántas filas se borraron (o se borrarían, si ``hecho`` es ``False``)."""

    hecho: bool
    observaciones: int
    recibos: int
    publicaciones: int
    evaluaciones: int

    def a_json(self) -> dict[str, object]:
        return {
            "done": self.hecho,
            "observations": self.observaciones,
            "receipts": self.recibos,
            "listings": self.publicaciones,
            "evaluationsCleaned": self.evaluaciones,
        }


# Todo el SQL es fijo: el prefijo del servicio va siempre como parámetro.
#: Qué se borra se decide antes de tocar nada, en tres tablas temporales de la transacción.
_PREPARAR = (
    """
CREATE TEMPORARY TABLE oip_borrado ON COMMIT DROP AS
SELECT p.observation_id, p.listing_id, r.idempotency_key
FROM price_observation p
LEFT JOIN ingest_receipt r ON r.observation_id = p.observation_id
WHERE starts_with(p.extraction_method, :metodo)
""",
    """
CREATE TEMPORARY TABLE oip_borrado_publicacion ON COMMIT DROP AS
SELECT l.id FROM listing l
WHERE l.id IN (SELECT listing_id FROM oip_borrado)
AND NOT EXISTS (SELECT 1 FROM evaluation e WHERE e.listing_id = l.id)
AND NOT EXISTS (
  SELECT 1 FROM price_observation p WHERE p.listing_id = l.id
  AND p.observation_id NOT IN (SELECT observation_id FROM oip_borrado))
""",
    """
CREATE TEMPORARY TABLE oip_borrado_evaluacion ON COMMIT DROP AS
SELECT e.id FROM evaluation e
WHERE e.input_snapshot IS NOT NULL AND EXISTS (
  SELECT 1 FROM jsonb_array_elements(
    (e.input_snapshot->'historial') || (e.input_snapshot->'fichas_amazon')) AS t(o)
  WHERE starts_with(o->'observacion'->>'extractionMethod', :metodo))
""",
)

_CONTAR = """
SELECT
  (SELECT count(DISTINCT observation_id) FROM oip_borrado),
  (SELECT count(idempotency_key) FROM oip_borrado),
  (SELECT count(*) FROM oip_borrado_publicacion),
  (SELECT count(*) FROM oip_borrado_evaluacion)
"""

#: En orden: ``listing`` va al final por sus llaves foráneas.
_BORRAR = (
    """
DELETE FROM ingest_receipt
WHERE idempotency_key IN (SELECT idempotency_key FROM oip_borrado)
""",
    """
DELETE FROM worker_receipt
WHERE idempotency_key IN (SELECT idempotency_key FROM oip_borrado)
""",
    """
DELETE FROM amazon_listing_observation
WHERE observation_id IN (SELECT observation_id FROM oip_borrado)
""",
    """
DELETE FROM availability_observation
WHERE observation_id IN (SELECT observation_id FROM oip_borrado)
""",
    """
DELETE FROM price_observation
WHERE observation_id IN (SELECT observation_id FROM oip_borrado)
""",
    "DELETE FROM listing WHERE id IN (SELECT id FROM oip_borrado_publicacion)",
)

#: ``input_snapshot`` sin las observaciones del servicio, en el mismo orden.
_LIMPIAR = """
UPDATE evaluation SET input_snapshot = input_snapshot || jsonb_build_object(
  'historial', (
    SELECT coalesce(jsonb_agg(o ORDER BY n), '[]'::jsonb)
    FROM jsonb_array_elements(input_snapshot->'historial') WITH ORDINALITY AS t(o, n)
    WHERE NOT coalesce(starts_with(o->'observacion'->>'extractionMethod', :metodo), false)),
  'fichas_amazon', (
    SELECT coalesce(jsonb_agg(o ORDER BY n), '[]'::jsonb)
    FROM jsonb_array_elements(input_snapshot->'fichas_amazon') WITH ORDINALITY AS t(o, n)
    WHERE NOT coalesce(starts_with(o->'observacion'->>'extractionMethod', :metodo), false)))
WHERE id IN (SELECT id FROM oip_borrado_evaluacion)
"""


def _borrar(c: Connection, metodo: str, confirmar: bool) -> Borrado:
    for consulta in _PREPARAR:
        c.execute(text(consulta), {"metodo": metodo})
    observaciones, recibos, publicaciones, evaluaciones = c.execute(text(_CONTAR)).one()
    if confirmar:
        c.execute(text(_LIMPIAR), {"metodo": metodo})
        for consulta in _BORRAR:
            c.execute(text(consulta))
    return Borrado(
        hecho=confirmar,
        observaciones=observaciones,
        recibos=recibos,
        publicaciones=publicaciones,
        evaluaciones=evaluaciones,
    )


def borrar_fuente(motor: Engine, metodo: str, *, confirmar: bool) -> Borrado:
    """Borra lo que trajo el servicio cuyo ``extraction_method`` empieza con ``metodo``. Sin
    ``confirmar`` solo cuenta. Una falla de la base no deja nada a medias."""
    if not isinstance(metodo, str) or not metodo.endswith(":") or len(metodo) < 2:
        raise ValueError("metodo: el prefijo del servicio, con dos puntos al final")
    error: ErrorRepositorio | None = None
    try:
        with motor.begin() as c:
            return _borrar(c, metodo, confirmar)
    except SQLAlchemyError as causa:
        error = traducir_error(causa)
    raise error  # fuera del except: sin el SQL ni la URL encadenados (RNF-8)
