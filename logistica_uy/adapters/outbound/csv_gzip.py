"""Adaptador de salida: serializa a CSV UTF-8 comprimido con gzip (determinista)."""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
from pathlib import Path

from ...application.ports import ResultadoConsulta


class CsvGzipSerializador:
    extension = ".csv.gz"

    def escribir(self, resultado: ResultadoConsulta, destino: Path) -> tuple[int, str]:
        filas = 0
        with destino.open("wb") as out, gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as gz:
            with io.TextIOWrapper(gz, encoding="utf-8", newline="") as stream:
                # QUOTE_NOTNULL: NULL -> campo vacío sin comillas; '' -> "" (Python 3.12+)
                writer = csv.writer(stream, quoting=csv.QUOTE_NOTNULL, lineterminator="\r\n")
                writer.writerow(resultado.columnas)
                for lote in resultado.lotes:
                    writer.writerows(lote)
                    filas += len(lote)
        with destino.open("rb") as src:
            sha = hashlib.file_digest(src, "sha256").hexdigest()
        return filas, sha
