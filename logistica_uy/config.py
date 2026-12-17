"""Configuración desde variables de entorno y, opcionalmente, un archivo .env.

Ninguna credencial vive en el código. Prioridad: variable de entorno real > .env > valor por defecto.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def cargar_env(ruta: Path) -> None:
    """Carga KEY=VALUE de un .env sin pisar variables ya definidas. Sin dependencias externas."""
    if not ruta.is_file():
        return
    for linea in ruta.read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        clave, valor = clave.strip(), valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        os.environ.setdefault(clave, valor)


def _bool(nombre: str, defecto: bool) -> bool:
    valor = os.environ.get(nombre)
    if valor is None or valor == "":
        return defecto
    return valor.strip().lower() in ("1", "true", "yes", "si", "sí", "y")


def _str(nombre: str, defecto: str | None = None) -> str | None:
    valor = os.environ.get(nombre)
    return valor if valor not in (None, "") else defecto


@dataclass(frozen=True)
class SqlConfig:
    servidor: str
    base_datos: str
    usuario: str | None
    password: str | None
    driver: str | None
    encrypt: bool
    trust_server_certificate: bool
    cadena_conexion: str | None
    timeout_login: int
    timeout_consulta: int

    def __repr__(self) -> str:  # nunca imprimir la contraseña
        return (f"SqlConfig(servidor={self.servidor!r}, base_datos={self.base_datos!r}, "
                f"auth={'sql:' + self.usuario if self.usuario else 'windows'}, driver={self.driver!r})")


@dataclass(frozen=True)
class AwsConfig:
    bucket: str
    prefijo: str
    cuenta: str
    region: str
    perfil: str | None
    usuario_esperado: str
    verificar_identidad: bool


@dataclass(frozen=True)
class Settings:
    sql: SqlConfig
    aws: AwsConfig
    directorio_checkpoints: Path
    zona_horaria: str
    directorio_logs: Path
    reintentos: int
    espera_reintento_min: float


def cargar_settings() -> Settings:
    env_file = _str("LOGISTICA_ENV_FILE")
    cargar_env(Path(env_file) if env_file else Path(__file__).resolve().parent.parent / ".env")

    sql = SqlConfig(
        servidor=_str("LOGISTICA_SQL_SERVER", "SRV01SQLBIPE"),
        base_datos=_str("LOGISTICA_SQL_DATABASE", "master"),
        usuario=_str("LOGISTICA_SQL_USER"),
        password=_str("LOGISTICA_SQL_PASSWORD"),
        driver=_str("LOGISTICA_SQL_DRIVER"),
        encrypt=_bool("LOGISTICA_SQL_ENCRYPT", True),
        trust_server_certificate=_bool("LOGISTICA_SQL_TRUST_SERVER_CERTIFICATE", False),
        cadena_conexion=_str("LOGISTICA_SQL_CONNECTION"),
        timeout_login=int(_str("LOGISTICA_SQL_LOGIN_TIMEOUT", "15")),
        timeout_consulta=int(_str("LOGISTICA_SQL_QUERY_TIMEOUT", "600")),
    )
    aws = AwsConfig(
        bucket=_str("LOGISTICA_S3_BUCKET", "datalake-humanova"),
        prefijo=_str("LOGISTICA_S3_PREFIX", "raw/country/uy/logistica"),
        cuenta=_str("LOGISTICA_AWS_ACCOUNT", "743179928697"),
        region=_str("LOGISTICA_AWS_REGION", "us-east-1"),
        perfil=_str("LOGISTICA_AWS_PROFILE"),
        usuario_esperado=_str("LOGISTICA_AWS_EXPECTED_USER", "s3-uploader"),
        verificar_identidad=_bool("LOGISTICA_AWS_VERIFY_IDENTITY", True),
    )
    base_estado = _str("LOGISTICA_STATE_DIR")
    checkpoints = (Path(base_estado) if base_estado
                   else Path(os.environ.get("LOCALAPPDATA") or Path.home(), "UY_Logistica_SIM_Raw_S3")) / "checkpoints"
    logs = _str("LOGISTICA_LOG_DIR")
    return Settings(
        sql, aws, checkpoints,
        zona_horaria=_str("LOGISTICA_TIMEZONE", "America/Montevideo"),
        directorio_logs=Path(logs) if logs else Path(__file__).resolve().parent.parent / "logs",
        reintentos=int(_str("LOGISTICA_REINTENTOS", "2")),
        espera_reintento_min=float(_str("LOGISTICA_ESPERA_REINTENTO_MIN", "10")),
    )
