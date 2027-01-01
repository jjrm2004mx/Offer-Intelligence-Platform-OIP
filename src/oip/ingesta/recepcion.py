"""Lo que hace ``oip-ingesta`` con cada llamada del Worker (CMP-65; CTR-24; T66).

Sin FastAPI ni red: recibe los **bytes** del cuerpo y el instante, y devuelve lo que se responde
(o levanta un error que la aplicación traduce a su código HTTP). Así se prueba igual en memoria
y en PostgreSQL. Reglas (design.md §3 y §9; DEC-248, DEC-349 10):

- **JSON estricto:** UTF-8, un objeto, sin claves repetidas, sin ``NaN`` ni ``Infinity`` y con
  los números con punto leídos como ``Decimal``. Un entero escrito ``3.0`` no es entero
  (DEC-248): ``durationMs: 1840.0`` es un cuerpo inválido. Los campos del sobre son los de
  CTR-24 y nada más (un campo de más es un error del Worker que conviene ver pronto).
- **Latido** (``POST /v1/latido``): ``ServicioAdquisicion.latido``; con fase o equipo distintos
  de ``acquisition`` responde ``IDENTIDAD`` (409) y deja el aviso 🛑 (A6 b).
- **Ajustes** (``POST /v1/ajustes``; CTR-24 v1.4, DEC-378): guarda en TAB-36 lo que la PC dice
  que tiene (consultas usadas, topes y horario) y responde lo que Jesús puso en el tablero.
- **Tomar** (``POST /v1/trabajos/tomar``): ``ServicioAdquisicion.tomar`` (pausas, horario y tope
  de la fase 1, prioridad y latido vigente); el trabajo sale con los campos de CTR-24 y el
  ``accessMode`` del comercio en la configuración (``null`` si no lo tiene). Desde CTR-24 v1.1
  (T75) lleva ``query`` (el GTIN o modelo de un ``REQUEST``; si no, ``null``) y ``stores`` (las
  tiendas de un ``REQUEST``; si no, ``[]``). Un Worker v1 los ignora. Desde CTR-24 v1.2 (T70),
  un ``AMAZON`` lleva ``product`` (códigos de barras, marca, modelo, ``category`` y la URL de su
  ficha si ya se conoce) y ``historyDays`` (los días de historial que faltan); en los demás,
  ``null``.
- **Resultados** (``POST /v1/resultados``): el trabajo tiene que existir (si no, 404). Solo un
  trabajo ``TOMADO`` (o ``PENDIENTE``, si el barrido lo re-encoló antes de que llegara el
  resultado) recibe un resultado nuevo; en otro estado (``REINTENTO``, ``HECHO``, ``FALLIDO``)
  el resultado es una **repetición** (el Worker no vio la respuesta y lo vuelve a mandar) y se
  responde lo mismo que la primera vez, con los recibos de TAB-25, sin volver a cargar ni a
  contar la consulta.
- Con ``OK``, las observaciones pasan por **el cargador de la parte B** (``cargar_renglones``,
  el mismo camino que un archivo: validación, identificación, idempotencia, evaluación y
  reevaluación al final). Antes, el Core revisa que cada una sea ``recordType: observation`` del
  **mismo comercio del trabajo** (el cargador ya revisa que la URL sea de sus ``domains``).
  Cada observación deja un recibo con ``crawlJobId`` + ``idempotencyKey`` (DEC-349 10): la carga
  que la recibió y, si se rechazó, el motivo. Sin ``idempotencyKey``, la clave es la que calcula
  el cargador (DEC-255); si la observación ni siquiera se puede leer, ``renglon:<n>``.
- ``BLOQUEADA`` y ``ERROR`` no llevan observaciones: solo van a la bitácora y a las reglas de
  pausa y reintentos (``registrar_resultado``; CMP-60, CMP-61). Un ``errorCode`` sin consulta
  (``CODIGOS_SIN_CONSULTA``) solo puede venir con ``ERROR``.
- La carga va **antes** de cerrar el trabajo: si la base falla a la mitad, el trabajo sigue
  abierto, el Worker reintenta y el cargador reconoce lo ya guardado por su clave.
- **Descubrimientos** (``POST /v1/descubrimientos``; DEC-355, CTR-35, T77): el documento se
  lee con ``descubrimientos.leer_documento`` y se guarda en TAB-28 y TAB-29 con el filtro previo
  (A7) en una transacción. Repetido (misma ``idempotencyKey``) → la misma respuesta, sin volver
  a contar. Un ``ALTO`` deja su fila en la bitácora (``BLOQUEADA``, ``access_mode`` =
  ``navegador``, sin trabajo) y un aviso 🛑 ``DESCUBRIMIENTO_ALTO``; **no** abre pausa del
  comercio. Los ``TRACK`` los crea el planificador en su siguiente vuelta (``aTrack`` cuenta los
  productos de la página que pasaron el filtro previo).
- Un ``TRACK`` por SerpApi sale con ``prefilter.categories = [<category>]``: de ahí toma el
  Worker la ``category`` de la observación (acuerdo con T69). Tras cargar sus observaciones, los
  descubiertos de su comercio se enlazan con su publicación (TAB-29 → TAB-04).
- ``candidates`` se valida (URLs ``https`` de los ``domains`` del comercio) y no se guarda:
  el seguimiento sale de las publicaciones que ya cargó la parte B (precisión para T69).

Ningún mensaje de error lleva el contenido del cuerpo, el token ni valores (RNF-8): solo el
nombre del campo.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from oip.adquisicion.equipo import ReporteWorker, Topes, ajustes
from oip.adquisicion.planificador import Trabajo, dias_de_historial
from oip.adquisicion.servicio import ServicioAdquisicion, url_del_comercio
from oip.adquisicion.tipos import (
    CODIGOS_SIN_CONSULTA,
    EstadoPagina,
    EstadoTrabajo,
    FuenteDescubrimiento,
    Resultado,
    TipoTrabajo,
    a_utc,
)
from oip.busqueda.servicio import tiendas_del_pedido
from oip.catalogos import Categoria
from oip.configuracion import Configuracion, ModoAcceso
from oip.entradas._archivos import CAMPO_TIPO, Renglon
from oip.entradas.cargador import cargar_renglones, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.persistencia.adquisicion.protocolo import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    PaginaDescubierta,
    ProductoDescubierto,
    Recibo,
    RepositorioAdquisicion,
)
from oip.persistencia.repositorios import ErrorDeIntegridad, Repositorio

__all__ = [
    "MAX_CANDIDATOS",
    "MAX_CUERPO",
    "MAX_OBSERVACIONES",
    "CuerpoInvalido",
    "RecepcionIngesta",
    "SinConfiguracion",
    "TrabajoDesconocido",
    "leer_json",
]

#: Tope del cuerpo de una llamada (bytes). Un resultado de 500 observaciones de ~3 KB cabe.
MAX_CUERPO = 4 * 1024 * 1024
#: Observaciones por resultado (una por publicación y tienda; las sucursales de PAR-03 caben).
MAX_OBSERVACIONES = 500
#: Candidatos de descubrimiento por resultado.
MAX_CANDIDATOS = 1000
#: Duración máxima de una consulta que se acepta (24 h en milisegundos).
MAX_DURACION_MS = 86_400_000
_LARGO_CLAVE = 512
_LARGO_URL = 2048
_CODIGO_ERROR = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_EQUIPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:_-]{0,252}")
_COMERCIO = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*")

_CAMPOS_LATIDO = frozenset({"phase", "host"})
_CAMPOS_AJUSTES = frozenset({"consultas", "horario"})
_CAMPOS_CONSULTAS = frozenset({"dia", "usadasHoy", "usadasMes", "diario", "clientes", "mensual"})
_CAMPOS_HORARIO = frozenset({"desde", "hasta"})
_DIA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MAX_CONSULTAS = 1_000_000
_CAMPOS_TOMAR = frozenset({"retailer"})
_CAMPOS_RESULTADO = frozenset(
    {
        "crawlJobId",
        "outcome",
        "durationMs",
        "accessMode",
        "errorCode",
        "observations",
        "candidates",
    }
)
_ABIERTOS = (EstadoTrabajo.TOMADO, EstadoTrabajo.PENDIENTE)

#: Motivos de rechazo propios de ``oip-ingesta`` (antes del cargador), en el estilo de los del
#: cargador (CTR-05).
MOTIVO_TIPO = "TIPO DE REGISTRO NO PERMITIDO EN UN RESULTADO"
MOTIVO_COMERCIO = "COMERCIO DISTINTO DEL TRABAJO"


class CuerpoInvalido(ValueError):
    """El cuerpo no cumple CTR-24 (422). ``campo`` dice cuál; nunca lleva su valor."""

    def __init__(self, campo: str) -> None:
        super().__init__(f"cuerpo inválido ({campo})")
        self.campo = campo


class TrabajoDesconocido(LookupError):
    """``crawlJobId`` no es un trabajo de la cola (404)."""


class SinConfiguracion(RuntimeError):
    """No hay configuración activa registrada (TAB-01) para cargar (503: el Worker reintenta)."""


def _repetida(pares: list[tuple[str, Any]]) -> dict[str, Any]:
    objeto: dict[str, Any] = {}
    for clave, valor in pares:
        if clave in objeto:
            raise ValueError("clave repetida")
        objeto[clave] = valor
    return objeto


def _sin_constantes(_: str) -> Any:
    raise ValueError("NaN e Infinity no son JSON válido aquí")


def leer_json(cuerpo: bytes) -> dict[str, Any]:
    """El objeto JSON del cuerpo, con números con punto como ``Decimal`` (DEC-248). Un cuerpo
    vacío es ``{}``. Si no es un objeto JSON válido, ``CuerpoInvalido("json")``."""
    if not isinstance(cuerpo, bytes | bytearray):
        raise TypeError("cuerpo: se esperaban bytes")
    if len(cuerpo) > MAX_CUERPO:
        raise CuerpoInvalido("tamaño")
    if not cuerpo.strip():
        return {}
    try:
        datos = json.loads(
            bytes(cuerpo).decode("utf-8"),
            parse_float=Decimal,
            parse_constant=_sin_constantes,
            object_pairs_hook=_repetida,
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise CuerpoInvalido("json") from None
    if not isinstance(datos, dict):
        raise CuerpoInvalido("json")
    return datos


def _solo(datos: dict[str, Any], permitidos: frozenset[str]) -> None:
    for clave in datos:
        if clave not in permitidos:
            raise CuerpoInvalido("campo desconocido")


def _entero(valor: Any, campo: str, minimo: int, maximo: int) -> int:
    # ``type(...) is int``: ni bool ni Decimal (3.0 no es un entero, DEC-248).
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise CuerpoInvalido(campo)
    return valor


def _texto(valor: Any, campo: str, patron: re.Pattern[str]) -> str:
    if not isinstance(valor, str) or not patron.fullmatch(valor):
        raise CuerpoInvalido(campo)
    return valor


def _objeto(valor: Any, campo: str, campos: frozenset[str]) -> dict[str, Any] | None:
    """Un objeto con esos campos y ninguno más, o ``None``."""
    if valor is None:
        return None
    if not isinstance(valor, dict) or valor.keys() != campos:
        raise CuerpoInvalido(campo)
    return valor


def _iso(instante: dt.datetime | None) -> str | None:
    if instante is None:
        return None
    return instante.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _numero(valor: Decimal) -> int | str:
    """Un porcentaje de la configuración para el Worker: entero si no tiene fracción, si no
    texto decimal (nunca ``float``, DEC-248)."""
    if valor == valor.to_integral_value():
        return int(valor)
    return format(valor.normalize(), "f")


class RecepcionIngesta:
    """CMP-65 sin HTTP. Ver el docstring del módulo."""

    def __init__(
        self,
        servicio: ServicioAdquisicion,
        adquisicion: RepositorioAdquisicion,
        repositorio: Repositorio,
        configuracion: Configuracion,
        *,
        nuevo_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._servicio = servicio
        self._adq = adquisicion
        self._repo = repositorio
        self._nuevo_id = nuevo_id
        self.usar_configuracion(configuracion)

    def __repr__(self) -> str:
        return "RecepcionIngesta()"

    def usar_configuracion(self, configuracion: Configuracion) -> None:
        """Los valores que valen desde la siguiente petición del Worker (DEC-361). Si no traen
        ``acquisition``, levanta y sigue con los que tenía."""
        if configuracion.acquisition is None:
            raise ValueError("oip-ingesta necesita la sección acquisition (schemaVersion 3)")
        self._cfg = configuracion

    # --- Latido -------------------------------------------------------------------------

    def latido(self, cuerpo: bytes, ahora: dt.datetime) -> bool:
        """``True`` si la identidad es la autorizada (200); ``False`` → 409 ``IDENTIDAD``."""
        datos = leer_json(cuerpo)
        _solo(datos, _CAMPOS_LATIDO)
        fase = _entero(datos.get("phase"), "phase", 1, 2)
        equipo = _texto(datos.get("host"), "host", _EQUIPO)
        return self._servicio.latido(fase, equipo, ahora)

    # --- Ajustes de la PC (CTR-24 v1.4; DEC-378) ----------------------------------------

    def ajustes(self, cuerpo: bytes, ahora: dt.datetime) -> dict[str, Any]:
        """Guarda lo que la PC dice que tiene y responde lo que debe tener."""
        datos = leer_json(cuerpo)
        _solo(datos, _CAMPOS_AJUSTES)
        consultas = _objeto(datos.get("consultas"), "consultas", _CAMPOS_CONSULTAS)
        horario = _objeto(datos.get("horario"), "horario", _CAMPOS_HORARIO)
        dia, hoy, mes, topes, horas = None, 0, 0, None, None
        if consultas is not None:

            def n(campo: str, minimo: int = 0) -> int:
                return _entero(consultas.get(campo), f"consultas.{campo}", minimo, _MAX_CONSULTAS)

            try:
                dia = dt.date.fromisoformat(_texto(consultas.get("dia"), "consultas.dia", _DIA))
            except CuerpoInvalido:
                raise
            except ValueError:
                raise CuerpoInvalido("consultas.dia") from None
            hoy, mes = n("usadasHoy"), n("usadasMes")
            topes = Topes(n("diario", 1), n("clientes"), n("mensual", 1))
        if horario is not None:
            horas = (
                _entero(horario.get("desde"), "horario.desde", 0, 23),
                _entero(horario.get("hasta"), "horario.hasta", 1, 24),
            )
        self._adq.guardar_reporte(ReporteWorker(a_utc(ahora, "ahora"), dia, hoy, mes, topes, horas))
        pide = ajustes(self._cfg)
        t, h = pide.topes, pide.horario
        return {
            "consultas": None
            if t is None
            else {"diario": t.diario, "clientes": t.clientes, "mensual": t.mensual},
            "horario": None if h is None else {"desde": h[0], "hasta": h[1]},
        }

    # --- Tomar --------------------------------------------------------------------------

    def tomar(self, cuerpo: bytes, ahora: dt.datetime) -> dict[str, Any] | None:
        """El trabajo para el Worker en JSON de CTR-24, ya ``TOMADO``; ``None`` → 204."""
        datos = leer_json(cuerpo)
        _solo(datos, _CAMPOS_TOMAR)
        comercio = datos.get("retailer")
        if comercio is not None:
            comercio = _texto(comercio, "retailer", _COMERCIO)
        trabajo = self._servicio.tomar(ahora, comercio=comercio)
        return None if trabajo is None else self._trabajo_json(trabajo)

    def _trabajo_json(self, t: Trabajo) -> dict[str, Any]:
        comercio = self._cfg.retailers.get(t.comercio)
        modo = None if comercio is None or comercio.access_mode is None else comercio.access_mode
        prefiltro: dict[str, Any] | None = None
        descubrimiento = self._cfg.acquisition.discovery.get(t.comercio)  # type: ignore[union-attr]
        if t.categoria is not None:
            # TRACK por SerpApi (T77): el Worker toma de aquí la category de la observación.
            prefiltro = {
                "minDiscountPct": None
                if descubrimiento is None
                else _numero(descubrimiento.prefilter_min_discount_pct),
                "brands": None,
                "categories": [t.categoria],
            }
        elif t.tipo is TipoTrabajo.DISCOVER:
            if descubrimiento is not None:
                prefiltro = {
                    "minDiscountPct": _numero(descubrimiento.prefilter_min_discount_pct),
                    # S-04: la lista de marcas reconocidas por categoría todavía no está en la
                    # configuración (precisión para T69): null = sin filtro por marca.
                    "brands": None,
                    "categories": [t.objetivo],
                }
        ficha, dias = self._ficha(t) if t.tipo is TipoTrabajo.AMAZON else (None, None)
        es_pedido = t.tipo is TipoTrabajo.REQUEST
        con_tiendas = es_pedido and self._cfg.client_search is not None
        return {
            "crawlJobId": t.id,
            "kind": t.tipo.value,
            "retailer": t.comercio,
            "target": t.objetivo,
            "storeCode": t.sucursal,
            "prefilter": prefiltro,
            "deadlineAt": _iso(t.plazo),
            "accessMode": None if modo is None else ModoAcceso(modo).value,
            "query": (t.consulta or t.objetivo) if es_pedido else None,
            "stores": list(tiendas_del_pedido(t.comercio, self._cfg)) if con_tiendas else [],
            "product": ficha,
            "historyDays": dias,
            "extra": t.extra,
        }

    def _ficha(self, t: Trabajo) -> tuple[dict[str, Any] | None, int | None]:
        """``product`` e ``historyDays`` de un ``AMAZON`` (CTR-24 v1.2; T70)."""
        fuente = self._cfg.acquisition.amazon.source  # type: ignore[union-attr]
        try:
            producto = UUID(t.objetivo)
        except ValueError:
            return None, None
        metodo = "" if fuente is None else f"{fuente.via}:"
        datos = self._adq.datos_ficha(producto, t.comercio, metodo)
        if datos is None:
            return None, None
        dominios = self._cfg.retailers[t.comercio].domains
        conocida = datos.url is not None and url_del_comercio(datos.url, dominios)
        ahora = t.tomado_en or t.creado_en
        return (
            {
                "gtins": list(datos.gtins),
                "brand": datos.marca,
                "model": datos.modelo,
                "category": datos.categoria,
                "listingUrl": datos.url if conocida else None,
            },
            dias_de_historial(datos.ultima_externa, ahora, self._cfg),
        )

    # --- Resultados ---------------------------------------------------------------------

    def resultados(self, cuerpo: bytes, ahora: dt.datetime) -> dict[str, Any]:
        """Registra un resultado y devuelve ``{"accepted", "rejected"}`` (CTR-24)."""
        ahora = a_utc(ahora, "ahora")
        datos = leer_json(cuerpo)
        _solo(datos, _CAMPOS_RESULTADO)
        for obligatorio in ("crawlJobId", "outcome", "durationMs"):
            if obligatorio not in datos:
                raise CuerpoInvalido(obligatorio)
        id_trabajo = datos["crawlJobId"]
        try:
            if not isinstance(id_trabajo, str):
                raise ValueError
            id_trabajo = str(UUID(id_trabajo))
        except ValueError:
            raise CuerpoInvalido("crawlJobId") from None
        try:
            resultado = Resultado(datos["outcome"])
        except ValueError:
            raise CuerpoInvalido("outcome") from None
        duracion = _entero(datos["durationMs"], "durationMs", 0, MAX_DURACION_MS)
        modo: ModoAcceso | None = None
        if datos.get("accessMode") is not None:
            try:
                modo = ModoAcceso(datos["accessMode"])
            except ValueError:
                raise CuerpoInvalido("accessMode") from None
        codigo = datos.get("errorCode")
        if codigo is not None:
            codigo = _texto(codigo, "errorCode", _CODIGO_ERROR)
            if codigo in CODIGOS_SIN_CONSULTA and resultado is not Resultado.ERROR:
                raise CuerpoInvalido("errorCode")
        observaciones = datos.get("observations", [])
        if not isinstance(observaciones, list) or len(observaciones) > MAX_OBSERVACIONES:
            raise CuerpoInvalido("observations")
        if observaciones and resultado is not Resultado.OK:
            raise CuerpoInvalido("observations")
        candidatos = datos.get("candidates", [])
        if not isinstance(candidatos, list) or len(candidatos) > MAX_CANDIDATOS:
            raise CuerpoInvalido("candidates")

        trabajo = self._adq.leer_trabajo(id_trabajo)
        if trabajo is None:
            raise TrabajoDesconocido(id_trabajo)
        dominios = self._cfg.retailers[trabajo.comercio].domains
        for url in candidatos:
            if (
                not isinstance(url, str)
                or len(url) > _LARGO_URL
                or not url_del_comercio(url, dominios)
            ):
                raise CuerpoInvalido("candidates")
        if trabajo.estado not in _ABIERTOS:
            return self._respuesta(self._adq.recibos(trabajo.id))

        recibos = self._cargar(trabajo, observaciones, bytes(cuerpo), ahora)
        if recibos and trabajo.categoria is not None:
            self._adq.enlazar_descubiertos(trabajo.comercio)
        self._servicio.registrar_resultado(
            trabajo.id,
            resultado,
            ahora,
            duracion_ms=duracion,
            modo_acceso=modo,
            codigo_error=codigo,
        )
        return self._respuesta(recibos)

    def _cargar(
        self, trabajo: Trabajo, observaciones: list[Any], cuerpo: bytes, ahora: dt.datetime
    ) -> list[Recibo]:
        if not observaciones:
            return []
        version = self._repo.version_configuracion_activa(ahora)
        if version is None:
            raise SinConfiguracion("no hay configuración activa registrada")
        claves: dict[int, str] = {}
        motivos: dict[int, str] = {}
        renglones: list[Renglon] = []
        for numero, obs in enumerate(observaciones, start=1):
            claves[numero] = _clave(obs, numero)
            if isinstance(obs, dict) and obs.get(CAMPO_TIPO) != "observation":
                motivos[numero] = MOTIVO_TIPO
            elif isinstance(obs, dict) and obs.get("retailerCode") != trabajo.comercio:
                motivos[numero] = MOTIVO_COMERCIO
            else:
                renglones.append(Renglon(numero, obs if isinstance(obs, dict) else None))
        carga: UUID | None = None
        if renglones:
            reporte = cargar_renglones(
                f"worker-{trabajo.id}.jsonl",
                hashlib.sha256(cuerpo).hexdigest(),
                renglones,
                self._repo,
                version,
                ahora,
                nuevo_id=self._nuevo_id,
            )
            carga = reporte.id_carga
            motivos.update({r.renglon: r.motivo for r in reporte.rechazos})
        en_carga = {r.numero for r in renglones}
        recibos: list[Recibo] = []
        vistas: set[str] = set()
        for numero, clave in claves.items():
            if clave in vistas:  # la misma observación dos veces en un resultado
                continue
            vistas.add(clave)
            recibo = Recibo(
                trabajo=trabajo.id,
                clave_idempotencia=clave,
                recibido_en=ahora,
                carga=carga if numero in en_carga else None,
                motivo_rechazo=motivos.get(numero),
            )
            try:
                self._adq.guardar_recibo(recibo)
            except ErrorDeIntegridad:
                pass  # otra entrega del mismo resultado ya lo guardó
            recibos.append(recibo)
        return recibos

    # --- Descubrimientos (T77) ----------------------------------------------------------

    def descubrimientos(self, cuerpo: bytes, ahora: dt.datetime) -> dict[str, Any]:
        """Guarda una página de ofertas (CTR-35) y devuelve ``{"aceptados", "nuevos",
        "aTrack", "rejected"}`` (CTR-24, design.md §13.3)."""
        from oip.ingesta.descubrimientos import leer_documento, pasa_filtro

        ahora = a_utc(ahora, "ahora")
        documento = leer_documento(leer_json(cuerpo), self._cfg, ahora)
        previa = self._adq.pagina_descubierta(documento.clave)
        if previa is not None:
            return self._respuesta_pagina(previa)
        validos = [p for p in documento.productos if p.motivo_rechazo is None]
        id_pagina = self._nuevo_id()
        ya_tenian: dict[str, str] = {}
        if documento.categoria_oip is None:
            ya_tenian = self._adq.categorias_descubiertas(
                documento.comercio, documento.tienda, (p.item_id for p in validos)
            )
        categorias = {
            p.item_id: Categoria(ya_tenian[p.item_id])
            if p.item_id in ya_tenian
            else documento.categoria_oip
            for p in validos
        }
        productos = [
            ProductoDescubierto(
                comercio=documento.comercio,
                item_id=p.item_id,
                tienda=documento.tienda,
                url=p.url,
                modelo=p.modelo,
                nombre=p.nombre,
                precio_anterior=p.precio_anterior,
                precio_actual=p.precio_actual,
                categoria=documento.categoria,
                categoria_oip=categorias[p.item_id],
                visto_en=documento.visto_en,
                pasa_filtro=pasa_filtro(documento.comercio, p, self._cfg),
                pagina=id_pagina,
            )
            for p in validos
        ]
        ya_vistos = self._adq.descubiertos_ya_vistos(
            documento.comercio, documento.tienda, (p.item_id for p in validos)
        )
        pagina = PaginaDescubierta(
            id=id_pagina,
            clave_idempotencia=documento.clave,
            comercio=documento.comercio,
            fuente=documento.fuente.value,
            categoria=documento.categoria,
            categoria_oip=None if documento.categoria_oip is None else documento.categoria_oip,
            url=documento.url,
            nao=documento.nao,
            tienda=documento.tienda,
            visto_en=documento.visto_en,
            estado=documento.estado.value,
            motivo=None if documento.motivo is None else documento.motivo.value,
            recibida_en=ahora,
            aceptados=len(productos),
            nuevos=len(productos) - ya_vistos,
            a_track=sum(1 for p in productos if p.pasa_filtro),
            rechazados=tuple(
                (p.item_id, p.motivo_rechazo)
                for p in documento.productos
                if p.motivo_rechazo is not None
            ),
        )
        consulta: ConsultaRegistrada | None = None
        aviso: AvisoAdquisicion | None = None
        if documento.estado is EstadoPagina.ALTO:
            if documento.fuente is FuenteDescubrimiento.NAVEGADOR:
                consulta = ConsultaRegistrada(
                    id=self._nuevo_id(),
                    trabajo=None,
                    comercio=documento.comercio,
                    instante=a_utc(documento.visto_en, "vistoEn"),
                    resultado=Resultado.BLOQUEADA,
                    fase=self._cfg.acquisition.phase,  # type: ignore[union-attr]
                    modo_acceso=FuenteDescubrimiento.NAVEGADOR.value,
                    codigo_error=pagina.motivo,
                )
            aviso = AvisoAdquisicion(
                id=self._nuevo_id(),
                clase=ClaseAvisoAdquisicion.DESCUBRIMIENTO_ALTO,
                levantado_en=ahora,
                comercio=documento.comercio,
                motivo=pagina.motivo,
            )
        if not self._adq.guardar_descubrimiento(pagina, productos, consulta=consulta, aviso=aviso):
            # Otra entrega de la misma página llegó antes: se responde lo que ella guardó.
            guardada = self._adq.pagina_descubierta(documento.clave)
            if guardada is not None:
                return self._respuesta_pagina(guardada)
        return self._respuesta_pagina(pagina)

    @staticmethod
    def _respuesta_pagina(pagina: PaginaDescubierta) -> dict[str, Any]:
        return {
            "aceptados": pagina.aceptados,
            "nuevos": pagina.nuevos,
            "aTrack": pagina.a_track,
            "rejected": [{"itemId": i, "reason": m} for i, m in pagina.rechazados],
        }

    @staticmethod
    def _respuesta(recibos: list[Recibo] | tuple[Recibo, ...]) -> dict[str, Any]:
        rechazados = [r for r in recibos if r.motivo_rechazo is not None]
        return {
            "accepted": len(recibos) - len(rechazados),
            "rejected": [
                {"idempotencyKey": r.clave_idempotencia, "reason": r.motivo_rechazo}
                for r in rechazados
            ],
        }


def _clave(obs: Any, numero: int) -> str:
    """La clave del recibo (DEC-349 10): ``idempotencyKey`` si la trae; si no, la que calcula el
    cargador (DEC-255); si no se puede leer, ``renglon:<n>``."""
    if isinstance(obs, dict):
        propia = obs.get("idempotencyKey")
        if isinstance(propia, str) and propia.strip() and len(propia) <= _LARGO_CLAVE:
            return propia
        try:
            sin_tipo = {k: v for k, v in obs.items() if k != CAMPO_TIPO}
            calculada = clave_idempotencia(leer_observacion(sin_tipo))
        except (ValueError, TypeError, ArithmeticError):
            calculada = ""
        if calculada and len(calculada) <= _LARGO_CLAVE:
            return calculada
    return f"renglon:{numero}"
