"""Punto de entrada compatible con los jobs de SQL Agent.

Uso:  python cargar_logistica_uy.py historico|incremental [--probar-conexion]
La lógica vive en el paquete logistica_uy (arquitectura hexagonal).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from logistica_uy.adapters.inbound.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
