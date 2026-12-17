<#
Registra en el Programador de tareas la carga diaria (modo incremental) de Logística UY.

Ejecutar en el servidor, en PowerShell como Administrador, desde la carpeta del proyecto:
    powershell -ExecutionPolicy Bypass -File .\registrar_tarea.ps1

La hora (-HoraServidor, por defecto 00:00) es la del reloj del servidor. El script muestra
a qué hora de Montevideo equivale y avisa si en Montevideo todavía es el día anterior,
porque el programa calcula "hoy" con la fecha de Montevideo.
Pide la contraseña de la cuenta en una ventana de Windows para que la tarea corra
aunque nadie haya iniciado sesión. La contraseña la guarda Windows, no este script.
#>
param(
    [string]$Python      = "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe",
    [string]$Carpeta     = "C:\Users\Administrator\Desktop\etl_rutas_uru",
    [string]$HoraServidor = "00:00",
    [string]$NombreTarea = "UY_Logistica_SIM_Raw_S3_Diario"
)
$ErrorActionPreference = "Stop"

if ($Python -like "*\WindowsApps\*") { throw "Use el python.exe real, no el alias de WindowsApps." }
foreach ($ruta in @($Python, (Join-Path $Carpeta "cargar_logistica_uy.py"), (Join-Path $Carpeta "logistica_uy"))) {
    if (-not (Test-Path $ruta)) { throw "No existe: $ruta" }
}

# Hora del servidor; se informa su equivalente en Montevideo
$tzUy      = [TimeZoneInfo]::FindSystemTimeZoneById("Montevideo Standard Time")
$horaLocal = [DateTime]::Today.AddDays(1).Add([TimeSpan]::Parse($HoraServidor))
$horaUy    = [TimeZoneInfo]::ConvertTime($horaLocal, [TimeZoneInfo]::Local, $tzUy)
Write-Host ("Zona del servidor: {0}. {1:HH:mm} servidor = {2:HH:mm} Montevideo." -f `
    [TimeZoneInfo]::Local.Id, $horaLocal, $horaUy)
if ($horaUy.Date -lt $horaLocal.Date) {
    Write-Warning ("A esa hora en Montevideo todavía es el día anterior: la carga no incluiría completo " +
                   "el último día. Use una hora de servidor más tardía.")
}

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
