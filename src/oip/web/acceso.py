"""Acceso del servicio web (CMP-35; design.md CTR-12, RNF-1, RNF-3, RNF-4).

Usuarios con contraseña en ``scrypt`` y tokens de la API en SHA-256, leídos de archivos de
``podman secret``; sesión en memoria con cookie ``oip_sesion``; límite de intentos por
dirección; registro de los accesos negados en el logger ``oip.acceso``. Solo biblioteca
estándar para la criptografía y el formulario.

Garantías que revisa la prueba de seguridad:

- Toda comparación de secretos usa ``hmac.compare_digest``.
- Un usuario inexistente se verifica contra un hash ficticio con los mismos parámetros, y la
  respuesta es idéntica a la de una contraseña incorrecta.
- El registro lleva ``evento``, ``instante``, ``ruta`` (sin query), ``metodo``, ``causa`` y
  ``origen``; nunca el token, la contraseña, el usuario intentado ni la query. Los mensajes de
  error de los archivos de secretos nunca llevan su contenido.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as ErrorHttp

from oip.web.ajustes import AjustesWeb
from oip.web.hoja_de_estilos import HOJA_DE_ESTILOS
from oip.web.navegador import campos_de, quiere_html, tema_de

__all__ = [
    "Acceso",
    "ErrorAcceso",
    "ProtocoloAcceso",
    "exigir_acceso",
    "generar_token",
    "linea_usuario",
    "montar_rutas_de_acceso",
]

DIRECTORIO_SECRETOS = Path("/run/secrets")
SECRETO_USUARIOS = "oip_web_usuarios"
SECRETO_TOKENS = "oip_api_tokens"
COOKIE = "oip_sesion"
MENSAJE_INVALIDO = "Usuario o contraseña incorrectos"
MENSAJE_BLOQUEADO = "Demasiados intentos. Espera unos minutos y vuelve a probar."

_LOG = logging.getLogger("oip.acceso")
_N, _R, _P = 2**15, 8, 1
_MAXMEM = 2**27
_LARGO_HASH, _LARGO_SAL = 32, 16
_NOMBRE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_HEX_SHA256 = re.compile(r"[0-9a-f]{64}")
_RUTA_ENTRAR = "/entrar"
_PREFIJO_API = "/api/"
_PLANTILLAS = Path(__file__).parent / "plantillas"


class ErrorAcceso(Exception):
    """Archivo de secretos o dato inválido. El mensaje nunca lleva contenido de secretos."""


class ProtocoloAcceso(Protocol):
    """Lo que ``crear_app`` y las rutas esperan del acceso (T40 inyecta un doble)."""

    def permite(self, solicitud: Request) -> bool: ...


# --- Hashes y líneas de los secretos ------------------------------------------------------


def _scrypt(contrasena: str, sal: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        contrasena.encode("utf-8"), salt=sal, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=_LARGO_HASH
    )


def _b64(datos: bytes) -> str:
    return base64.b64encode(datos).decode("ascii")


def _validar_nombre(nombre: str) -> None:
    if not _NOMBRE.fullmatch(nombre):
        raise ErrorAcceso(
            "el nombre solo admite letras, dígitos, punto, guion y guion bajo (1 a 64)"
        )


def linea_usuario(usuario: str, contrasena: str) -> str:
    """La línea ``usuario:scrypt$n$r$p$sal$hash`` del secreto de usuarios (CTR-12)."""
    _validar_nombre(usuario)
    if not contrasena:
        raise ErrorAcceso("la contraseña no puede estar vacía")
    sal = secrets.token_bytes(_LARGO_SAL)
    hash_ = _scrypt(contrasena, sal, _N, _R, _P)
    return f"{usuario}:scrypt${_N}${_R}${_P}${_b64(sal)}${_b64(hash_)}"


def _hash_de_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generar_token(nombre: str) -> tuple[str, str]:
    """Un token nuevo y la línea ``nombre:sha256$hex`` del secreto de tokens (CTR-12)."""
    _validar_nombre(nombre)
    token = secrets.token_urlsafe(32)
    return token, f"{nombre}:sha256${_hash_de_token(token)}"


@dataclass(frozen=True)
class _HashUsuario:
    n: int
    r: int
    p: int
    sal: bytes
    hash: bytes


def _leer_lineas(ruta: Path) -> list[tuple[int, str]]:
    try:
        texto = ruta.read_text(encoding="utf-8")
    except OSError:
        raise ErrorAcceso(f"no se pudo leer el secreto {ruta.name}") from None
    except UnicodeDecodeError:
        raise ErrorAcceso(f"el secreto {ruta.name} no es texto UTF-8") from None
    lineas = [(i, linea.strip()) for i, linea in enumerate(texto.splitlines(), 1)]
    lineas = [(i, linea) for i, linea in lineas if linea]
    if not lineas:
        raise ErrorAcceso(f"el secreto {ruta.name} está vacío")
    return lineas


def _mal(ruta: Path, numero: int) -> ErrorAcceso:
    return ErrorAcceso(f"el secreto {ruta.name} tiene la línea {numero} mal formada")


def _decodificar(texto: str) -> bytes:
    try:
        return base64.b64decode(texto, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError from None


def _leer_usuarios(ruta: Path) -> dict[str, _HashUsuario]:
    usuarios: dict[str, _HashUsuario] = {}
    for numero, linea in _leer_lineas(ruta):
        nombre, separador, resto = linea.partition(":")
        partes = resto.split("$")
        try:
            if not separador or not _NOMBRE.fullmatch(nombre) or len(partes) != 6:
                raise ValueError
            esquema, n, r, p, sal, hash_ = partes
            if esquema != "scrypt" or not all(x.isascii() and x.isdigit() for x in (n, r, p)):
                raise ValueError
            valor = _HashUsuario(int(n), int(r), int(p), _decodificar(sal), _decodificar(hash_))
            potencia = valor.n & (valor.n - 1) == 0
            if not (potencia and 2**14 <= valor.n <= 2**16 and 1 <= valor.r <= 8):
                raise ValueError
            if not (1 <= valor.p <= 4 and len(valor.sal) >= _LARGO_SAL):
                raise ValueError
            if len(valor.hash) != _LARGO_HASH or nombre in usuarios:
                raise ValueError
        except ValueError:
            raise _mal(ruta, numero) from None
        usuarios[nombre] = valor
    return usuarios


def _leer_tokens(ruta: Path) -> dict[str, str]:
    tokens: dict[str, str] = {}
    for numero, linea in _leer_lineas(ruta):
        nombre, separador, resto = linea.partition(":")
        esquema, signo, hex_ = resto.partition("$")
        if (
            not separador
            or not _NOMBRE.fullmatch(nombre)
            or esquema != "sha256"
            or not signo
            or not _HEX_SHA256.fullmatch(hex_)
            or nombre in tokens
        ):
            raise _mal(ruta, numero)
        tokens[nombre] = hex_
    return tokens


# --- Acceso -------------------------------------------------------------------------------


@dataclass
class _Sesion:
    usuario: str
    vence: datetime


class Acceso:
    """Usuarios, tokens, sesiones en memoria, límite de intentos y registro de negados."""

    def __init__(
        self,
        usuarios: dict[str, _HashUsuario],
        tokens: dict[str, str],
        ajustes: AjustesWeb,
        reloj: Callable[[], datetime],
    ) -> None:
        self._usuarios = usuarios
        self._tokens = tokens
        self._ajustes = ajustes
        self._reloj = reloj
        self._sesiones: dict[str, _Sesion] = {}
        self._fallos: dict[str, list[datetime]] = {}
        self._en_curso: dict[str, int] = {}
        # Hash ficticio con los parámetros de CTR-12: un usuario inexistente cuesta lo mismo.
        sal = secrets.token_bytes(_LARGO_SAL)
        self._ficticio = _HashUsuario(
            _N, _R, _P, sal, _scrypt(secrets.token_urlsafe(16), sal, _N, _R, _P)
        )

    @classmethod
    def desde_archivos(
        cls,
        directorio: Path,
        ajustes: AjustesWeb,
        reloj: Callable[[], datetime],
    ) -> Acceso:
        """Lee los dos secretos; ``ErrorAcceso`` (sin contenido) si alguno no sirve."""
        usuarios = _leer_usuarios(directorio / SECRETO_USUARIOS)
        tokens = _leer_tokens(directorio / SECRETO_TOKENS)
        return cls(usuarios, tokens, ajustes, reloj)

    # Registro -----------------------------------------------------------------------------

    def _registrar(
        self, evento: str, solicitud: Request, causa: str | None = None, usuario: str | None = None
    ) -> None:
        linea: dict[str, str] = {
            "evento": evento,
            "instante": self._reloj().astimezone(UTC).isoformat(),
            "ruta": solicitud.url.path,
            "metodo": solicitud.method,
        }
        if causa is not None:
            linea["causa"] = causa
        if usuario is not None:
            linea["usuario"] = usuario  # solo de un acceso concedido o una salida
        linea["origen"] = origen_de(solicitud)
        mensaje = json.dumps(linea, ensure_ascii=False)
        if evento == "acceso_negado":
            _LOG.warning(mensaje)
        else:
            _LOG.info(mensaje)

    def negar(self, solicitud: Request, causa: str) -> None:
        self._registrar("acceso_negado", solicitud, causa)

    # Credenciales -------------------------------------------------------------------------

    def _token_valido(self, token: str) -> bool:
        huella = _hash_de_token(token)
        valido = False
        for guardado in self._tokens.values():  # sin salida anticipada
            valido |= hmac.compare_digest(huella, guardado)
        return valido

    def _sesion_de(self, solicitud: Request) -> _Sesion | None:
        ident = solicitud.cookies.get(COOKIE)
        sesion = self._sesiones.get(ident) if ident else None
        if ident and sesion is not None and sesion.vence <= self._reloj():
            del self._sesiones[ident]
            return None
        return sesion

    def usuario_de(self, solicitud: Request) -> str | None:
        """El usuario de la sesión vigente; ``None`` sin sesión, también con un token ``Bearer``:
        un token lee, no cambia la configuración (DEC-361). No registra nada."""
        sesion = self._sesion_de(solicitud)
        return None if sesion is None else sesion.usuario

    def permite(self, solicitud: Request) -> bool:
        """``True`` con un token ``Bearer`` o una sesión válidos; si no, registra y da ``False``."""
        autorizacion = solicitud.headers.get("authorization")
        if autorizacion is not None:
            esquema, _, token = autorizacion.partition(" ")
            if esquema.lower() == "bearer" and token and self._token_valido(token.strip()):
                return True
        if self._sesion_de(solicitud) is not None:
            return True
        if autorizacion is not None:
            causa = "credencial_invalida"
        elif solicitud.cookies.get(COOKIE):
            causa = "sesion_vencida"
        else:
            causa = "sin_credencial"
        self.negar(solicitud, causa)
        return False

    # Entrar y salir -----------------------------------------------------------------------

    def origen_permitido(self, solicitud: Request) -> bool:
        """Sin ``Origin`` pasa; con ``Origin`` debe ser el del propio servicio."""
        origen = solicitud.headers.get("origin")
        if origen is None:
            return True
        host = solicitud.headers.get("host", "")
        return bool(host) and urlsplit(origen).netloc == host

    def _podar(self, origen: str) -> list[datetime]:
        limite = self._reloj() - timedelta(minutes=self._ajustes.ventana_intentos_min)
        vigentes = [t for t in self._fallos.get(origen, []) if t > limite]
        if vigentes:
            self._fallos[origen] = vigentes
        else:
            self._fallos.pop(origen, None)
        return vigentes

    def apartar_intento(self, origen: str) -> bool:
        """Revisa el límite y aparta un intento en curso, sin ``await`` entre los dos pasos.

        Cuenta los fallos de la ventana más los intentos en curso de esa IP; si ya llegan a
        ``OIP_WEB_INTENTOS`` da ``False`` y no aparta nada. Quien reciba ``True`` debe llamar a
        ``soltar_intento`` (``try/finally``).
        """
        if len(self._podar(origen)) + self._en_curso.get(origen, 0) >= self._ajustes.intentos:
            return False
        self._en_curso[origen] = self._en_curso.get(origen, 0) + 1
        return True

    def soltar_intento(self, origen: str) -> None:
        """Quita el intento en curso; ``entrar`` ya anotó el fallo si lo hubo."""
        restantes = self._en_curso.get(origen, 0) - 1
        if restantes > 0:
            self._en_curso[origen] = restantes
        else:
            self._en_curso.pop(origen, None)

    def _verificar(self, usuario: str, contrasena: str) -> bool:
        guardado = self._usuarios.get(usuario)
        referencia = guardado or self._ficticio
        calculado = _scrypt(contrasena, referencia.sal, referencia.n, referencia.r, referencia.p)
        coincide = hmac.compare_digest(calculado, referencia.hash)
        return coincide and guardado is not None

    async def entrar(self, solicitud: Request, usuario: str, contrasena: str) -> str | None:
        """Id de la sesión nueva, o ``None`` si las credenciales no son válidas."""
        origen = origen_de(solicitud)
        if await run_in_threadpool(self._verificar, usuario, contrasena):
            ahora = self._reloj()
            self._sesiones = {k: s for k, s in self._sesiones.items() if s.vence > ahora}
            ident = secrets.token_urlsafe(32)
            vence = ahora + timedelta(hours=self._ajustes.sesion_horas)
            self._sesiones[ident] = _Sesion(usuario, vence)
            self._registrar("acceso_concedido", solicitud, usuario=usuario)
            return ident
        self._fallos.setdefault(origen, []).append(self._reloj())
        self.negar(solicitud, "credencial_invalida")
        return None

    def salir(self, solicitud: Request) -> None:
        ident = solicitud.cookies.get(COOKIE)
        sesion = self._sesiones.pop(ident, None) if ident else None
        self._registrar("salida", solicitud, usuario=sesion.usuario if sesion else None)

    @property
    def horas_de_sesion(self) -> int:
        return self._ajustes.sesion_horas


def origen_de(solicitud: Request) -> str:
    """IP del cliente que da Uvicorn (sin proxy, ``proxy_headers=False``)."""
    return solicitud.client.host if solicitud.client else "desconocido"


# --- Dependencia y rutas ------------------------------------------------------------------


async def exigir_acceso(solicitud: Request) -> None:
    """Dependencia global: sesión o token en toda ruta salvo ``/entrar``."""
    if solicitud.url.path == _RUTA_ENTRAR:
        return
    if solicitud.app.state.acceso.permite(solicitud):
        return
    if solicitud.url.path.startswith(_PREFIJO_API):
        raise ErrorHttp(401, headers={"WWW-Authenticate": "Bearer"})
    if solicitud.headers.get("hx-request") == "true":
        # Con un 303, HTMX metería la pantalla de entrar dentro de la lista que pidió.
        raise ErrorHttp(401, headers={"HX-Redirect": _RUTA_ENTRAR})
    raise ErrorHttp(303, headers={"Location": _RUTA_ENTRAR})


_ENTORNO = Environment(
    loader=FileSystemLoader(_PLANTILLAS), autoescape=select_autoescape(["html"]), auto_reload=False
)
_ENTORNO.globals["hoja_de_estilos"] = HOJA_DE_ESTILOS


def _formulario(solicitud: Request, mensaje: str | None, estado: int = 200) -> HTMLResponse:
    html = _ENTORNO.get_template("entrar.html").render(mensaje=mensaje, tema=tema_de(solicitud))
    return HTMLResponse(html, status_code=estado)


def montar_rutas_de_acceso(app: FastAPI) -> None:

    @app.get(_RUTA_ENTRAR, include_in_schema=False)
    async def ver_entrar(solicitud: Request) -> Response:
        return _formulario(solicitud, None)

    @app.post(_RUTA_ENTRAR, include_in_schema=False)
    async def enviar_entrar(solicitud: Request) -> Response:
        acceso: Acceso = solicitud.app.state.acceso
        if not acceso.origen_permitido(solicitud):
            acceso.negar(solicitud, "origen_invalido")
            raise ErrorHttp(403)
        origen = origen_de(solicitud)
        if not acceso.apartar_intento(origen):
            acceso.negar(solicitud, "demasiados_intentos")
            if quiere_html(solicitud):
                return _formulario(solicitud, MENSAJE_BLOQUEADO, 429)
            raise ErrorHttp(429)
        try:
            campos = await campos_de(solicitud)
            usuario = campos.get("usuario", [""])[0]
            contrasena = campos.get("contrasena", [""])[0]
            ident = await acceso.entrar(solicitud, usuario, contrasena)
        finally:
            acceso.soltar_intento(origen)
        if ident is None:
            return _formulario(solicitud, MENSAJE_INVALIDO, 401)
        respuesta = RedirectResponse("/", status_code=303)
        respuesta.set_cookie(
            COOKIE,
            ident,
            max_age=acceso.horas_de_sesion * 3600,
            path="/",
            httponly=True,
            samesite="strict",
            secure=False,  # HTTP dentro de la VPN (DEC-339)
        )
        return respuesta

    @app.post("/salir", include_in_schema=False)
    async def salir(solicitud: Request) -> Response:
        acceso: Acceso = solicitud.app.state.acceso
        if not acceso.origen_permitido(solicitud):
            acceso.negar(solicitud, "origen_invalido")
            raise ErrorHttp(403)
        acceso.salir(solicitud)
        respuesta = RedirectResponse(_RUTA_ENTRAR, status_code=303)
        respuesta.delete_cookie(COOKIE, path="/")
        return respuesta
