"""Adaptador de entrada (CLI) y raíz de composición: conecta puertos con adaptadores."""
from __future__ import annotations

import argparse
import csv
import logging
import sys

from ...application.cargar_logistica import CargarLogistica
from ...config import cargar_settings
from ...domain.model import ModoCarga
from ..outbound.csv_gzip import CsvGzipSerializador
from ..outbound.local import ArchivoCheckpoints, RelojSistema
from ..outbound.s3 import S3AlmacenObjetos
from ..outbound.sql_server import SqlServerFuenteLogistica


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="logistica_uy", description="Carga raw de SIM Uruguay a S3")
    parser.add_argument("modo", choices=[m.value for m in ModoCarga])
    parser.add_argument("--probar-conexion", action="store_true",
                        help="Solo valida la conexión SQL y la identidad AWS; no extrae ni publica")
    args = parser.parse_args(argv)
    if not hasattr(csv, "QUOTE_NOTNULL"):
        parser.error("Se requiere Python 3.12 o posterior")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    settings = cargar_settings()
    logging.info("Config SQL: %r", settings.sql)

    almacen = S3AlmacenObjetos(settings.aws)  # valida identidad AWS antes de tocar SQL
    with SqlServerFuenteLogistica(settings.sql) as fuente:
        if args.probar_conexion:
            logging.info("Conexión SQL y AWS correctas")
            return 0
        caso = CargarLogistica(
            fuente=fuente,
            serializador=CsvGzipSerializador(),
            almacen=almacen,
            checkpoints=ArchivoCheckpoints(settings.directorio_checkpoints),
            reloj=RelojSistema(settings.zona_horaria),
            prefijo=settings.aws.prefijo,
        )
        caso.ejecutar(ModoCarga(args.modo))
    return 0
