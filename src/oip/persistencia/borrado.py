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


_MARCADAS = """
CREATE TEMPORARY TABLE oip_borrado ON COMMIT DROP AS
SELECT p.observation_id, p.listing_id, r.idempotency_key
FROM price_observation p
LEFT JOIN ingest_receipt r ON r.observation_id = p.observation_id
WHERE starts_with(p.extraction_method, :metodo)
"""

_AJENA = "NOT coalesce(starts_with(o->'observacion'->>'extractionMethod', :metodo), false)"


def _sin_fuente(campo: str) -> str:
    """El arreglo ``campo`` de ``input_snapshot`` sin las observaciones del servicio."""
    return (
        f"(SELECT coalesce(jsonb_agg(o ORDER BY n), '[]'::jsonb) FROM"  # noqa: S608
        f" jsonb_array_elements(input_snapshot->'{campo}') WITH ORDINALITY AS t(o, n)"
        f" WHERE {_AJENA})"
    )


_CON_FUENTE = """
input_snapshot IS NOT NULL AND EXISTS (
  SELECT 1 FROM jsonb_array_elements(
    (input_snapshot->'historial') || (input_snapshot->'fichas_amazon')) AS t(o)
  WHERE starts_with(o->'observacion'->>'extractionMethod', :metodo))
"""

_LIMPIAR = f"""
UPDATE evaluation SET input_snapshot = input_snapshot || jsonb_build_object(
  'historial', {_sin_fuente("historial")}, 'fichas_amazon', {_sin_fuente("fichas_amazon")})
WHERE {_CON_FUENTE}
"""  # noqa: S608 - solo constantes de este módulo; el prefijo va como parámetro

_SOLA = """
id IN (SELECT listing_id FROM oip_borrado)
AND NOT EXISTS (SELECT 1 FROM evaluation e WHERE e.listing_id = listing.id)
AND NOT EXISTS (
  SELECT 1 FROM price_observation p WHERE p.listing_id = listing.id
  AND p.observation_id NOT IN (SELECT observation_id FROM oip_borrado))
"""


def _contar(c: Connection, consulta: str, **parametros: str) -> int:
    return int(c.execute(text(f"SELECT count(*) FROM {consulta}"), parametros).scalar_one())  # noqa: S608


def _borrar(c: Connection, metodo: str, confirmar: bool) -> Borrado:
    c.execute(text(_MARCADAS), {"metodo": metodo})
    borrado = Borrado(
        hecho=confirmar,
        observaciones=_contar(
            c, "(SELECT DISTINCT observation_id FROM oip_borrado) AS observaciones"
        ),
        recibos=_contar(c, "oip_borrado WHERE idempotency_key IS NOT NULL"),
        publicaciones=_contar(c, f"listing WHERE {_SOLA}"),
        evaluaciones=_contar(c, f"evaluation WHERE {_CON_FUENTE}", metodo=metodo),
    )
    if not confirmar:
        return borrado
    c.execute(text(_LIMPIAR), {"metodo": metodo})
    for tabla in ("ingest_receipt", "worker_receipt"):
        c.execute(
            text(
                f"DELETE FROM {tabla} WHERE idempotency_key IN"  # noqa: S608
                " (SELECT idempotency_key FROM oip_borrado)"
            )
        )
    # listing va al final por sus llaves foráneas, pero qué se borra se decide antes.
    solas = list(c.execute(text(f"SELECT id FROM listing WHERE {_SOLA}")).scalars())  # noqa: S608
    for tabla in ("amazon_listing_observation", "availability_observation", "price_observation"):
        c.execute(
            text(
                f"DELETE FROM {tabla} WHERE observation_id IN"  # noqa: S608
                " (SELECT observation_id FROM oip_borrado)"
            )
        )
    if solas:
        c.execute(text("DELETE FROM listing WHERE id = ANY(:ids)"), {"ids": solas})
    return borrado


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
