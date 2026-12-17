"""Tests sin infraestructura: el caso de uso se prueba con dobles de los puertos.

Ejecutar:  python -m unittest discover -s tests -v
"""
import csv
import gzip
import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from logistica_uy.adapters.outbound.csv_gzip import CsvGzipSerializador
from logistica_uy.adapters.outbound.local import ArchivoCheckpoints
from logistica_uy.adapters.outbound.sql_server import construir_cadena_conexion
from logistica_uy.application.cargar_logistica import CargarLogistica
from logistica_uy.application.ports import ResultadoConsulta
from logistica_uy.config import SqlConfig
from logistica_uy.domain.model import Dataset, ModoCarga, Periodo, periodos


class FuenteFalsa:
    def __init__(self):
        self.llamadas = []

    @contextmanager
    def consultar(self, dataset, periodo):
        self.llamadas.append((dataset, periodo.desde, periodo.hasta))
        yield ResultadoConsulta(["id", "txt"], iter([[(dataset.value, "a")]]))


class AlmacenFalso:
    def __init__(self):
        self.objetos = {}

    def subir_archivo(self, origen, clave, sha256):
        self.objetos[clave] = origen.read_bytes()

    def subir_json(self, clave, contenido):
        self.objetos[clave] = contenido


class RelojFijo:
    def __init__(self, hoy):
        self._hoy = hoy

    def hoy_local(self):
        return self._hoy

    def ahora_utc(self):
        return datetime(2026, 12, 17, tzinfo=timezone.utc)


class TestDominio(unittest.TestCase):
    def test_historico_71_meses_cerrados(self):
        ps = list(periodos(ModoCarga.HISTORICO, date(2026, 12, 17)))
        self.assertEqual(len(ps), 71)
        self.assertTrue(all(p.cerrado for p in ps))
        self.assertEqual((ps[0].desde, ps[-1].hasta), (date(2021, 1, 1), date(2026, 11, 30)))

    def test_incremental_relee_mes_anterior_7_dias(self):
        ps = list(periodos(ModoCarga.INCREMENTAL, date(2027, 1, 7)))
        self.assertEqual([(p.clave, p.cerrado) for p in ps], [("2026-12", False), ("2027-01", False)])
        ps = list(periodos(ModoCarga.INCREMENTAL, date(2027, 1, 8)))
        self.assertEqual([(p.clave, p.cerrado) for p in ps], [("2026-12", True), ("2027-01", False)])
        self.assertEqual(ps[1].hasta, date(2027, 1, 8))


class TestSerializador(unittest.TestCase):
    def test_null_vs_vacio_y_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp, "x.csv.gz")
            res = ResultadoConsulta(["a", "b"], iter([[(None, ""), ("0012", "x,\ny")]]))
            filas, sha = CsvGzipSerializador().escribir(res, ruta)
            datos = ruta.read_bytes()
            texto = gzip.decompress(datos).decode("utf-8")
        self.assertEqual(filas, 2)
        self.assertEqual(sha, hashlib.sha256(datos).hexdigest())
        self.assertIn('"a","b"\r\n,""\r\n', texto)
        self.assertEqual(list(csv.reader(io.StringIO(texto)))[2], ["0012", "x,\ny"])


class TestConexion(unittest.TestCase):
    def _cfg(self, **kw):
        base = dict(servidor="S", base_datos="master", usuario=None, password=None, driver=None,
                    encrypt=True, trust_server_certificate=False, cadena_conexion=None,
                    timeout_login=15, timeout_consulta=600)
        base.update(kw)
        return SqlConfig(**base)

    def test_integrada(self):
        c = construir_cadena_conexion(self._cfg(), ["ODBC Driver 17 for SQL Server"])
        self.assertIn("Trusted_Connection=yes", c)
        self.assertIn("{ODBC Driver 17 for SQL Server}", c)

    def test_sql_auth_escapa_password(self):
        c = construir_cadena_conexion(self._cfg(usuario="u", password="p;}x"), ["ODBC Driver 18 for SQL Server"])
        self.assertIn("UID=u;PWD={p;}}x}", c)
        self.assertNotIn("Trusted_Connection", c)
        self.assertNotIn("p;}x", repr(self._cfg(usuario="u", password="p;}x")))

    def test_usuario_sin_password_falla(self):
        with self.assertRaises(RuntimeError):
            construir_cadena_conexion(self._cfg(usuario="u"), ["ODBC Driver 18 for SQL Server"])


class TestCasoDeUso(unittest.TestCase):
    def test_publica_tres_archivos_y_manifiesto_y_respeta_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            fuente, almacen = FuenteFalsa(), AlmacenFalso()
            checkpoints = ArchivoCheckpoints(Path(tmp))
            caso = CargarLogistica(fuente, CsvGzipSerializador(), almacen, checkpoints,
                                   RelojFijo(date(2027, 1, 10)), "raw/country/uy/logistica")
            caso.ejecutar(ModoCarga.INCREMENTAL)

            self.assertIn("raw/country/uy/logistica/rutas/year=2026/month=12/rutas.csv.gz", almacen.objetos)
            man = json.loads(almacen.objetos["raw/country/uy/logistica/_control/year=2026/month=12/manifest.json"])
            self.assertEqual([a["filas"] for a in man["archivos"]], [1, 1, 1])
            self.assertTrue(checkpoints.existe(Periodo(date(2026, 12, 1), date(2026, 12, 31), True)))
            self.assertEqual(len(fuente.llamadas), 6)  # dic (cerrado) + ene (abierto)

            fuente.llamadas.clear()
            caso.ejecutar(ModoCarga.INCREMENTAL)
            self.assertEqual({d for d, *_ in fuente.llamadas}, set(Dataset))
            self.assertEqual({desde for _, desde, _ in fuente.llamadas}, {date(2027, 1, 1)})


if __name__ == "__main__":
    unittest.main()
