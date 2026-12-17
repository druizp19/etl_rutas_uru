"""Entidades y reglas puras del dominio. Sin dependencias de infraestructura."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Iterator


class Dataset(Enum):
    """Los tres modos de BI.usp_seguimiento_transporte. El valor es el modo del procedimiento."""

    RUTAS = 1
    ENTREGAS = 2
    DOCUMENTOS = 3

    @property
    def nombre(self) -> str:
        return self.name.lower()


class ModoCarga(Enum):
    HISTORICO = "historico"
    INCREMENTAL = "incremental"


HISTORICO_DESDE = date(2021, 1, 1)
HISTORICO_HASTA = date(2026, 11, 1)  # primer día del último mes histórico (inclusive)
INCREMENTAL_DESDE = date(2026, 12, 1)
DIAS_RELECTURA = 7


def siguiente_mes(dia: date) -> date:
    return (dia.replace(day=28) + timedelta(days=4)).replace(day=1)


@dataclass(frozen=True)
class Periodo:
    """Intervalo mensual consultado al procedimiento."""

    desde: date
    hasta: date
    cerrado: bool

    @property
    def clave(self) -> str:
        return f"{self.desde:%Y-%m}"

    @property
    def particion(self) -> str:
        return f"year={self.desde:%Y}/month={self.desde:%m}"


def periodos(modo: ModoCarga, hoy: date) -> Iterator[Periodo]:
    """Ventanas mensuales a procesar.

    - Histórico: enero 2021 a noviembre 2026, todos cerrados.
    - Incremental: desde diciembre 2026 hasta el mes de `hoy`. Un mes se considera
      cerrado (lectura final + checkpoint) a partir del día DIAS_RELECTURA + 1 del mes siguiente.
    """
    if modo is ModoCarga.HISTORICO:
        primero, ultimo = HISTORICO_DESDE, HISTORICO_HASTA
    else:
        primero, ultimo = INCREMENTAL_DESDE, hoy.replace(day=1)
    mes = primero
    while mes <= ultimo:
        siguiente = siguiente_mes(mes)
        cerrado = modo is ModoCarga.HISTORICO or hoy >= siguiente + timedelta(days=DIAS_RELECTURA)
        yield Periodo(mes, min(hoy, siguiente - timedelta(days=1)), cerrado)
        mes = siguiente


@dataclass(frozen=True)
class ArchivoExtraido:
    dataset: Dataset
    filas: int
    columnas: list[str]
    sha256: str
    clave: str = ""


@dataclass
class Manifiesto:
    periodo: Periodo
    publicado_utc: str
    archivos: list[ArchivoExtraido] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "desde": self.periodo.desde.isoformat(),
            "hasta": self.periodo.hasta.isoformat(),
            "publicado_utc": self.publicado_utc,
            "archivos": [
                {"filas": a.filas, "columnas": a.columnas, "sha256": a.sha256, "key": a.clave}
                for a in self.archivos
            ],
        }
