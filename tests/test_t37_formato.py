"""T37: envoltorios de presentación (CMP-30; CTR-08)."""

import ast
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from oip.catalogos import Nivel
from oip.lectura import formato
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje

TIJUANA = "America/Tijuana"


def _utc(texto: str) -> datetime:
    return datetime.fromisoformat(texto).replace(tzinfo=UTC)


def test_monto_conserva_el_valor_y_da_el_texto():
    monto = Monto.de(Decimal("119.1250"))
    assert monto.valor == Decimal("119.1250")
    assert monto.texto == "$119.13"
    assert Monto.de(Decimal("-9.21")).texto == "\u2212$9.21"


def test_monto_rechaza_float():
    with pytest.raises(TypeError):
        Monto.de(9.21)


def test_porcentaje_conserva_el_valor_sin_redondear():
    pct = Porcentaje.de(Decimal("24.96"))
    assert pct.valor == Decimal("24.96")
    assert pct.texto == "25.0 %"
    assert pct.valor < Decimal("25")


def test_codigo_y_comercio():
    assert Codigo.de(Nivel.COMPRAR_YA) == Codigo("COMPRAR_YA", "Comprar ya")
    assert Codigo.de("MUY_RECOMENDABLE").texto == "Muy recomendable"
    assert Codigo.de_comercio("homedepot") == Codigo("homedepot", "Home Depot")
    assert Codigo.de("DESCONOCIDO") == Codigo("DESCONOCIDO", "DESCONOCIDO")


def test_momento_texto_en_la_zona_con_meses_en_espanol():
    al = _utc("2026-11-30T17:00:00")
    momento = Momento.desde(al, TIJUANA, al)
    assert momento.texto == "30 nov 2026, 09:00"
    assert momento.utc == al
    assert momento.relativo == "hace un momento"


@pytest.mark.parametrize(
    ("mes", "abreviado"),
    list(
        enumerate(
            ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"],
            start=1,
        )
    ),
)
def test_momento_todos_los_meses(mes, abreviado):
    instante = datetime(2026, mes, 15, 20, 0, tzinfo=UTC)
    assert Momento.desde(instante, TIJUANA, instante).texto.split()[1] == abreviado


def test_momento_con_el_cambio_de_horario_del_1_de_noviembre_de_2026():
    al = _utc("2026-11-02T00:00:00")
    # 08:30 UTC es 01:30 PDT (-7); 09:30 UTC es 01:30 PST (-8): el mismo reloj, dos instantes.
    antes = Momento.desde(_utc("2026-11-01T08:30:00"), TIJUANA, al)
    despues = Momento.desde(_utc("2026-11-01T09:30:00"), TIJUANA, al)
    assert antes.texto == despues.texto == "1 nov 2026, 01:30"
    assert antes.utc != despues.utc
    # Un día antes todavía rige el horario de verano.
    assert Momento.desde(_utc("2026-10-31T16:00:00"), TIJUANA, al).texto == "31 oct 2026, 09:00"
    assert Momento.desde(_utc("2026-11-01T10:30:00"), TIJUANA, al).texto == "1 nov 2026, 02:30"


@pytest.mark.parametrize(
    ("atras", "esperado"),
    [
        (timedelta(seconds=59), "hace un momento"),
        (timedelta(seconds=60), "hace 1 min"),
        (timedelta(minutes=5), "hace 5 min"),
        (timedelta(minutes=59, seconds=59), "hace 59 min"),
        (timedelta(minutes=60), "hace 1 h"),
        (timedelta(hours=2), "hace 2 h"),
        (timedelta(hours=23, minutes=59), "hace 23 h"),
        (timedelta(hours=24), "hace 1 día"),
        (timedelta(days=2), "hace 2 días"),
        (timedelta(days=3, hours=5), "hace 3 días"),
        (timedelta(seconds=-30), "hace un momento"),
    ],
)
def test_momento_relativo_en_sus_limites(atras, esperado):
    al = _utc("2026-11-18T17:00:00")
    assert Momento.desde(al - atras, TIJUANA, al).relativo == esperado


def test_momento_sin_zona_levanta_value_error():
    con_zona = _utc("2026-11-18T17:00:00")
    sin_zona = datetime(2026, 11, 18, 17, 0, tzinfo=None)  # noqa: DTZ001
    with pytest.raises(ValueError):
        Momento.desde(sin_zona, TIJUANA, con_zona)
    with pytest.raises(ValueError):
        Momento.desde(con_zona, TIJUANA, sin_zona)


def test_formato_no_importa_la_web_ni_la_base():
    arbol = ast.parse(Path(formato.__file__).read_text(encoding="utf-8"))
    importados = {
        (n.module if isinstance(n, ast.ImportFrom) else a.name).split(".")[0]
        for n in ast.walk(arbol)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (n.names if isinstance(n, ast.Import) else [n])
    }
    assert not importados & {"fastapi", "jinja2", "sqlalchemy"}
