"""Carga raw de SIM Uruguay. Ejecutar en el servidor que llega a MET y a S3."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import tempfile
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BUCKET = "datalake-humanova"
PREFIX = "raw/country/uy/logistica"
ACCOUNT = "743179928697"
TABLES = ("rutas", "entregas", "documentos")
QUERY = "EXEC [10.101.3.180].[sim].[BI].[usp_seguimiento_transporte] ?, '1', '', ?, ?"
BASELINE = date(2026, 12, 1)


def next_month(day):
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


def windows(mode, today):
    first, last = (date(2021, 1, 1), date(2026, 11, 1)) if mode == "historico" else (BASELINE, today.replace(day=1))
    month = first
    while month <= last:
        following = next_month(month)
        yield month, min(today, following - timedelta(days=1)), mode == "historico" or today >= following + timedelta(days=7)
        month = following


def export_month(connection, mode, first, last, path):
    with closing(connection.cursor()) as cursor:
        cursor.execute(QUERY, mode, first.strftime("%d-%m-%Y"), last.strftime("%d-%m-%Y"))
        while cursor.description is None:
            if not cursor.nextset():
                raise ValueError("El procedimiento no devolvió columnas")
        columns = [column[0] for column in cursor.description]
        count = 0
        with path.open("wb") as out, gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as gz:
            with io.TextIOWrapper(gz, encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream, quoting=csv.QUOTE_NOTNULL, lineterminator="\r\n")
                writer.writerow(columns)
                while rows := cursor.fetchmany(1000):
                    writer.writerows(rows)
                    count += len(rows)
        while cursor.nextset():
            if cursor.description:
                raise ValueError("El procedimiento devolvió otro conjunto de filas")
    with path.open("rb") as src:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
    return {"filas": count, "columnas": columns, "sha256": digest}


def uploader():
    import boto3
    profile = os.environ.get("LOGISTICA_AWS_PROFILE")
    if not profile and "s3-uploader" in boto3.Session().available_profiles:
        profile = "s3-uploader"
    session = boto3.Session(profile_name=profile, region_name="us-east-1")
    arn = session.client("sts").get_caller_identity()["Arn"]
    if not (arn.startswith(f"arn:aws:iam::{ACCOUNT}:user/") and arn.split("/")[-1] == "s3-uploader"):
        raise RuntimeError(f"Identidad AWS distinta de s3-uploader: {arn}. Revisar el perfil del servicio.")
    return session.client("s3")


def connect():
    import pyodbc
    configured = os.environ.get("LOGISTICA_SQL_CONNECTION")
    if not configured:
        drivers = pyodbc.drivers()
        driver = next((d for d in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server") if d in drivers), None)
        if driver is None:
            raise RuntimeError("Se requiere ODBC Driver 17 o 18 para SQL Server")
        configured = f"DRIVER={{{driver}}};SERVER=SRV01SQLBIPE;DATABASE=master;Trusted_Connection=yes;"
    conn = pyodbc.connect(configured, timeout=15, autocommit=True)
    conn.timeout = 600
    return conn


def publish(s3, cn, first, last):
    partition = f"year={first:%Y}/month={first:%m}"
    entries = []
    with tempfile.TemporaryDirectory(prefix="uy-logistica-") as tmp:
        for mode, name in enumerate(TABLES, start=1):
            path = Path(tmp, name + ".csv.gz")
            item = export_month(cn, mode, first, last, path)
            item["key"] = f"{PREFIX}/{name}/{partition}/{path.name}"
            entries.append(item)
        for item in entries:
            path = Path(tmp, item["key"].rsplit("/", 1)[1])
            s3.upload_file(str(path), BUCKET, item["key"], ExtraArgs={"ExpectedBucketOwner": ACCOUNT, "Metadata": {"sha256": item["sha256"]}})
        manifest = {"desde": first.isoformat(), "hasta": last.isoformat(),
                    "publicado_utc": datetime.now(timezone.utc).isoformat(), "archivos": entries}
        s3.put_object(Bucket=BUCKET, Key=f"{PREFIX}/_control/{partition}/manifest.json",
                      Body=json.dumps(manifest, ensure_ascii=False).encode(), ContentType="application/json",
                      ExpectedBucketOwner=ACCOUNT)
    print(first, "filas", [item["filas"] for item in entries], flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("modo", choices=("historico", "incremental"))
    args = parser.parse_args()
    if not hasattr(csv, "QUOTE_NOTNULL"):
        parser.error("Se requiere Python 3.12 o posterior")
    today = datetime.now(ZoneInfo("America/Montevideo")).date()
    state = Path(os.environ.get("LOCALAPPDATA") or Path.home(), "UY_Logistica_SIM_Raw_S3", "checkpoints")
    state.mkdir(parents=True, exist_ok=True)
    s3 = uploader()
    with closing(connect()) as cn:
        for first, last, closed in windows(args.modo, today):
            checkpoint = state / f"{first:%Y-%m}.ok"
            if closed and checkpoint.is_file():
                continue
            publish(s3, cn, first, last)
            if closed:
                with tempfile.NamedTemporaryFile(dir=state, delete=False) as handle:
                    temp = Path(handle.name)
                    handle.write(last.isoformat().encode())
                temp.replace(checkpoint)


if __name__ == "__main__":
    main()
