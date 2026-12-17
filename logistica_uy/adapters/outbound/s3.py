"""Adaptador de salida: publicación en S3 con boto3."""
from __future__ import annotations

from pathlib import Path

from ...config import AwsConfig


class S3AlmacenObjetos:
    def __init__(self, cfg: AwsConfig, cliente=None) -> None:
        self._cfg = cfg
        self._s3 = cliente or self._crear_cliente(cfg)

    @staticmethod
    def _crear_cliente(cfg: AwsConfig):
        import boto3

        perfil = cfg.perfil
        if not perfil and cfg.usuario_esperado in boto3.Session().available_profiles:
            perfil = cfg.usuario_esperado
        sesion = boto3.Session(profile_name=perfil, region_name=cfg.region)
        if cfg.verificar_identidad:
            arn = sesion.client("sts").get_caller_identity()["Arn"]
            ok = arn.startswith(f"arn:aws:iam::{cfg.cuenta}:user/") and arn.rsplit("/", 1)[-1] == cfg.usuario_esperado
            if not ok:
                raise RuntimeError(
                    f"Identidad AWS {arn} distinta del usuario {cfg.usuario_esperado} en {cfg.cuenta}. "
                    "Revisar el perfil del servicio."
                )
        return sesion.client("s3")

    def subir_archivo(self, origen: Path, clave: str, sha256: str) -> None:
        self._s3.upload_file(
            str(origen), self._cfg.bucket, clave,
            ExtraArgs={"ExpectedBucketOwner": self._cfg.cuenta, "Metadata": {"sha256": sha256}},
        )

    def subir_json(self, clave: str, contenido: bytes) -> None:
        self._s3.put_object(
            Bucket=self._cfg.bucket, Key=clave, Body=contenido,
            ContentType="application/json", ExpectedBucketOwner=self._cfg.cuenta,
        )
