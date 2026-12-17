"""Carga raw de SIM Uruguay a S3 (arquitectura hexagonal).

domain/       reglas puras (ventanas mensuales, manifiesto)
application/  puertos + caso de uso CargarLogistica
adapters/     inbound (CLI) y outbound (SQL Server, CSV gzip, S3, checkpoints, reloj)
"""
