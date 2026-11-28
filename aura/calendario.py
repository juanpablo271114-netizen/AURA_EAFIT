"""Festivos nacionales de Colombia para las franjas de tráfico del ejercicio."""

from datetime import date, timedelta
from functools import lru_cache

from dateutil.easter import easter


def _lunes_siguiente(fecha):
    return fecha + timedelta(days=(-fecha.weekday()) % 7)


@lru_cache
def festivos_colombia(anio):
    """Aplica el calendario del art. 1 de la Ley 51 de 1983."""
    pascua = easter(anio)
    fijos = ((1, 1), (5, 1), (7, 20), (8, 7), (12, 8), (12, 25))
    trasladables = ((1, 6), (3, 19), (6, 29), (8, 15), (10, 12), (11, 1), (11, 11))
    return frozenset({
        *(date(anio, mes, dia) for mes, dia in fijos),
        *(_lunes_siguiente(date(anio, mes, dia)) for mes, dia in trasladables),
        pascua - timedelta(days=3), pascua - timedelta(days=2),
        *(_lunes_siguiente(pascua + timedelta(days=dias)) for dias in (39, 60, 68)),
    })
