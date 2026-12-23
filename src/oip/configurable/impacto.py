"""Qué pasaría en el tablero con otros valores, antes de guardarlos (CMP-91; DEC-361, DEC-362).

``Simulador.medir`` vuelve a calcular cada oferta vigente con **sus mismos datos** y la
configuración nueva, y la compara con lo que el tablero muestra ahora. Es el mismo cálculo que
``oip-ingesta`` hace al guardar (``reevaluacion.con_otra_configuracion``), así que lo que se ve
antes es lo que queda después.

Leer los datos de una oferta es lo lento, y no cambian: el ``Simulador`` los guarda en memoria. Si
aun así pasa de ``limite_s``, dice cuántas alcanzó a revisar.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import batched
from uuid import UUID

from oip.adquisicion.filtro import cumple_filtro_previo
from oip.catalogos import Nivel, Resultado
from oip.configuracion import Configuracion, ConfiguracionVersionada, TipoAviso
from oip.evaluacion import motor
from oip.evaluacion.contexto import ContextoEvaluacion, RegistroEvaluacion
from oip.lectura.modelos import DescubiertoLeido
from oip.persistencia.configurable import OfertaVigente, RepositorioCambios

__all__ = [
    "Impacto",
    "Movimiento",
    "Sentido",
    "Simulador",
    "mueve_la_evaluacion",
    "nombre_de_estado",
    "pasan_el_filtro",
]

Estado = Nivel | Resultado

_ORDEN = {nivel: i for i, nivel in enumerate(Nivel)}
_SIN_NIVEL = len(_ORDEN)
#: Lo que no entra en la evaluación de una oferta: la búsqueda, los avisos, los clientes, el
#: historial de tiendas y los viajes. Todo lo demás la mueve.
_APARTE = ("acquisition.", "alerts.", "client_search.", "records.", "stores.", "trips.")
#: De un comercio, lo que solo decide si se consulta y cómo.
_DE_CONSULTA = (".active", ".access_mode", ".terms_reviewed_on")


def _mueve(ruta: str) -> bool:
    if ruta.startswith("stores."):
        return ruta.endswith(".max_units_per_customer")  # tope de piezas de una compra
    if ruta.startswith("retailers."):
        return not ruta.endswith(_DE_CONSULTA)
    if ruta.startswith("records.local_recalibration."):
        return True  # la demanda local aprende de las ventas reales (RN-018)
    return not ruta.startswith(_APARTE)


def mueve_la_evaluacion(rutas: Iterable[str]) -> bool:
    """Si alguno de estos parámetros cambia el nivel o los números de una oferta."""
    return any(_mueve(ruta) for ruta in rutas)


class Sentido:
    """Hacia dónde se mueve una oferta. Entre las que no tienen nivel no hay arriba ni abajo."""

    SUBE = "sube"
    BAJA = "baja"
    CAMBIA = "cambia"


@dataclass(frozen=True, slots=True)
class Movimiento:
    """Una oferta que cambiaría. ``avisa``: subiría a un nivel que te avisa."""

    id: UUID
    producto: str
    antes: Estado
    despues: Estado
    sentido: str
    avisa: bool


@dataclass(frozen=True, slots=True)
class Impacto:
    """``total`` son las ofertas vigentes; ``revisadas``, las que se alcanzaron a calcular (con
    ``fallidas``, las que no se pudieron). ``antes`` y ``despues`` cuentan las revisadas por nivel
    y, sin nivel, por resultado; ``ganancia_antes`` y ``ganancia_despues`` suman la ganancia total
    de las que tienen nivel, como la "Ganancia posible" de Inicio."""

    total: int
    revisadas: int
    fallidas: int
    antes: Counter[Estado]
    despues: Counter[Estado]
    ganancia_antes: Decimal
    ganancia_despues: Decimal
    movimientos: tuple[Movimiento, ...]

    @property
    def completo(self) -> bool:
        return self.revisadas == self.total

    def cuantas(self, sentido: str) -> int:
        return sum(m.sentido == sentido for m in self.movimientos)

    @property
    def avisos(self) -> int:
        return sum(m.avisa for m in self.movimientos)


def nombre_de_estado(resultado: Resultado, nivel: Nivel | None) -> Estado:
    """El nivel si lo tiene; si no, el resultado."""
    return resultado if nivel is None else nivel


def _rango(estado: Estado) -> int:
    return _ORDEN[estado] if isinstance(estado, Nivel) else _SIN_NIVEL


def _sentido(antes: Estado, despues: Estado) -> str:
    a, b = _rango(antes), _rango(despues)
    return Sentido.SUBE if b < a else Sentido.BAJA if b > a else Sentido.CAMBIA


def _con_aviso(estado: Estado, configuracion: Configuracion) -> bool:
    if not isinstance(estado, Nivel):
        return False
    return configuracion.levels.thresholds[estado].alert is not TipoAviso.DASHBOARD


def _orden_de_movimiento(m: Movimiento) -> tuple[int, int, str]:
    grupo = (Sentido.SUBE, Sentido.BAJA, Sentido.CAMBIA).index(m.sentido)
    return grupo, min(_rango(m.antes), _rango(m.despues)), m.producto.casefold()


class Simulador:
    """Calcula el impacto con los datos guardados. Se puede usar desde varios hilos."""

    def __init__(
        self,
        repositorio: RepositorioCambios,
        *,
        limite_s: float = 3.0,
        en_memoria: int = 600,
        por_lote: int = 25,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        self._repo = repositorio
        self._limite_s = limite_s
        self._en_memoria = en_memoria
        self._por_lote = por_lote
        self._cronometro = cronometro
        self._contextos: OrderedDict[UUID, ContextoEvaluacion] = OrderedDict()
        self._candado = threading.Lock()

    def _entradas(self, ids: Sequence[UUID]) -> dict[UUID, ContextoEvaluacion]:
        with self._candado:
            listas = {i: self._contextos[i] for i in ids if i in self._contextos}
            for i in listas:
                self._contextos.move_to_end(i)
        faltan = [i for i in ids if i not in listas]
        if faltan:
            leidas = dict(self._repo.contextos(faltan))
            with self._candado:
                self._contextos.update(leidas)
                while len(self._contextos) > self._en_memoria:
                    self._contextos.popitem(last=False)
            listas.update(leidas)
        return listas

    def medir(self, nueva: ConfiguracionVersionada, al: datetime) -> Impacto:
        ofertas = self._repo.ofertas(al)
        fin = self._cronometro() + self._limite_s
        antes: Counter[Estado] = Counter()
        despues: Counter[Estado] = Counter()
        ganancia_antes = ganancia_despues = Decimal(0)
        movimientos: list[Movimiento] = []
        revisadas = fallidas = 0
        for lote in batched(ofertas, self._por_lote):
            if self._cronometro() > fin:
                break
            entradas = self._entradas([o.id for o in lote])
            for oferta in lote:
                revisadas += 1
                actual = nombre_de_estado(oferta.resultado, oferta.nivel)
                ganancia = _posible(actual, oferta.ganancia)
                ganancia_antes += ganancia
                registro = self._con(entradas.get(oferta.id), nueva)
                if registro is None:
                    fallidas += 1
                    estado = actual
                else:
                    estado = nombre_de_estado(registro.resultado, registro.nivel_aviso)
                    ganancia = _posible(estado, _ganancia_del_canal(registro))
                antes[actual] += 1
                despues[estado] += 1
                ganancia_despues += ganancia
                if estado != actual:
                    movimientos.append(_movimiento(oferta, actual, estado, nueva.contenido))
        movimientos.sort(key=_orden_de_movimiento)
        return Impacto(
            len(ofertas),
            revisadas,
            fallidas,
            antes,
            despues,
            ganancia_antes,
            ganancia_despues,
            tuple(movimientos),
        )

    @staticmethod
    def _con(
        entrada: ContextoEvaluacion | None, nueva: ConfiguracionVersionada
    ) -> RegistroEvaluacion | None:
        if entrada is None:
            return None
        try:
            return motor.evaluar(dataclasses.replace(entrada, configuracion=nueva))
        except (ArithmeticError, LookupError, RuntimeError, TypeError, ValueError):
            return None  # un dato raro no detiene la vista previa


def _posible(estado: Estado, ganancia: Decimal | None) -> Decimal:
    """Lo que suma una oferta a la ganancia posible: solo cuenta si tiene nivel."""
    return ganancia if isinstance(estado, Nivel) and ganancia is not None else Decimal(0)


def _ganancia_del_canal(registro: RegistroEvaluacion) -> Decimal | None:
    elegido = registro.canal_elegido
    return next((c.ganancia_total for c in registro.canales if c.canal is elegido), None)


def _movimiento(
    oferta: OfertaVigente, antes: Estado, despues: Estado, configuracion: Configuracion
) -> Movimiento:
    sentido = _sentido(antes, despues)
    avisa = sentido == Sentido.SUBE and _con_aviso(despues, configuracion)
    return Movimiento(oferta.id, oferta.producto, antes, despues, sentido, avisa)


def pasan_el_filtro(descubiertos: Iterable[DescubiertoLeido], configuracion: Configuracion) -> int:
    """Cuántos de estos descubiertos pasarían el filtro previo con esa configuración."""
    return sum(
        cumple_filtro_previo(
            configuracion,
            d.comercio.codigo,
            None if d.categoria_oip is None else d.categoria_oip.codigo,
            Decimal(0) if d.descuento is None else d.descuento.valor,
        )
        for d in descubiertos
    )
