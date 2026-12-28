<#
Registra en el Programador de tareas la carga por horas (modo incremental) de Logística UY.

Ejecutar en el servidor, en PowerShell como Administrador, desde la carpeta del proyecto:
    powershell -ExecutionPolicy Bypass -File .\registrar_tarea.ps1

Corre cada 60 minutos, en punto y las 24 horas (-IntervaloMinutos para cambiarlo). Cada
ejecución relee el mes en curso hasta hoy y reemplaza sus archivos en S3. Si una carga sigue
en marcha cuando toca la siguiente, esa siguiente se omite.
Volver a ejecutar este script reemplaza la tarea existente: se conserva el nombre "_Diario"
para no dejar dos tareas activas.
Pide la contraseña de la cuenta en una ventana de Windows para que la tarea corra
aunque nadie haya iniciado sesión. La contraseña la guarda Windows, no este script.
#>
param(
    [string]$Python      = "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe",
    [string]$Carpeta     = "C:\Users\Administrator\Desktop\etl_rutas_uru",
    [ValidateRange(30, 1440)]
    [int]$IntervaloMinutos = 60,
    [string]$NombreTarea = "UY_Logistica_SIM_Raw_S3_Diario"
)
$ErrorActionPreference = "Stop"

if ($Python -like "*\WindowsApps\*") { throw "Use el python.exe real, no el alias de WindowsApps." }
foreach ($ruta in @($Python, (Join-Path $Carpeta "cargar_logistica_uy.py"), (Join-Path $Carpeta "logistica_uy"))) {
    if (-not (Test-Path $ruta)) { throw "No existe: $ruta" }
}

$accion = New-ScheduledTaskAction -Execute $Python `
    -Argument ('"{0}" incremental' -f (Join-Path $Carpeta "cargar_logistica_uy.py")) `
    -WorkingDirectory $Carpeta
# Empieza a contar desde las 00:00 de hoy para que caiga en punto. Sin -RepetitionDuration
# la repetición no termina nunca.
$disparador = New-ScheduledTaskTrigger -Once -At ([DateTime]::Today) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervaloMinutos)
# Los reintentos (2 cada 10 min) los hace Python: el reinicio por fallo del Programador
# de tareas no reacciona al código de salida del programa. El límite de 55 minutos evita que
# una ejecución colgada bloquee las siguientes.
$config = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 55) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Cuenta con la que correrá la tarea"
Register-ScheduledTask -TaskName $NombreTarea -Action $accion -Trigger $disparador -Settings $config `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Highest `
    -Description "Carga raw de SIM Uruguay a S3 (datalake-humanova). Cada $IntervaloMinutos minutos. Logs en $Carpeta\logs" -Force | Out-Null

Get-ScheduledTask -TaskName $NombreTarea | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime, LastRunTime, LastTaskResult | Format-List
Write-Host "Para probarla ya: Start-ScheduledTask -TaskName $NombreTarea"
