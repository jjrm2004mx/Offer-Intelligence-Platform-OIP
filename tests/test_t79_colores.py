"""T79: el contraste de los colores del tablero, calculado de sus tokens (DEC-360; guía §2 y §9).

Los pares son los que las pantallas usan de verdad. La letra pide 4.5 a 1 y lo que no es letra
(bordes de campos y líneas de la gráfica), 3 a 1 (WCAG 2.2 AA). ``--success-media`` y
``--warning-media`` quedan fuera: solo rellenan barras que llevan su cifra escrita al lado.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parent.parent / "src" / "oip" / "web" / "estaticos" / "oip.css"
_HSL = r"hsl\(([\d.]+) ([\d.]+)% ([\d.]+)%\)"
_TOKEN = re.compile(rf"--([\w-]+): light-dark\({_HSL}, {_HSL}\);")

LETRA = [
    ("foreground", "background surface surface-2 accent marca-suave marca-media"),
    ("text-secondary", "background surface surface-2 accent marca-suave"),
    ("text-tertiary", "background surface surface-2 accent"),
    ("primary", "background surface marca-suave"),
    ("primary-fuerte", "background surface marca-suave"),
    ("primary-foreground", "primary nivel-2"),
    ("encabezado-texto", "encabezado encabezado-activo"),
    ("encabezado-tenue", "encabezado encabezado-activo"),
    ("encabezado-acento", "encabezado"),
    ("success", "background surface success-soft"),
    ("warning", "background surface warning-soft"),
    ("danger", "background surface danger-soft"),
    ("info", "background surface info-soft"),
]
OTROS = [("border-fuerte", "surface"), *((f"serie-{n}", "surface") for n in range(1, 7))]


@pytest.fixture(scope="module")
def tokens() -> dict[str, tuple[float, float]]:
    """La luminancia de cada token: en claro y en oscuro."""
    raiz = CSS.read_text("utf-8").split(":root {", 1)[1].split("\n}", 1)[0]
    return {
        nombre: (_luminancia(*map(float, hsl[:3])), _luminancia(*map(float, hsl[3:])))
        for nombre, *hsl in _TOKEN.findall(raiz)
    }


def _luminancia(matiz: float, saturacion: float, luz: float) -> float:
    luz /= 100
    croma = saturacion / 100 * min(luz, 1 - luz)
    canales = []
    for n in (0, 8, 4):
        k = (n + matiz / 30) % 12
        canal = luz - croma * max(-1, min(k - 3, 9 - k, 1))
        canales.append(canal / 12.92 if canal <= 0.04045 else ((canal + 0.055) / 1.055) ** 2.4)
    return 0.2126 * canales[0] + 0.7152 * canales[1] + 0.0722 * canales[2]


def _contraste(tokens, uno: str, otro: str, tema: int) -> float:
    menor, mayor = sorted((tokens[uno][tema], tokens[otro][tema]))
    return (mayor + 0.05) / (menor + 0.05)


@pytest.mark.parametrize("tema", [0, 1], ids=["claro", "oscuro"])
@pytest.mark.parametrize(
    ("color", "fondo", "minimo"),
    [
        (color, fondo, minimo)
        for pares, minimo in ((LETRA, 4.5), (OTROS, 3))
        for color, fondos in pares
        for fondo in fondos.split()
    ],
)
def test_los_colores_se_distinguen_en_los_dos_temas(tokens, color, fondo, minimo, tema):
    contraste = _contraste(tokens, color, fondo, tema)
    assert contraste >= minimo, f"--{color} sobre --{fondo}: {contraste:.2f} a 1"


def test_el_calculo_da_los_valores_conocidos():
    blanco, negro = (
        {"blanco": (_luminancia(0, 0, 100),) * 2},
        {"negro": (_luminancia(0, 0, 0),) * 2},
    )
    assert _contraste({**blanco, **negro}, "blanco", "negro", 0) == pytest.approx(21)
    gris = {"gris": (_luminancia(0, 0, 46.27),) * 2}  # #767676, el gris mínimo sobre blanco
    assert _contraste({**blanco, **gris}, "blanco", "gris", 0) == pytest.approx(4.54, abs=0.01)
