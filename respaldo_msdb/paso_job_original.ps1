# Paso 1 de UY_Logistica_SIM_Raw_S3 (y del _Historico con "historico") tal como estaba en msdb
# el 17/12/2026 en EC2AMAZ-LE8JDMA. Subsystem: PowerShell. Reintentos: 2 cada 10 min.
# Entre @' y '@ iba el contenido completo de cargar_logistica_uy.original.py (en esta carpeta).
$ErrorActionPreference='Stop'
$py=$env:LOGISTICA_PYTHON
if (!$py) { $py=(Get-Command python.exe -ErrorAction SilentlyContinue).Source }
if (!$py) { throw 'Configure LOGISTICA_PYTHON o python.exe en PATH para la cuenta del job (Python 3.12+)' }
$work=Join-Path ([IO.Path]::GetTempPath()) ('uy-sim-'+[guid]::NewGuid()+'.py')
$src=@'
<< contenido de cargar_logistica_uy.original.py >>
'@
try {
    [IO.File]::WriteAllText($work,$src,(New-Object Text.UTF8Encoding($false)))
    & $py $work incremental
    if ($LASTEXITCODE -ne 0) { throw ('Python fallo con codigo '+$LASTEXITCODE) }
} finally { [IO.File]::Delete($work) }
