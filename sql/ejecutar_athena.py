"""Ejecuta en Athena, en orden, las sentencias de uno o más archivos .sql.

Uso:  python sql/ejecutar_athena.py sql/athena/01_raw.sql [otro.sql ...] [--perfil default]
Las sentencias se separan por ';' al final de línea. Se detiene en el primer error.
"""
import argparse
import re
import sys
import time
from pathlib import Path

import boto3


def sentencias(texto: str) -> list[str]:
    sin_comentarios = "\n".join(l for l in texto.splitlines() if not l.strip().startswith("--"))
    return [s.strip() for s in re.split(r";\s*$", sin_comentarios, flags=re.M) if s.strip()]


def ejecutar(athena, sql: str, workgroup: str) -> dict:
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=workgroup)["QueryExecutionId"]
    while True:
        ex = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        estado = ex["Status"]["State"]
        if estado in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return {"id": qid, "estado": estado, "motivo": ex["Status"].get("StateChangeReason", ""),
                    "escaneado_mb": round(ex.get("Statistics", {}).get("DataScannedInBytes", 0) / 1e6, 2)}
        time.sleep(1.5)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("archivos", nargs="+")
    p.add_argument("--perfil", default=None)
    p.add_argument("--workgroup", default="primary")
    p.add_argument("--region", default="us-east-1")
    a = p.parse_args()
    athena = boto3.Session(profile_name=a.perfil, region_name=a.region).client("athena")
    for archivo in a.archivos:
        for sql in sentencias(Path(archivo).read_text(encoding="utf-8")):
            r = ejecutar(athena, sql, a.workgroup)
            print(f"[{r['estado']}] {sql.splitlines()[0][:90]} ({r['escaneado_mb']} MB)", flush=True)
            if r["estado"] != "SUCCEEDED":
                print("   ", r["motivo"], file=sys.stderr)
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
