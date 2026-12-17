"""Adaptador de entrada (CLI) y raíz de composición: conecta puertos con adaptadores."""
from __future__ import annotations

import argparse
import csv
import logging
import sys
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from ...application.cargar_logistica import CargarLogistica
from ...config import Settings, cargar_settings
from ...domain.model import ModoCarga
from ..outbound.csv_gzip import CsvGzipSerializador
from ..outbound.local import ArchivoCheckpoints, RelojSistema
from ..outbound.s3 import S3AlmacenObjetos
from ..outbound.sql_server import SqlServerFuenteLogistica

log = logging.getLogger("logistica_uy")


def configurar_logs(directorio: Path) -> None:
    formato = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    raiz = logging.getLogger()
    raiz.setLevel(logging.INFO)
    consola = logging.StreamHandler(sys.stdout)
    consola.setFormatter(formato)
    raiz.addHandler(consola)
    directorio.mkdir(parents=True, exist_ok=True)
    # Un archivo por día, se conservan 60 días. El Programador de tareas no guarda la salida.
    archivo = TimedRotatingFileHandler(directorio / "logistica_uy.log", when="midnight",
                                       backupCount=60, encoding="utf-8")
    archivo.setFormatter(formato)
    raiz.addHandler(archivo)


def ejecutar_una_vez(settings: Settings, modo: ModoCarga, solo_probar: bool) -> None:
    almacen = S3AlmacenObjetos(settings.aws)  # valida identidad AWS antes de tocar SQL
    with SqlServerFuenteLogistica(settings.sql) as fuente:
        if solo_probar:
            log.info("Conexión SQL y AWS correctas")
            return
        caso = CargarLogistica(
            fuente=fuente,
            serializador=CsvGzipSerializador(),
            almacen=almacen,
            checkpoints=ArchivoCheckpoints(settings.directorio_checkpoints),
            reloj=RelojSistema(settings.zona_horaria),
            prefijo=settings.aws.prefijo,
        )
        caso.ejecutar(modo)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="logistica_uy", description="Carga raw de SIM Uruguay a S3")
    parser.add_argument("modo", choices=[m.value for m in ModoCarga])
    parser.add_argument("--probar-conexion", action="store_true",
                        help="Solo valida la conexión SQL y la identidad AWS; no extrae ni publica")
    args = parser.parse_args(argv)
    if not hasattr(csv, "QUOTE_NOTNULL"):
        parser.error("Se requiere Python 3.12 o posterior")

    settings = cargar_settings()
    configurar_logs(settings.directorio_logs)
    log.info("Inicio modo=%s. Config SQL: %r", args.modo, settings.sql)

    intentos = 1 if args.probar_conexion else settings.reintentos + 1
    for intento in range(1, intentos + 1):
        try:
            # Cada intento abre conexiones nuevas; los meses cerrados ya marcados se saltan.
            ejecutar_una_vez(settings, ModoCarga(args.modo), args.probar_conexion)
            log.info("Fin correcto")
            return 0
        except Exception:
            log.exception("Intento %d de %d falló", intento, intentos)
            if intento < intentos:
                log.info("Reintento en %s minutos", settings.espera_reintento_min)
                time.sleep(settings.espera_reintento_min * 60)
    log.error("Fin con error")
    return 1
