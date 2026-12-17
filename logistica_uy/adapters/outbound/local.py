"""Adaptadores de salida locales: checkpoints en disco y reloj del sistema."""
from __future__ import annotations

import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from ...domain.model import Periodo


class ArchivoCheckpoints:
    """Una marca YYYY-MM.ok por mes cerrado y confirmado."""

    def __init__(self, directorio: Path) -> None:
        self._dir = directorio
        self._dir.mkdir(parents=True, exist_ok=True)

    def _ruta(self, periodo: Periodo) -> Path:
        return self._dir / f"{periodo.clave}.ok"

    def existe(self, periodo: Periodo) -> bool:
        return self._ruta(periodo).is_file()

    def marcar(self, periodo: Periodo) -> None:
        with tempfile.NamedTemporaryFile(dir=self._dir, delete=False) as f:
            temporal = Path(f.name)
            f.write(periodo.hasta.isoformat().encode())
        temporal.replace(self._ruta(periodo))


class RelojSistema:
    def __init__(self, zona: str = "America/Montevideo") -> None:
        self._zona = ZoneInfo(zona)

    def hoy_local(self) -> date:
        return datetime.now(self._zona).date()

    def ahora_utc(self) -> datetime:
        return datetime.now(timezone.utc)
