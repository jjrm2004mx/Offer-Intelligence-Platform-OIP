"""``RepositorioAdquisicionMemoria`` (CMP-64; CTR-25): pruebas y desarrollo.

Guarda las filas de TAB-21 a TAB-26 ya normalizadas (como las devolvería PostgreSQL) y rechaza
lo mismo que PostgreSQL con el mismo nombre de restricción: los ``CHECK`` se evalúan leyendo su
texto SQL de ``tablas`` (``repositorios._checks``); la clave primaria y las llaves foráneas se
comprueban aquí. Cada método que escribe es una transacción: se aplica sobre una copia y solo se
confirma si todo cabe; un candado de hilo hace atómicas las transiciones condicionales.

La lectura de la parte B (``catalogo``) sale de un ``RepositorioMemoria`` (``base``).
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Table

from oip.adquisicion.equipo import ReporteWorker
from oip.adquisicion.pausas import Consulta, Pausa
from oip.adquisicion.planificador import (
    Catalogo,
    DatosFicha,
    DescubiertoPendiente,
    Trabajo,
)
from oip.adquisicion.reintentos import SiguienteIntento
from oip.adquisicion.tipos import (
    MODOS_SIN_TASA,
    PRESUPUESTO_AGOTADO,
    EstadoPagina,
    EstadoTrabajo,
    FuenteDescubrimiento,
    hubo_consulta,
)
from oip.catalogos import Resultado as ResultadoEvaluacion
from oip.entradas.validacion import url_canonica
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import _catalogo, _filas, tablas
from oip.persistencia.adquisicion.protocolo import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    PaginaDescubierta,
    ProductoDescubierto,
    Recibo,
)
from oip.persistencia.historico import vueltas
from oip.persistencia.repositorios import ErrorDeIntegridad, RepositorioMemoria
from oip.persistencia.repositorios._checks import _compilar
from oip.persistencia.repositorios._columnas import Fila, exigir_tipo, instante_utc
from oip.persistencia.vigente import vigentes_en_memoria

__all__ = ["RepositorioAdquisicionMemoria"]

Clave = tuple[Any, ...]

_ABIERTOS = (
    EstadoTrabajo.PENDIENTE.value,
    EstadoTrabajo.TOMADO.value,
    EstadoTrabajo.REINTENTO.value,
)
_TOMABLES = (EstadoTrabajo.PENDIENTE.value, EstadoTrabajo.REINTENTO.value)


def _pk(tabla: Table, fila: Mapping[str, Any]) -> Clave:
    return tuple(fila[c.name] for c in tabla.primary_key.columns)


class _Tabla:
    def __init__(self, tabla: Table) -> None:
        self.tabla = tabla
        self.pk_nombre = str(tabla.primary_key.name)
        self.checks = _compilar(tabla)
        self.foraneas = [
            (str(fk.name), [c.name for c in fk.columns], fk.referred_table.name)
            for fk in tabla.foreign_key_constraints
        ]


_TABLAS = {nombre: _Tabla(t) for nombre, t in tablas.metadata.tables.items()}


class _Transaccion:
    def __init__(self, filas: dict[str, dict[Clave, Fila]]) -> None:
        self._origen = filas
        self.filas = {nombre: dict(t) for nombre, t in filas.items()}

    def escribir(self, tabla: Table, fila: Fila, *, reemplazar: bool) -> None:
        t = _TABLAS[tabla.name]
        for nombre, expr in t.checks:  # como PostgreSQL: CHECK, clave y llaves foráneas
            if expr(fila) is False:
                raise ErrorDeIntegridad(nombre)
        propias = self.filas[tabla.name]
        pk = _pk(tabla, fila)
        if pk in propias and not reemplazar:
            raise ErrorDeIntegridad(t.pk_nombre)
        for nombre, locales, referida in t.foraneas:
            valores = tuple(fila[c] for c in locales)
            if None not in valores and valores not in self.filas[referida]:
                raise ErrorDeIntegridad(nombre)
        propias[pk] = fila

    def confirmar(self) -> None:
        self._origen.update(self.filas)


class RepositorioAdquisicionMemoria:
    """Implementación en memoria de ``RepositorioAdquisicion``. ``base`` es el repositorio de
    la parte B del que se lee el catálogo (uno vacío si no se da)."""

    def __init__(self, base: RepositorioMemoria | None = None) -> None:
        if base is not None and not isinstance(base, RepositorioMemoria):
            raise TypeError("base: se esperaba un RepositorioMemoria")
        self._base = RepositorioMemoria() if base is None else base
        self._filas: dict[str, dict[Clave, Fila]] = {n: {} for n in tablas.metadata.tables}
        self._mutex = threading.RLock()

    def __repr__(self) -> str:
        return "RepositorioAdquisicionMemoria()"

    @property
    def base(self) -> RepositorioMemoria:
        return self._base

    def filas(self, tabla: Table) -> tuple[Mapping[str, Any], ...]:
        """Las filas guardadas de ``tabla`` (para las pruebas; no es parte del Protocol)."""
        return tuple(self._filas[tabla.name].values())

    def _escribir(self, *escrituras: tuple[Table, Fila, bool]) -> None:
        with self._mutex:
            transaccion = _Transaccion(self._filas)
            for tabla, fila, reemplazar in escrituras:
                transaccion.escribir(tabla, fila, reemplazar=reemplazar)
            transaccion.confirmar()

    def _de(self, tabla: Table) -> list[Fila]:
        with self._mutex:
            return list(self._filas[tabla.name].values())

    # --- Cola ---------------------------------------------------------------------------

    def crear_trabajos(self, trabajos: Iterable[Trabajo]) -> None:
        filas = [_filas.fila_trabajo(t) for t in trabajos]
        self._escribir(*((tablas.crawl_job, f, False) for f in filas))

    def leer_trabajo(self, id_: str) -> Trabajo | None:
        exigir_tipo(id_, str, "id_")
        clave = _filas.id_de_trabajo(id_)
        with self._mutex:
            fila = self._filas["crawl_job"].get((clave,))
        return None if fila is None else _filas.trabajo_de_fila(fila)

    def _trabajos(self, condicion: Any) -> tuple[Trabajo, ...]:
        filas = sorted(
            (f for f in self._de(tablas.crawl_job) if condicion(f)), key=lambda f: str(f["id"])
        )
        return tuple(_filas.trabajo_de_fila(f) for f in filas)

    def trabajos_abiertos(self) -> tuple[Trabajo, ...]:
        return self._trabajos(lambda f: f["state"] in _ABIERTOS)

    def trabajos_creados_desde(self, instante: dt.datetime) -> tuple[Trabajo, ...]:
        desde = instante_utc(instante)
        return self._trabajos(lambda f: f["created_at"] >= desde)

    def tomar(
        self, comercios: Collection[str], ahora: dt.datetime, plazo: dt.datetime
    ) -> Trabajo | None:
        limite = instante_utc(ahora, "ahora")
        plazo = instante_utc(plazo, "plazo")
        permitidos = frozenset(comercios)
        with self._mutex:
            candidatos = [
                f
                for f in self._filas["crawl_job"].values()
                if f["state"] in _TOMABLES
                and f["retailer"] in permitidos
                and (f["next_attempt_at"] or f["created_at"]) <= limite
            ]
            if not candidatos:
                return None
            elegida = min(
                candidatos,
                key=lambda f: (
                    -f["priority"],
                    f["next_attempt_at"] or f["created_at"],
                    str(f["id"]),
                ),
            )
            tomada = {
                **elegida,
                "state": EstadoTrabajo.TOMADO.value,
                "taken_at": limite,
                "deadline_at": plazo,
            }
            self._escribir((tablas.crawl_job, tomada, True))
        return _filas.trabajo_de_fila(tomada)

    def cerrar(
        self, intentos_previos: int, consulta: ConsultaRegistrada, siguiente: SiguienteIntento
    ) -> bool:
        fila_log = _filas.fila_consulta(consulta)
        with self._mutex:
            actual = self._filas["crawl_job"].get((fila_log["crawl_job_id"],))
            if (
                actual is None
                or actual["state"] not in _ABIERTOS
                or actual["attempts"] != intentos_previos
            ):
                return False
            cerrado = {
                **actual,
                "state": EstadoTrabajo(siguiente.estado).value,
                "attempts": actual["attempts"] + 1,
                "next_attempt_at": None
                if siguiente.cuando is None
                else instante_utc(siguiente.cuando, "siguiente.cuando"),
                "taken_at": None,
                "deadline_at": None,
            }
            self._escribir((tablas.crawl_log, fila_log, False), (tablas.crawl_job, cerrado, True))
        return True

    def barrer(self, ahora: dt.datetime) -> int:
        limite = instante_utc(ahora, "ahora")
        with self._mutex:
            vencidos = [
                {**f, "state": EstadoTrabajo.PENDIENTE.value, "taken_at": None, "deadline_at": None}
                for f in self._filas["crawl_job"].values()
                if f["state"] == EstadoTrabajo.TOMADO.value and f["deadline_at"] <= limite
            ]
            self._escribir(*((tablas.crawl_job, f, True) for f in vencidos))
        return len(vencidos)

    # --- Bitácora -----------------------------------------------------------------------

    def consultas(
        self, comercio: str, desde: dt.datetime, hasta: dt.datetime
    ) -> tuple[Consulta, ...]:
        exigir_tipo(comercio, str, "comercio")
        inicio, fin = instante_utc(desde, "desde"), instante_utc(hasta, "hasta")
        filas = sorted(
            (
                f
                for f in self._de(tablas.crawl_log)
                if f["retailer"] == comercio
                and inicio <= f["at"] <= fin
                and hubo_consulta(f["error_code"])
                and f["access_mode"] not in MODOS_SIN_TASA
            ),
            key=lambda f: (f["at"], f["id"]),
        )
        return tuple(_filas.consulta_de_fila(f) for f in filas)

    def sin_presupuesto(self, desde: dt.datetime, hasta: dt.datetime) -> frozenset[tuple[str, str]]:
        inicio, fin = instante_utc(desde, "desde"), instante_utc(hasta, "hasta")
        return frozenset(
            (f["retailer"], str(f["crawl_job_id"]))
            for f in self._de(tablas.crawl_log)
            if f["error_code"] == PRESUPUESTO_AGOTADO and inicio <= f["at"] <= fin
        )

    # --- Pausas y avisos ----------------------------------------------------------------

    def pausas(self, comercio: str | None = None) -> tuple[Pausa, ...]:
        if comercio is not None:
            exigir_tipo(comercio, str, "comercio")
        filas = sorted(
            (
                f
                for f in self._de(tablas.retailer_pause)
                if comercio is None or f["retailer"] == comercio
            ),
            key=lambda f: (f["retailer"], f["started_at"]),
        )
        return tuple(_filas.pausa_de_fila(f) for f in filas)

    def guardar_pausa(self, pausa: Pausa, aviso: AvisoAdquisicion | None = None) -> None:
        escrituras: list[tuple[Table, Fila, bool]] = [
            (tablas.retailer_pause, _filas.fila_pausa(pausa), True)
        ]
        if aviso is not None:
            escrituras.append((tablas.acquisition_notice, _filas.fila_aviso(aviso), False))
        self._escribir(*escrituras)

    def avisar(self, aviso: AvisoAdquisicion) -> None:
        self._escribir((tablas.acquisition_notice, _filas.fila_aviso(aviso), False))

    def avisos(
        self, *, clase: ClaseAvisoAdquisicion | None = None, pendientes: bool = False
    ) -> tuple[AvisoAdquisicion, ...]:
        codigo = None if clase is None else ClaseAvisoAdquisicion(clase).value
        filas = sorted(
            (
                f
                for f in self._de(tablas.acquisition_notice)
                if (codigo is None or f["kind"] == codigo)
                and (not pendientes or f["alert_id"] is None)
            ),
            key=lambda f: (f["raised_at"], str(f["id"])),
        )
        return tuple(_filas.aviso_de_fila(f) for f in filas)

    def marcar_aviso(self, id_: UUID, aviso: UUID) -> bool:
        exigir_tipo(id_, UUID, "id_")
        exigir_tipo(aviso, UUID, "aviso")
        with self._mutex:
            fila = self._filas["acquisition_notice"].get((id_,))
            if fila is None or fila["alert_id"] is not None:
                return False
            self._escribir((tablas.acquisition_notice, {**fila, "alert_id": aviso}, True))
        return True

    # --- Latido y recibos ---------------------------------------------------------------

    def latido(self, latido: Latido) -> None:
        self._escribir((tablas.worker_heartbeat, _filas.fila_latido(latido), True))

    def ultimo_latido(self, *, aceptado: bool) -> Latido | None:
        exigir_tipo(aceptado, bool, "aceptado")
        with self._mutex:
            fila = self._filas["worker_heartbeat"].get((aceptado,))
        return None if fila is None else _filas.latido_de_fila(fila)

    def guardar_reporte(self, reporte: ReporteWorker) -> None:
        self._escribir((tablas.worker_report, _filas.fila_reporte(reporte), True))

    def guardar_recibo(self, recibo: Recibo) -> None:
        self._escribir((tablas.worker_receipt, _filas.fila_recibo(recibo), False))

    def recibos(self, trabajo: str) -> tuple[Recibo, ...]:
        exigir_tipo(trabajo, str, "trabajo")
        clave = _filas.id_de_trabajo(trabajo)
        filas = sorted(
            (f for f in self._de(tablas.worker_receipt) if f["crawl_job_id"] == clave),
            key=lambda f: f["idempotency_key"],
        )
        return tuple(_filas.recibo_de_fila(f) for f in filas)

    # --- Descubiertos ---------------------------------------------------------------------

    def guardar_descubrimiento(
        self,
        pagina: PaginaDescubierta,
        productos: Sequence[ProductoDescubierto],
        *,
        consulta: ConsultaRegistrada | None = None,
        aviso: AvisoAdquisicion | None = None,
    ) -> bool:
        fila_pagina = _filas.fila_pagina(pagina)
        nuevas = [_filas.fila_producto(p) for p in productos]
        fila_log = None if consulta is None else _filas.fila_consulta(consulta)
        fila_aviso = None if aviso is None else _filas.fila_aviso(aviso)
        with self._mutex:
            clave = fila_pagina["idempotency_key"]
            if any(f["idempotency_key"] == clave for f in self._de(tablas.discovery_page)):
                return False
            items = self._filas["discovered_item"]
            escrituras: list[tuple[Table, Fila, bool]] = [
                (tablas.discovery_page, fila_pagina, False)
            ]
            vistas: dict[Clave, Fila] = {}
            for nueva in nuevas:
                pk = _pk(tablas.discovered_item, nueva)
                previa = vistas.get(pk) or items.get(pk)
                fila = nueva if previa is None else _filas.otra_vista(previa, nueva)
                vistas[pk] = fila
            escrituras += [(tablas.discovered_item, f, True) for f in vistas.values()]
            if fila_log is not None:
                escrituras.append((tablas.crawl_log, fila_log, False))
            if fila_aviso is not None:
                escrituras.append((tablas.acquisition_notice, fila_aviso, False))
            self._escribir(*escrituras)
        return True

    def pagina_descubierta(self, clave: str) -> PaginaDescubierta | None:
        exigir_tipo(clave, str, "clave")
        for f in self._de(tablas.discovery_page):
            if f["idempotency_key"] == clave:
                return _filas.pagina_de_fila(f)
        return None

    def descubiertos_ya_vistos(self, comercio: str, tienda: str, items: Iterable[str]) -> int:
        exigir_tipo(comercio, str, "comercio")
        exigir_tipo(tienda, str, "tienda")
        with self._mutex:
            propias = self._filas["discovered_item"]
            return sum(1 for i in set(items) if (comercio, i, tienda) in propias)

    def categorias_descubiertas(
        self, comercio: str, tienda: str, items: Iterable[str]
    ) -> dict[str, str]:
        exigir_tipo(comercio, str, "comercio")
        exigir_tipo(tienda, str, "tienda")
        with self._mutex:
            propias = self._filas["discovered_item"]
            filas = {i: propias.get((comercio, i, tienda)) for i in set(items)}
            return {i: f["oip_category"] for i, f in filas.items() if f and f["oip_category"]}

    def descubiertos_pendientes(self) -> tuple[DescubiertoPendiente, ...]:
        return _catalogo.pendientes(self._de(tablas.discovered_item), self._de(tablas.crawl_job))

    def enlazar_descubiertos(self, comercio: str) -> int:
        exigir_tipo(comercio, str, "comercio")
        publicaciones = {
            (f["canonical_url"], f["store_code"]): f["id"]
            for f in self._base.filas(tablas_b.listing)
            if f["retailer_code"] == comercio
        }
        with self._mutex:
            ligadas = [
                {**f, "listing_id": publicaciones[(url_canonica(f["url"]), f["store_code"])]}
                for f in self._filas["discovered_item"].values()
                if f["retailer"] == comercio
                and f["listing_id"] is None
                and (url_canonica(f["url"]), f["store_code"]) in publicaciones
            ]
            self._escribir(*((tablas.discovered_item, f, True) for f in ligadas))
        return len(ligadas)

    # --- Parte B ------------------------------------------------------------------------

    def catalogo(self, ahora: dt.datetime) -> Catalogo:
        limite = instante_utc(ahora, "ahora")
        b = self._base
        precios = [f for f in b.filas(tablas_b.price_observation) if f["observed_at"] <= limite]
        fichas = [
            f for f in b.filas(tablas_b.amazon_listing_observation) if f["observed_at"] <= limite
        ]
        publicaciones = [f for f in b.filas(tablas_b.listing) if f["first_seen_at"] <= limite]
        evaluaciones = b.filas(tablas_b.evaluation)
        vigentes = set(
            vigentes_en_memoria(
                evaluaciones,
                b.filas(tablas_b.price_observation),
                limite,
                resultados={ResultadoEvaluacion.NIVEL_ASIGNADO},
            )
        )
        abiertas = {f["listing_id"] for f in evaluaciones if f["id"] in vigentes}
        categorias = {f["id"]: f["category"] for f in b.filas(tablas_b.product)}
        return _catalogo.armar(
            publicaciones,
            precios,
            fichas,
            categorias=categorias,
            abiertas=abiertas,
            descubiertos=self.descubiertos_pendientes(),
            vueltas=vueltas(self._de(tablas.discovery_page), limite),
            paginas=[
                f
                for f in self._de(tablas.discovery_page)
                if f["source"] == FuenteDescubrimiento.NAVEGADOR.value
                and f["state"] == EstadoPagina.OK.value
                and f["oip_category"] is not None
                and f["seen_at"] <= limite
            ],
        )

    def datos_ficha(self, producto: UUID, comercio: str, metodo: str) -> DatosFicha | None:
        exigir_tipo(producto, UUID, "producto")
        exigir_tipo(comercio, str, "comercio")
        exigir_tipo(metodo, str, "metodo")
        b = self._base
        fila = next((f for f in b.filas(tablas_b.product) if f["id"] == producto), None)
        if fila is None:
            return None

        def suyas(tabla: Table) -> list[Fila]:
            return [f for f in b.filas(tabla) if f["product_id"] == producto]

        return _catalogo.ficha(
            fila,
            suyas(tablas_b.product_identifier),
            suyas(tablas_b.listing),
            suyas(tablas_b.price_observation),
            comercio,
            metodo,
        )
