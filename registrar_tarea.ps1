<#
Registra en el Programador de tareas la carga diaria (modo incremental) de Logística UY.

Ejecutar en el servidor, en PowerShell como Administrador, desde la carpeta del proyecto:
    powershell -ExecutionPolicy Bypass -File .\registrar_tarea.ps1

La hora se indica en hora de Montevideo y se convierte a la hora del servidor
(los EC2 Windows suelen estar en UTC: 00:30 Montevideo = 03:30 UTC).
Pide la contraseña de la cuenta en una ventana de Windows para que la tarea corra
aunque nadie haya iniciado sesión. La contraseña la guarda Windows, no este script.
#>
param(
    [string]$Python      = "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe",
    [string]$Carpeta     = "C:\Users\Administrator\Desktop\etl_rutas_uru",
    [string]$HoraMontevideo = "00:30",
    [string]$NombreTarea = "UY_Logistica_SIM_Raw_S3_Diario"
)
$ErrorActionPreference = "Stop"

if ($Python -like "*\WindowsApps\*") { throw "Use el python.exe real, no el alias de WindowsApps." }
foreach ($ruta in @($Python, (Join-Path $Carpeta "cargar_logistica_uy.py"), (Join-Path $Carpeta "logistica_uy"))) {
    if (-not (Test-Path $ruta)) { throw "No existe: $ruta" }
}

# Hora de Montevideo -> hora local del servidor
$tzUy   = [TimeZoneInfo]::FindSystemTimeZoneById("Montevideo Standard Time")
$hoyUy  = [TimeZoneInfo]::ConvertTime([DateTime]::UtcNow, $tzUy).Date
$horaUy = [DateTime]::SpecifyKind($hoyUy.Add([TimeSpan]::Parse($HoraMontevideo)), [DateTimeKind]::Unspecified)
$horaLocal = [TimeZoneInfo]::ConvertTime($horaUy, $tzUy, [TimeZoneInfo]::Local)
Write-Host ("Zona del servidor: {0}. {1} Montevideo = {2:HH:mm} hora del servidor." -f `
    [TimeZoneInfo]::Local.Id, $HoraMontevideo, $horaLocal)

$accion = New-ScheduledTaskAction -Execute $Python `
    -Argument ('"{0}" incremental' -f (Join-Path $Carpeta "cargar_logistica_uy.py")) `
    -WorkingDirectory $Carpeta
$disparador = New-ScheduledTaskTrigger -Daily -At $horaLocal
# Los reintentos (2 cada 10 min) los hace Python: el reinicio por fallo del Programador
# de tareas no reacciona al código de salida del programa.
$config = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Cuenta con la que correrá la tarea"
Register-ScheduledTask -TaskName $NombreTarea -Action $accion -Trigger $disparador -Settings $config `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Highest `
    -Description "Carga raw diaria de SIM Uruguay a S3 (datalake-humanova). Logs en $Carpeta\logs" -Force | Out-Null

Get-ScheduledTask -TaskName $NombreTarea | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime, LastRunTime, LastTaskResult | Format-List
Write-Host "Para probarla ya: Start-ScheduledTask -TaskName $NombreTarea"
