"""Adaptador de salida: SIM vía SQL Server (MET) con pyodbc."""
from __future__ import annotations

from contextlib import closing, contextmanager
from typing import Iterator

from ...application.ports import ResultadoConsulta
from ...config import SqlConfig
from ...domain.model import Dataset, Periodo

QUERY = "EXEC [10.101.3.180].[sim].[BI].[usp_seguimiento_transporte] ?, '1', '', ?, ?"
DRIVERS_SOPORTADOS = ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server")


def construir_cadena_conexion(cfg: SqlConfig, drivers_disponibles: list[str]) -> str:
    if cfg.cadena_conexion:
        return cfg.cadena_conexion
    driver = cfg.driver or next((d for d in DRIVERS_SOPORTADOS if d in drivers_disponibles), None)
    if driver is None:
        raise RuntimeError("Se requiere Microsoft ODBC Driver 17 o 18 para SQL Server")
    partes = [f"DRIVER={{{driver}}}", f"SERVER={cfg.servidor}", f"DATABASE={cfg.base_datos}"]
    if cfg.usuario:
        if not cfg.password:
            raise RuntimeError("LOGISTICA_SQL_USER está definido pero falta LOGISTICA_SQL_PASSWORD")
        partes += [f"UID={cfg.usuario}", "PWD={" + cfg.password.replace("}", "}}") + "}"]
    else:
        partes.append("Trusted_Connection=yes")
    partes.append(f"Encrypt={'yes' if cfg.encrypt else 'no'}")
    partes.append(f"TrustServerCertificate={'yes' if cfg.trust_server_certificate else 'no'}")
    return ";".join(partes) + ";"


class SqlServerFuenteLogistica:
    def __init__(self, cfg: SqlConfig, tamano_lote: int = 1000) -> None:
        self._cfg = cfg
        self._tamano_lote = tamano_lote
        self._conexion = None

    def abrir(self) -> "SqlServerFuenteLogistica":
        import pyodbc

        cadena = construir_cadena_conexion(self._cfg, pyodbc.drivers())
        self._conexion = pyodbc.connect(cadena, timeout=self._cfg.timeout_login, autocommit=True)
        self._conexion.timeout = self._cfg.timeout_consulta
        return self

    def cerrar(self) -> None:
        if self._conexion is not None:
            self._conexion.close()
            self._conexion = None

    def __enter__(self) -> "SqlServerFuenteLogistica":
        return self.abrir()

    def __exit__(self, *exc) -> None:
        self.cerrar()

    @contextmanager
    def consultar(self, dataset: Dataset, periodo: Periodo) -> Iterator[ResultadoConsulta]:
        if self._conexion is None:
            raise RuntimeError("La conexión SQL no está abierta")
        with closing(self._conexion.cursor()) as cursor:
            cursor.execute(QUERY, dataset.value, periodo.desde.strftime("%d-%m-%Y"), periodo.hasta.strftime("%d-%m-%Y"))
            while cursor.description is None:
                if not cursor.nextset():
                    raise ValueError("El procedimiento no devolvió columnas")
            columnas = [c[0] for c in cursor.description]
            yield ResultadoConsulta(columnas, iter(lambda: cursor.fetchmany(self._tamano_lote), []))
            while cursor.nextset():
                if cursor.description:
                    raise ValueError("El procedimiento devolvió otro conjunto de filas")
