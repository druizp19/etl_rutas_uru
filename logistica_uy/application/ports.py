"""Puertos (interfaces) que la aplicación necesita del exterior."""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Protocol, Sequence

from ..domain.model import Dataset, Periodo


@dataclass
class ResultadoConsulta:
    columnas: list[str]
    lotes: Iterable[Sequence[Sequence]]  # lotes de filas


class FuenteLogistica(Protocol):
    """Origen de datos (SIM vía SQL Server)."""

    def consultar(self, dataset: Dataset, periodo: Periodo) -> AbstractContextManager[ResultadoConsulta]: ...


class SerializadorArchivo(Protocol):
    """Escribe un resultado a disco y devuelve (filas, sha256 del archivo)."""

    extension: str

    def escribir(self, resultado: ResultadoConsulta, destino: Path) -> tuple[int, str]: ...


class AlmacenObjetos(Protocol):
    """Destino de publicación (S3)."""

    def subir_archivo(self, origen: Path, clave: str, sha256: str) -> None: ...

    def subir_json(self, clave: str, contenido: bytes) -> None: ...


class RegistroCheckpoints(Protocol):
    def existe(self, periodo: Periodo) -> bool: ...

    def marcar(self, periodo: Periodo) -> None: ...


class Reloj(Protocol):
    def hoy_local(self) -> date: ...

    def ahora_utc(self) -> datetime: ...
