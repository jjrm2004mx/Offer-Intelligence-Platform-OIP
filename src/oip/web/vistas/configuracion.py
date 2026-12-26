"""Pantallas de Configuración (CMP-96; DEC-361, DEC-362): ver y cambiar los valores que usa OIP
sin tocar archivos en el servidor.

- ``/configuracion``: las secciones por tema con sus valores principales y un buscador.
- ``/configuracion/<sección>``: sus valores; cada cambio enseña qué pasaría con las ofertas antes
  de guardar, y al guardar hay "Deshacer".
- ``/configuracion/historial``: cada versión con lo que cambió, y volver a cualquiera.

Todo lo que se decide está en ``oip.configurable``; aquí solo se arma lo que se pinta. Guardar
pide una sesión de usuario: un token ``Bearer`` lee, no cambia la configuración. Cada formulario
lleva la versión con la que se pintó; si otra pestaña guardó mientras tanto, la página vuelve con
lo escrito y nada se pierde.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from oip.adquisicion.equipo import (
    ReporteWorker,
    Topes,
    ajustes,
    dia_en_que_se_acaban,
    ya_los_tomo,
)
from oip.catalogos import Nivel
from oip.configurable.archivo import AUTOR_DE_ARCHIVO
from oip.configurable.cambios import Cambio
from oip.configurable.catalogo import (
    TEMAS,
    Campo,
    Coleccion,
    Grupo,
    Seccion,
    Tabla,
    Tipo,
    clave_de,
    protegidos,
    secciones,
    valor_en,
)
from oip.configurable.edicion import (
    CLAVE_NUEVA,
    MESES,
    Formulario,
    como_texto,
    es_distinto,
    escrito_en,
    leido,
)
from oip.configurable.impacto import Impacto, Movimiento, Sentido, pasan_el_filtro
from oip.configurable.servicio import (
    Configurador,
    NoHayCambios,
    Paso,
    Propuesta,
    SeccionDesconocida,
    SinConfiguracion,
    VersionDesconocida,
)
from oip.configuracion import Configuracion, datos_de_configuracion
from oip.lectura import textos
from oip.lectura.formato import Codigo, Momento, Monto
from oip.persistencia.configurable import MAX_NOTA, BaseCambiada, NoSePuedeGuardar, TipoCambio
from oip.persistencia.configurable import Cambio as CambioGuardado
from oip.persistencia.repositorios import VersionConfiguracion
from oip.web.api import ErrorApi
from oip.web.vistas._comun import (
    _es_fragmento,
    _Formulario,
    _pantalla,
    _responder,
    con_formulario,
    pagina_de_error,
)

router = APIRouter()

_RUTA = "/configuracion"
_ACTIVA = "configuracion"
#: Las listas de marcas y productos pueden ser largas.
_MAX_FORMULARIO = 512 * 1024
_VERSIONES = 30
_MOVIMIENTOS = 12
_CAMBIOS_A_LA_VISTA = 6
#: Sin avance tanto tiempo después de guardar, algo no está corriendo.
_ESPERA_MIN = 10
_CIFRAS = 18  # el número de una versión cabe en un BIGINT
_LARGO_DE_MONTO = 8  # 1,500.00
_MILLON = 1_000_000
_SIN_CONFIGURACION = (
    "La base todavía no tiene una configuración. Cárgala una vez con oip config cargar."
)
_DE_LA_API = "Guardar un cambio pide entrar con tu usuario; un token solo puede leer."


# --- Lo que se pinta -------------------------------------------------------------------------


@dataclass(frozen=True)
class Control:
    """Un campo listo para el formulario: lo que lleva escrito, su error y, si ya no es lo
    guardado, cómo se lee lo que había."""

    campo: Campo
    nombre: str
    id: str
    rotulo: str
    textos: tuple[str, ...]
    error: str | None = None
    antes: str | None = None

    @property
    def texto(self) -> str:
        return self.textos[-1] if self.textos else ""

    @property
    def largo(self) -> int:
        """El ancho de un campo de número, en caracteres (las clases ``largo-*`` del CSS). Sale
        de su tipo y de su máximo para que cada columna se vea pareja."""
        if (self.campo.maximo or 0) >= _MILLON or len(self.texto) > _LARGO_DE_MONTO:
            return 11
        return _LARGO_DE_MONTO if self.campo.tipo is Tipo.MONTO else 5


@dataclass(frozen=True)
class Renglon:
    """Un renglón de una colección: uno guardado (con su casilla para quitarlo) o uno nuevo (con
    el campo de su clave)."""

    clave: str
    controles: tuple[Control, ...]
    quitar: str = ""
    quitado: bool = False
    nuevo: Control | None = None


def _id(nombre: str) -> str:
    return "c-" + nombre.replace("+", "n").replace(".", "-")


class _Hoja:
    """Los valores de una sección: lo guardado y, encima, lo escrito."""

    def __init__(
        self,
        seccion: Seccion,
        guardada: Configuracion,
        escrito: Formulario | None = None,
        errores: Mapping[str, str] | None = None,
        propuestos: Mapping[str, str] | None = None,
    ) -> None:
        """``propuestos``: con qué se llena un campo que todavía no tiene nada guardado."""
        self.seccion = seccion
        self._datos = datos_de_configuracion(guardada)
        self._escrito = escrito or {}
        self._errores = errores or {}
        self._propuestos = propuestos or {}

    def control(self, campo: Campo) -> Control:
        actual = valor_en(self._datos, campo.ruta)
        escrito = escrito_en(self._escrito, campo)
        textos = como_texto(campo, actual) if escrito is None else tuple(t for t in escrito if t)
        if escrito is None and actual is None and campo.clave in self._propuestos:
            textos = (self._propuestos[campo.clave],)
        cambio = escrito is not None and es_distinto(campo, escrito, actual)
        return Control(
            campo,
            campo.clave,
            _id(campo.clave),
            campo.nombre,
            textos,
            self._errores.get(campo.clave),
            leido(campo, actual) if cambio else None,
        )

    def _nuevo(self, campo: Campo, nombre: str) -> Control:
        escrito = self._escrito.get(nombre, ())
        return Control(
            campo,
            nombre,
            _id(nombre),
            campo.etiqueta,
            tuple(t for t in escrito if t),
            self._errores.get(nombre),
        )

    def renglones(self, c: Coleccion) -> list[Renglon]:
        base = clave_de(c.ruta)
        lista = [
            Renglon(
                clave,
                tuple(self.control(campo) for campo in c.campos_de(clave)),
                quitar=f"{base}.{clave}.quitar",
                quitado=bool(self._escrito.get(f"{base}.{clave}.quitar")),
            )
            for clave in c.claves
        ]
        de_la_clave = Campo((CLAVE_NUEVA,), c.encabezado, Tipo.TEXTO, c.ayuda)
        for n in range(1, c.nuevas + 1):
            prefijo = f"{base}.+{n}"
            lista.append(
                Renglon(
                    "",
                    tuple(
                        self._nuevo(campo, f"{prefijo}.{campo.clave}" if campo.clave else prefijo)
                        for campo in c.campos
                    ),
                    nuevo=self._nuevo(de_la_clave, f"{prefijo}.{CLAVE_NUEVA}"),
                )
            )
        return lista

    def _pieza(self, pieza: Campo | Tabla | Coleccion) -> dict[str, Any]:
        if isinstance(pieza, Campo):
            return {"tipo": "campo", "c": self.control(pieza)}
        if isinstance(pieza, Coleccion):
            return {"tipo": "coleccion", "de": pieza, "renglones": self.renglones(pieza)}
        filas = [
            {
                "titulo": fila.titulo,
                "nivel": Codigo.de(Nivel(fila.codigo)) if fila.codigo else None,
                "celdas": [
                    [self.control(p) if isinstance(p, Campo) else p for p in celda]
                    for celda in fila.celdas
                ],
            }
            for fila in pieza.filas
        ]
        return {"tipo": "tabla", "encabezados": pieza.encabezados, "filas": filas}

    def grupos(self) -> list[dict[str, Any]]:
        """Cada grupo con sus piezas; los campos seguidos van juntos en una lista."""
        return [{"g": g, "piezas": self._juntas(g)} for g in self.seccion.grupos]

    def _juntas(self, grupo: Grupo) -> list[dict[str, Any]]:
        salida: list[dict[str, Any]] = []
        for pieza in map(self._pieza, grupo.piezas):
            if pieza["tipo"] != "campo":
                salida.append(pieza)
            elif salida and salida[-1]["tipo"] == "campos":
                salida[-1]["controles"].append(pieza["c"])
            else:
                salida.append({"tipo": "campos", "controles": [pieza["c"]]})
        return salida

    def controles(self) -> list[Control]:
        """Todos, para actualizar el estado de cada uno en la vista previa."""
        lista = [self.control(campo) for campo in self.seccion.campos()]
        for coleccion in self.seccion.colecciones():
            for renglon in self.renglones(coleccion):
                if renglon.nuevo is not None:
                    lista += [renglon.nuevo, *renglon.controles]
        return lista


@dataclass(frozen=True)
class _DeNivel:
    """Cuántas ofertas hay de un nivel ahora y cuántas habría."""

    codigo: Codigo
    antes: int
    despues: int


@dataclass(frozen=True)
class _Movida:
    """Una oferta que cambia de nivel o de resultado."""

    href: str
    producto: str
    antes: Codigo
    despues: Codigo


@dataclass(frozen=True)
class Efecto:
    """Qué pasaría al guardar, en frases y con las ofertas que se mueven."""

    frases: tuple[str, ...]
    niveles: tuple[_DeNivel, ...] = ()
    ganancia: tuple[Monto, Monto] | None = None
    movidas: tuple[_Movida, ...] = ()
    otras: int = 0


def _cuantas(n: int, una: str, varias: str) -> str:
    return f"{n:,} {una if n == 1 else varias}"


def _frase_de_ofertas(i: Impacto) -> str:
    if not i.total:
        return "Todavía no hay ofertas vigentes para comparar."
    sube, baja = i.cuantas(Sentido.SUBE), i.cuantas(Sentido.BAJA)
    cambia = i.cuantas(Sentido.CAMBIA)
    tuyas = "Tu única oferta" if i.total == 1 else f"Ninguna de tus {i.total:,} ofertas"
    if not i.movimientos:
        no = " no" if i.total == 1 else ""
        if i.ganancia_antes == i.ganancia_despues:
            return f"{tuyas}{no} cambia de nivel."
        return f"{tuyas}{no} cambia de nivel, pero sí cambia lo que dejan."
    de_nivel = [
        _cuantas(n, uno, varias)
        for n, uno, varias in ((sube, "sube", "suben"), (baja, "baja", "bajan"))
        if n
    ]
    partes = [" y ".join(de_nivel) + " de nivel"] if de_nivel else []
    if cambia:
        partes.append(_cuantas(cambia, "cambia de resultado", "cambian de resultado"))
    return f"De tus {_cuantas(i.total, 'oferta', 'ofertas')}, {'; '.join(partes)}."


def _movida(m: Movimiento) -> _Movida:
    return _Movida(f"/evaluaciones/{m.id}", m.producto, Codigo.de(m.antes), Codigo.de(m.despues))


def _efecto_en_ofertas(i: Impacto) -> Efecto:
    frases = [_frase_de_ofertas(i)]
    if i.avisos:
        frases.append(_cuantas(i.avisos, "te llegaría como aviso.", "te llegarían como avisos."))
    if i.fallidas:
        frases.append(
            _cuantas(
                i.fallidas,
                "no se pudo calcular: se queda como está.",
                "no se pudieron calcular: se quedan como están.",
            )
        )
    if not i.completo:
        frases.append(f"Se revisaron {i.revisadas:,}; las demás se calculan al guardar.")
    niveles = tuple(
        _DeNivel(Codigo.de(nivel), i.antes[nivel], i.despues[nivel])
        for nivel in Nivel
        if i.antes[nivel] != i.despues[nivel]
    )
    cambia = i.ganancia_antes != i.ganancia_despues
    return Efecto(
        tuple(frases),
        niveles,
        (Monto.de(i.ganancia_antes), Monto.de(i.ganancia_despues)) if cambia else None,
        tuple(_movida(m) for m in i.movimientos[:_MOVIMIENTOS]),
        max(0, len(i.movimientos) - _MOVIMIENTOS),
    )


#: Cuándo se nota un cambio que no vuelve a calcular las ofertas, por el inicio de su ruta.
_CUANDO = (
    (("alerts.",), "Se usa desde el próximo aviso; los que ya te llegaron no se repiten."),
    (
        ("trips.", "stores.", "records.store_history."),
        "Los viajes se vuelven a calcular en un par de minutos.",
    ),
    (
        ("client_search.",),
        "Se usa desde la próxima búsqueda; las que ya terminaron se quedan igual.",
    ),
    (
        ("acquisition.worker.",),
        "Tu PC lo toma en un par de minutos si está encendida y con la VPN conectada; si no, "
        "cuando vuelva.",
    ),
    (
        ("acquisition.tracking.", "acquisition.amazon.", "acquisition.worker_silence_minutes"),
        "Se usa desde la siguiente vuelta, en un par de minutos.",
    ),
)


#: Lo que trae al mes el plan gratis de SerpApi.
_GRATIS_AL_MES = 250
_DIAS_DEL_MES = 30


def _consultas_de_serpapi(c: Configuracion) -> int:
    """Lo más que pediría al día con lo que está encendido."""
    topes = ajustes(c).topes
    return 0 if topes is None else topes.diario


def _frases_de_comercios(antes: Configuracion, despues: Configuracion) -> list[str]:
    """Qué empieza, qué se detiene y cuánto gasta encender o apagar un comercio."""
    frases: list[str] = []
    for codigo, r in despues.retailers.items():
        if bool(antes.retailers[codigo].active) == bool(r.active):
            continue
        nombre = textos.comercio(codigo)
        frases.append(
            f"{nombre} se enciende: empieza a consultarse en un par de minutos."
            if r.active
            else f"{nombre} se apaga: ya no se consulta. Lo que encontró se queda."
        )
        if r.active and r.amazon_listing:
            frases.append("Sin el plan de Keepa y su llave en tu PC, sus lecturas van a fallar.")
    hoy, nuevas = _consultas_de_serpapi(antes), _consultas_de_serpapi(despues)
    if nuevas > hoy:
        al_mes = nuevas * _DIAS_DEL_MES
        propio = None if (t := ajustes(despues).topes) is None else t.mensual
        plan = propio or _GRATIS_AL_MES
        frases.append(
            f"SerpApi: de {hoy:,} a {nuevas:,} consultas al día como máximo, unas {al_mes:,} al "
            "mes."
            + (
                f" {'Tu plan' if propio else 'El plan gratis'} trae {plan:,}, y tu PC se detiene "
                "al llegar a su tope."
                if al_mes > plan
                else ""
            )
        )
    elif nuevas < hoy:
        frases.append(f"SerpApi: de {hoy:,} a {nuevas:,} consultas al día como máximo.")
    return frases


def _frases_de_lo_demas(
    solicitud: Request, cambios: Sequence[Cambio], antes: Configuracion, despues: Configuracion
) -> list[str]:
    claves = [c.clave for c in cambios]
    frases = [frase for inicios, frase in _CUANDO if any(c.startswith(inicios) for c in claves)]
    if any(c.startswith("acquisition.discovery.") for c in claves):
        descubiertos = solicitud.app.state.consultas.descubiertos(_ahora(solicitud))
        hoy, nuevos = (pasan_el_filtro(descubiertos, c) for c in (antes, despues))
        frases.append(
            f"De {_cuantas(len(descubiertos), 'artículo descubierto', 'artículos descubiertos')}, "
            f"{nuevos:,} pasarían el filtro; con los valores de ahora, {hoy:,}."
            if descubiertos
            else "Aplica a lo que se descubra desde que guardes."
        )
    return frases + _frases_de_comercios(antes, despues)


def _efecto(solicitud: Request, activa: VersionConfiguracion, nueva: Any, cambios: Any) -> Efecto:
    """Todo lo que cambiaría al guardar ``nueva``."""
    impacto = _config(solicitud).impacto(activa, nueva, _ahora(solicitud))
    en_ofertas = Efecto(()) if impacto is None else _efecto_en_ofertas(impacto)
    demas = _frases_de_lo_demas(solicitud, cambios, activa.configuracion.contenido, nueva.contenido)
    return Efecto(
        (*en_ofertas.frases, *demas),
        en_ofertas.niveles,
        en_ofertas.ganancia,
        en_ofertas.movidas,
        en_ofertas.otras,
    )


# --- Avance del recálculo --------------------------------------------------------------------


def _avance(solicitud: Request, cambio: CambioGuardado | None, *, terminado: bool) -> Any:
    """El recálculo de la versión activa para ``_config_avance.html``; ``None`` si no hay nada
    que contar. ``terminado``: también cuando ya acabó."""
    if cambio is None or not cambio.recalcula or not (cambio.recalculando or terminado):
        return None
    avance = cambio.avance
    minutos = (_ahora(solicitud) - cambio.guardado_en).total_seconds() / 60
    return {
        "sigue": cambio.recalculando,
        "empezo": avance is not None,
        "detenido": avance is None and minutos >= _ESPERA_MIN,
        "hechas": 0 if avance is None else avance.hechas,
        "total": 0 if avance is None else avance.total,
        "cambiaron": 0 if avance is None else avance.cambiaron,
    }


# --- Atajos ----------------------------------------------------------------------------------


def _config(solicitud: Request) -> Configurador:
    configurador = solicitud.app.state.configurador
    if configurador is None:
        raise SinConfiguracion("el servicio no tiene repositorio de cambios")
    return configurador  # type: ignore[no-any-return]


def _ahora(solicitud: Request) -> datetime:
    return solicitud.app.state.reloj()  # type: ignore[no-any-return]


def _momento(solicitud: Request, version: VersionConfiguracion, instante: datetime) -> Momento:
    zona = version.configuracion.contenido.general.timezone
    return Momento.desde(instante, zona, _ahora(solicitud))


def _usuario(solicitud: Request) -> str | None:
    return solicitud.app.state.acceso.usuario_de(solicitud)  # type: ignore[no-any-return]


def _vista_de_configuracion[**P](vista: Callable[P, Response]) -> Callable[P, Response]:
    """Los errores que no son de un campo, como pantalla."""

    @functools.wraps(vista)
    def envuelta(*args: P.args, **kwargs: P.kwargs) -> Response:
        solicitud: Any = args[0] if args else kwargs["solicitud"]
        try:
            return vista(*args, **kwargs)
        except SinConfiguracion:
            return pagina_de_error(solicitud, 503, _SIN_CONFIGURACION)
        except SeccionDesconocida:
            return pagina_de_error(solicitud, 404, "Esa sección de Configuración no existe.")
        except VersionDesconocida:
            return pagina_de_error(solicitud, 404, "Esa versión no existe.")

    return _pantalla(envuelta)


def _titulo_de_cambio(cambio: CambioGuardado | None, quien: str | None, cuantos: int | None) -> str:
    """Qué fue esa versión, en segunda persona si la guardó quien la está viendo."""
    if cambio is None or cambio.autor == AUTOR_DE_ARCHIVO:
        return "Se cargó desde un archivo"
    propio = quien is not None and cambio.autor == quien
    if cambio.tipo is TipoCambio.REGRESO:
        return "Volviste a valores anteriores" if propio else f"{cambio.autor} volvió atrás"
    valores = "valores" if cuantos is None else _cuantas(cuantos, "valor", "valores")
    return f"Cambiaste {valores}" if propio else f"{cambio.autor} cambió {valores}"


# --- Formularios -----------------------------------------------------------------------------


_con_formulario = functools.partial(con_formulario, maximo=_MAX_FORMULARIO)


def _numero(campos: Mapping[str, Sequence[str]], nombre: str) -> int:
    texto = (campos.get(nombre) or [""])[-1]
    if not (texto.isascii() and texto.isdigit()) or len(texto) > _CIFRAS:
        raise ErrorApi(400, "El formulario no está completo. Abre la pantalla de nuevo.")
    return int(texto)


# --- Índice ----------------------------------------------------------------------------------


def _destacado(datos: Mapping[str, Any], seccion: Seccion, ruta: str) -> str:
    """El valor de una tarjeta: el de su campo o cuántos renglones hay."""
    for campo in seccion.campos():
        if campo.clave == ruta:
            return leido(campo, valor_en(datos, campo.ruta))
    renglones = valor_en(datos, tuple(ruta.split("."))) or {}
    return f"{len(renglones):,}" if renglones else "Ninguna"


def _tarjetas(lista: Sequence[Seccion], datos: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "titulo": tema,
            "secciones": [
                {
                    "s": s,
                    "valores": [
                        (rotulo, _destacado(datos, s, ruta)) for rotulo, ruta in s.destacados
                    ],
                }
                for s in lista
                if s.tema == tema
            ],
        }
        for tema in TEMAS
        if any(s.tema == tema for s in lista)
    ]


@router.get(_RUTA)
@_vista_de_configuracion
def indice(solicitud: Request) -> Response:
    p = _Formulario(solicitud, frozenset({"q"}))
    texto = (p.uno("q") or "").strip()
    config = _config(solicitud)
    activa = config.activa(_ahora(solicitud))
    cambio = config.ultimo_cambio(_ahora(solicitud))
    contenido = activa.configuracion.contenido
    lista = secciones(contenido)
    contexto: dict[str, Any] = {
        "q": texto,
        "hallazgos": [
            {"h": h, "href": f"{_RUTA}/{h.seccion.slug}#{_id(h.campo.clave)}"}
            for h in config.buscar(activa, texto)
        ],
        "temas": _tarjetas(lista, datos_de_configuracion(contenido)),
        "protegidos": protegidos(contenido),
    }
    if _es_fragmento(solicitud):
        return _responder(solicitud, "_config_resultados.html", **contexto)
    cambios = config.cambios_de(_ahora(solicitud))
    return _responder(
        solicitud,
        "configuracion.html",
        activa=_ACTIVA,
        version=activa.configuracion.version,
        titulo_de_cambio=_titulo_de_cambio(cambio, _usuario(solicitud), len(cambios) or None),
        cambio=cambio,
        guardada=_momento(solicitud, activa, activa.cargada_en),
        avance=_avance(solicitud, cambio, terminado=False),
        puede_guardar=config.puede_guardar,
        **contexto,
    )


@router.get(f"{_RUTA}/avance")
@_vista_de_configuracion
def avance(solicitud: Request) -> Response:
    """La banda del recálculo, que se pide sola mientras no termina."""
    _Formulario(solicitud, frozenset())
    cambio = _config(solicitud).ultimo_cambio(_ahora(solicitud))
    return _responder(
        solicitud, "_config_avance.html", avance=_avance(solicitud, cambio, terminado=True)
    )


# --- Historial y volver ----------------------------------------------------------------------


def _paso(solicitud: Request, activa: VersionConfiguracion, paso: Paso) -> dict[str, Any]:
    cambio = paso.guardada.cambio
    cambios = paso.cambios
    return {
        "id": paso.guardada.id,
        "version": paso.guardada.version,
        "archivo": paso.guardada.archivo if cambio is None else None,
        "titulo": _titulo_de_cambio(
            cambio, _usuario(solicitud), None if cambios is None else len(cambios)
        ),
        "momento": _momento(solicitud, activa, paso.guardada.cargada_en),
        "nota": None if cambio is None else cambio.nota,
        "activa": paso.activa,
        "cambios": cambios,
        "visibles": (cambios or ())[:_CAMBIOS_A_LA_VISTA],
        "otros": (cambios or ())[_CAMBIOS_A_LA_VISTA:],
    }


@router.get(f"{_RUTA}/historial")
@_vista_de_configuracion
def historial(solicitud: Request) -> Response:
    p = _Formulario(solicitud, frozenset({"guardado"}))
    config, ahora = _config(solicitud), _ahora(solicitud)
    activa = config.activa(ahora)
    guardado = _lo_guardado(solicitud, activa, p.uno("guardado"))
    return _responder(
        solicitud,
        "configuracion_historial.html",
        activa=_ACTIVA,
        pasos=[_paso(solicitud, activa, paso) for paso in config.historial(ahora, _VERSIONES)],
        guardado=guardado,
        base=activa.id,
        avance=_avance(solicitud, config.ultimo_cambio(ahora), terminado=guardado is not None),
        puede_guardar=config.puede_guardar,
    )


@router.get(f"{_RUTA}/historial/{{numero}}")
@_vista_de_configuracion
def version(solicitud: Request, numero: str) -> Response:
    """Volver a una versión: qué valores cambian y qué pasaría con las ofertas, antes de hacerlo."""
    _Formulario(solicitud, frozenset())
    config, ahora = _config(solicitud), _ahora(solicitud)
    if not (numero.isascii() and numero.isdigit()) or len(numero) > _CIFRAS:
        raise VersionDesconocida(numero)
    regreso = config.regreso(int(numero), ahora)
    efecto = None
    if regreso.configuracion is not None and regreso.cambios:
        efecto = _efecto(solicitud, regreso.activa, regreso.configuracion, regreso.cambios)
    return _responder(
        solicitud,
        "configuracion_version.html",
        activa=_ACTIVA,
        destino=regreso.destino,
        momento=_momento(solicitud, regreso.activa, regreso.destino.cargada_en),
        base=regreso.activa.id,
        es_la_activa=regreso.destino.id == regreso.activa.id,
        se_puede=regreso.configuracion is not None,
        cambios=regreso.cambios,
        efecto=efecto,
        puede_guardar=config.puede_guardar,
    )


@_vista_de_configuracion
def _regresar(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    config, ahora = _config(solicitud), _ahora(solicitud)
    numero, base = _numero(campos, "version"), _numero(campos, "base")
    slug = (campos.get("seccion") or [""])[-1]
    regreso = config.regreso(numero, ahora)
    destino = f"{_RUTA}/historial"
    if any(s.slug == slug for s in secciones(regreso.activa.configuracion.contenido)):
        destino = f"{_RUTA}/{slug}"
    if regreso.configuracion is None or base != regreso.activa.id:
        # Alguien guardó mientras tanto, o esos valores no se pueden usar: se revisa primero.
        return RedirectResponse(f"{_RUTA}/historial/{numero}", status_code=303)
    autor = _usuario(solicitud)
    if autor is None:
        raise ErrorApi(403, _DE_LA_API)
    try:
        nueva = config.guardar(
            regreso.activa, regreso.configuracion, ahora, autor=autor, restaurada=numero
        )
    except (BaseCambiada, NoHayCambios):
        return RedirectResponse(f"{_RUTA}/historial/{numero}", status_code=303)
    except NoSePuedeGuardar:
        raise ErrorApi(403, "El tablero no tiene permiso de guardar la configuración.") from None
    return RedirectResponse(f"{destino}?guardado={nueva.id}", status_code=303)


@router.post(f"{_RUTA}/regresar")
async def enviar_regresar(solicitud: Request) -> Response:
    return await _con_formulario(solicitud, _regresar)


# --- Tu PC (DEC-378) -------------------------------------------------------------------------


@dataclass(frozen=True)
class _TuPc:
    """Lo último que dijo la PC, y si ya usa lo que pide el tablero."""

    visto: Momento
    al_corriente: bool
    responde: bool
    topes: Topes | None
    usadas_hoy: int
    usadas_mes: int
    quedan: int
    horario: str | None
    se_acaban: str | None
    acabadas: bool


def _lo_de_la_pc(solicitud: Request) -> dict[str, str]:
    """Lo que tiene la PC, para llenar los campos que Jesús todavía no guarda en el tablero."""
    r: ReporteWorker | None = solicitud.app.state.consultas.reporte_worker()
    valores: dict[str, int | None] = {}
    if r is not None and r.topes is not None:
        valores["monthly_cap"] = r.topes.mensual
    if r is not None and r.horario is not None:
        valores["start_hour"], valores["end_hour"] = r.horario
    return {f"acquisition.worker.{k}": str(v) for k, v in valores.items() if v is not None}


def _tu_pc(solicitud: Request, activa: VersionConfiguracion) -> _TuPc | None:
    """``None`` si la PC todavía no manda sus datos (Worker anterior a T93)."""
    r: ReporteWorker | None = solicitud.app.state.consultas.reporte_worker()
    c = activa.configuracion.contenido
    if r is None or c.acquisition is None:
        return None
    ahora = _ahora(solicitud)
    hoy = ahora.astimezone(ZoneInfo(c.general.timezone)).date()
    # Un reporte de ayer ya no cuenta para hoy; uno del mes pasado, tampoco para este mes.
    del_dia = r.dia == hoy
    del_mes = r.dia is not None and (r.dia.year, r.dia.month) == (hoy.year, hoy.month)
    usadas_hoy, usadas_mes = r.usadas_hoy * del_dia, r.usadas_mes * del_mes
    acaban = quedan = None
    if r.topes is not None and r.topes.mensual is not None:
        quedan = max(0, r.topes.mensual - usadas_mes)
        acaban = dia_en_que_se_acaban(hoy, usadas_hoy, usadas_mes, r.topes.diario, r.topes.mensual)
    silencio = timedelta(minutes=c.acquisition.worker_silence_minutes)
    return _TuPc(
        visto=_momento(solicitud, activa, r.recibido_en),
        al_corriente=ya_los_tomo(r, ajustes(c)),
        responde=ahora - r.recibido_en < silencio,
        topes=r.topes,
        usadas_hoy=usadas_hoy,
        usadas_mes=usadas_mes,
        quedan=quedan or 0,
        horario=None if r.horario is None else f"{r.horario[0]}:00 a {r.horario[1]}:00",
        se_acaban=None if acaban is None else f"{acaban.day} de {MESES[acaban.month - 1]}",
        acabadas=acaban == hoy,
    )


# --- Una sección -----------------------------------------------------------------------------


def _pintar(
    solicitud: Request,
    activa: VersionConfiguracion,
    hoja: _Hoja,
    estado: int = 200,
    **contexto: Any,
) -> HTMLResponse:
    base = {
        "nota": "",
        "guardado": None,
        "generales": (),
        "errores": [],
        "movida": False,
        "sin_cambios": False,
        "avance": None,
    }
    return _responder(
        solicitud,
        "configuracion_seccion.html",
        estado,
        activa=_ACTIVA,
        s=hoja.seccion,
        lista=secciones(activa.configuracion.contenido),
        base=activa.id,
        grupos=hoja.grupos(),
        meses=MESES,
        puede_guardar=_config(solicitud).puede_guardar,
        # Encender un comercio no quita su pausa (DEC-375): se dice donde está el interruptor.
        pausas=solicitud.app.state.consultas.hoy(_ahora(solicitud)).pausas
        if hoja.seccion.slug == "comercios"
        else (),
        es_tu_pc=hoja.seccion.slug == "pc",
        pc=_tu_pc(solicitud, activa) if hoja.seccion.slug == "pc" else None,
        max_nota=MAX_NOTA,
        **{**base, **contexto},
    )


def _lo_guardado(solicitud: Request, activa: VersionConfiguracion, numero: str | None) -> Any:
    """El mensaje de "Listo": solo para la versión activa, que es la que se puede deshacer."""
    config = _config(solicitud)
    if numero != str(activa.id):
        return None
    cambio = config.ultimo_cambio(_ahora(solicitud))
    if cambio is None:
        return None
    cambios = config.cambios_de(_ahora(solicitud))
    return {
        "cambio": cambio,
        "cambios": cambios,
        "regreso": cambio.tipo is TipoCambio.REGRESO,
        # Volver no mueve los comercios (DEC-367): se deshace con su interruptor.
        "se_deshace": any(not c.clave.startswith("retailers.") for c in cambios),
    }


@router.get(f"{_RUTA}/{{slug}}")
@_vista_de_configuracion
def seccion(solicitud: Request, slug: str) -> Response:
    p = _Formulario(solicitud, frozenset({"guardado", "sin_cambios"}))
    config = _config(solicitud)
    activa = config.activa(_ahora(solicitud))
    hoja = _Hoja(
        config.seccion(activa, slug),
        activa.configuracion.contenido,
        propuestos=_lo_de_la_pc(solicitud) if slug == "pc" else None,
    )
    guardado = _lo_guardado(solicitud, activa, p.uno("guardado"))
    cambio = config.ultimo_cambio(_ahora(solicitud))
    return _pintar(
        solicitud,
        activa,
        hoja,
        guardado=guardado,
        sin_cambios=p.uno("sin_cambios") is not None,
        avance=_avance(solicitud, cambio, terminado=guardado is not None),
    )


def _lo_escrito(solicitud: Request, propuesta: Propuesta) -> tuple[_Hoja, dict[str, Any]]:
    """La sección con lo escrito encima y lo que enseña la barra de guardar: los errores o, si no
    hay, los cambios y su efecto."""
    edicion = propuesta.edicion
    contenido = propuesta.activa.configuracion.contenido
    hoja = _Hoja(propuesta.seccion, contenido, edicion.escrito, edicion.errores)
    efecto = None
    if edicion.configuracion is not None and propuesta.cambios:
        efecto = _efecto(solicitud, propuesta.activa, edicion.configuracion, propuesta.cambios)
    return hoja, {
        "errores": [c for c in hoja.controles() if c.error],
        "generales": edicion.generales,
        "cambios": propuesta.cambios,
        "efecto": efecto,
        "movida": propuesta.movida,
    }


@_vista_de_configuracion
def _vista_previa(solicitud: Request, campos: dict[str, list[str]], slug: str) -> Response:
    propuesta = _config(solicitud).proponer(
        slug, _numero(campos, "base"), campos, _ahora(solicitud)
    )
    hoja, barra = _lo_escrito(solicitud, propuesta)
    return _responder(
        solicitud,
        "_config_vista_previa.html",
        s=propuesta.seccion,
        controles=hoja.controles(),
        **barra,
    )


def _repintar(
    solicitud: Request, propuesta: Propuesta, estado: int, nota: str, generales: tuple[str, ...]
) -> Response:
    """La sección con lo escrito, para corregir o para revisar otra vez."""
    hoja, barra = _lo_escrito(solicitud, propuesta)
    barra["generales"] = (*barra["generales"], *generales)
    return _pintar(solicitud, propuesta.activa, hoja, estado, nota=nota, **barra)


@_vista_de_configuracion
def _guardar(solicitud: Request, campos: dict[str, list[str]], slug: str) -> Response:
    config, ahora = _config(solicitud), _ahora(solicitud)
    nota = " ".join((campos.get("nota") or [""])[-1].split())
    propuesta = config.proponer(slug, _numero(campos, "base"), campos, ahora)
    nueva = propuesta.edicion.configuracion
    if nueva is None:
        return _repintar(solicitud, propuesta, 422, nota, ())
    if len(nota) > MAX_NOTA:
        larga = f"La nota es muy larga: caben {MAX_NOTA} letras."
        return _repintar(solicitud, propuesta, 422, nota[:MAX_NOTA], (larga,))
    if not propuesta.cambios:
        return RedirectResponse(f"{_RUTA}/{slug}?sin_cambios=1", status_code=303)
    if propuesta.movida:
        return _repintar(solicitud, propuesta, 409, nota, ())
    autor = _usuario(solicitud)
    if autor is None:
        raise ErrorApi(403, _DE_LA_API)
    try:
        version = config.guardar(propuesta.activa, nueva, ahora, autor=autor, nota=nota or None)
    except BaseCambiada:
        # Otra pestaña guardó entre leer y guardar: se revisa contra la versión nueva.
        otra = config.proponer(slug, propuesta.activa.id, campos, ahora)
        return _repintar(solicitud, otra, 409, nota, ())
    except NoSePuedeGuardar:
        raise ErrorApi(403, "El tablero no tiene permiso de guardar la configuración.") from None
    return RedirectResponse(f"{_RUTA}/{slug}?guardado={version.id}", status_code=303)


@router.post(f"{_RUTA}/{{slug}}/vista-previa")
async def enviar_vista_previa(solicitud: Request, slug: str) -> Response:
    return await _con_formulario(solicitud, _vista_previa, slug)


@router.post(f"{_RUTA}/{{slug}}")
async def enviar_guardar(solicitud: Request, slug: str) -> Response:
    return await _con_formulario(solicitud, _guardar, slug)
