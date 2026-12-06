"""Ajustes del servicio web (CMP-34; design.md CTR-13, RNF-8).

Se leen del entorno (las variables del Quadlet) y **no tienen valores por defecto en el
código**: si falta una o es inválida, ``AjustesWeb.desde_entorno`` levanta ``ErrorAjustes`` con
el **nombre** de la variable y nunca con su valor (puede ser una URL de la base). No lee
secretos: de eso se encarga el módulo de acceso (CMP-35).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

__all__ = ["AjustesWeb", "ErrorAjustes"]

# Campo del modelo -> variable de entorno (CTR-13).
_VARIABLES = {
    "host": "OIP_WEB_HOST",
    "puerto": "OIP_WEB_PUERTO",
    "url_lectura": "OIP_LECTURA_DATABASE_URL",
    "ruta_config": "OIP_CONFIG",
    "limite": "OIP_WEB_LIMITE",
    "limite_max": "OIP_WEB_LIMITE_MAX",
    "csv_max_filas": "OIP_WEB_CSV_MAX_FILAS",
    "sesion_horas": "OIP_WEB_SESION_HORAS",
    "intentos": "OIP_WEB_INTENTOS",
    "ventana_intentos_min": "OIP_WEB_VENTANA_INTENTOS_MIN",
    "aviso": "OIP_WEB_AVISO",
}
_ENTEROS = {
    "puerto",
    "limite",
    "limite_max",
    "csv_max_filas",
    "sesion_horas",
    "intentos",
    "ventana_intentos_min",
}


class ErrorAjustes(Exception):
    """Falta o es inválida alguna variable. ``variables`` son los nombres, sin valores."""

    def __init__(self, variables: list[str]) -> None:
        self.variables = tuple(variables)
        super().__init__("ajustes del servicio web inválidos o ausentes: " + ", ".join(variables))


class AjustesWeb(BaseModel):
    """Parámetros técnicos del servicio (CTR-13)."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    host: str = Field(min_length=1)
    puerto: int = Field(ge=1, le=65535)
    url_lectura: str = Field(min_length=1, repr=False)
    ruta_config: Path
    limite: int = Field(ge=1)
    limite_max: int = Field(ge=1)
    csv_max_filas: int = Field(ge=1)
    sesion_horas: int = Field(ge=1)
    intentos: int = Field(ge=1)
    ventana_intentos_min: int = Field(ge=1)
    aviso: Literal["ninguno", "muestra", "desarrollo"]

    @classmethod
    def desde_entorno(cls, entorno: Mapping[str, str]) -> AjustesWeb:
        """Lee las variables de CTR-13; sin valores por defecto."""
        valores: dict[str, object] = {}
        malas: list[str] = []
        for campo, variable in _VARIABLES.items():
            texto = entorno.get(variable)
            if texto is None or not texto.strip():
                malas.append(variable)
            elif campo in _ENTEROS:
                if texto.isascii() and texto.isdigit():
                    valores[campo] = int(texto)
                else:
                    malas.append(variable)
            elif campo == "ruta_config":
                valores[campo] = Path(texto)
            else:
                valores[campo] = texto
        if not malas:
            try:
                ajustes = cls(**valores)  # type: ignore[arg-type]
            except ValidationError as error:
                # Solo los nombres de los campos: el valor no sale en el mensaje.
                malas = [_VARIABLES[str(e["loc"][0])] for e in error.errors() if e["loc"]]
            else:
                if ajustes.limite > ajustes.limite_max:
                    malas = [_VARIABLES["limite"], _VARIABLES["limite_max"]]
                else:
                    return ajustes
        raise ErrorAjustes(sorted(set(malas), key=list(_VARIABLES.values()).index))
