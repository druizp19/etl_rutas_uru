"""Caso de uso: extraer los tres datasets por mes y publicarlos con su manifiesto."""
from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

from ..domain.model import ArchivoExtraido, Dataset, Manifiesto, ModoCarga, Periodo, periodos
from .ports import AlmacenObjetos, FuenteLogistica, RegistroCheckpoints, Reloj, SerializadorArchivo

log = logging.getLogger(__name__)


class CargarLogistica:
    def __init__(
        self,
        fuente: FuenteLogistica,
        serializador: SerializadorArchivo,
        almacen: AlmacenObjetos,
        checkpoints: RegistroCheckpoints,
        reloj: Reloj,
        prefijo: str,
    ) -> None:
        self._fuente = fuente
        self._serializador = serializador
        self._almacen = almacen
        self._checkpoints = checkpoints
        self._reloj = reloj
        self._prefijo = prefijo.strip("/")

    def ejecutar(self, modo: ModoCarga) -> list[Manifiesto]:
        publicados = []
        for periodo in periodos(modo, self._reloj.hoy_local()):
            if periodo.cerrado and self._checkpoints.existe(periodo):
                continue
            publicados.append(self.publicar_periodo(periodo))
            if periodo.cerrado:
                self._checkpoints.marcar(periodo)
        return publicados

    def publicar_periodo(self, periodo: Periodo) -> Manifiesto:
        # Primero se extraen los tres datasets a disco; recién después se sube.
        # Así un fallo de SQL no deja un mes a medio publicar.
        with tempfile.TemporaryDirectory(prefix="uy-logistica-") as tmp:
            locales: list[tuple[Path, ArchivoExtraido]] = []
            for dataset in Dataset:
                ruta = Path(tmp, dataset.nombre + self._serializador.extension)
                with self._fuente.consultar(dataset, periodo) as resultado:
                    filas, sha = self._serializador.escribir(resultado, ruta)
                clave = f"{self._prefijo}/{dataset.nombre}/{periodo.particion}/{ruta.name}"
                locales.append((ruta, ArchivoExtraido(dataset, filas, resultado.columnas, sha, clave)))

            for ruta, archivo in locales:
                self._almacen.subir_archivo(ruta, archivo.clave, archivo.sha256)

            manifiesto = Manifiesto(periodo, self._reloj.ahora_utc().isoformat(), [a for _, a in locales])
            self._almacen.subir_json(
                f"{self._prefijo}/_control/{periodo.particion}/manifest.json",
                json.dumps(manifiesto.to_dict(), ensure_ascii=False).encode("utf-8"),
            )
        log.info("%s filas %s", periodo.clave, [a.filas for a in manifiesto.archivos])
        return manifiesto
