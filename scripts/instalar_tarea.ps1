# Crea (o reemplaza) una tarea programada de Windows que corre una pasada cada 10 minutos
# en las horas que siguen a las clases, y otra al iniciar sesión.
# Uso: powershell -ExecutionPolicy Bypass -File scripts\instalar_tarea.ps1 [-Desde 20:00] [-Horas 5] [-DesdeSabado 12:00]
param(
    [string]$Nombre = "Publicar grabaciones",
    [string]$Desde = "20:00",        # primera pasada de cada día
    [int]$Horas = 5,                 # durante cuántas horas repite cada 10 minutos
    [string]$DesdeSabado = "",       # opcional: otra ventana los sábados (por ejemplo, 12:00 si hay clase en la mañana)
    [string]$Python = "",            # pythonw.exe a usar; por defecto, el primero del PATH
    [string]$Config = ""             # opcional: config.json en otra ruta
)
$ErrorActionPreference = "Stop"

$carpeta = Split-Path -Parent $PSScriptRoot
$script = Join-Path $carpeta "publicar_grabaciones.py"
if (-not $Python) { $Python = (Get-Command pythonw -ErrorAction Stop).Source }
$consola = Join-Path (Split-Path -Parent $Python) "python.exe"

# Revisa que ese Python sirva antes de programar nada.
& $consola -c "import sys; assert sys.version_info >= (3, 12), sys.version; import googleapiclient, google_auth_oauthlib, requests, send2trash"
if ($LASTEXITCODE -ne 0) {
    throw "$consola no es Python 3.12 o le faltan dependencias: corre '$consola -m pip install -r requirements.txt'."
}

$argumentos = "`"$script`""
if ($Config) { $argumentos += " --config `"$((Resolve-Path $Config).Path)`"" }

$accion = New-ScheduledTaskAction -Execute $Python -Argument $argumentos -WorkingDirectory $carpeta
$repetir = { param($hora) (New-ScheduledTaskTrigger -Once -At $hora `
    -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Hours $Horas)).Repetition }
$diaria = New-ScheduledTaskTrigger -Daily -At $Desde
$diaria.Repetition = & $repetir $Desde
$disparadores = @($diaria, (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME))
if ($DesdeSabado) {
    $sabado = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Saturday -At $DesdeSabado
    $sabado.Repetition = & $repetir $DesdeSabado
    $disparadores += $sabado
}
$ajustes = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $Nombre -Action $accion -Trigger $disparadores -Settings $ajustes `
    -Description "Publica en Google Classroom las grabaciones de clase de Zoom." -Force | Out-Null
$extra = if ($DesdeSabado) { ", los sábados también desde las $DesdeSabado" } else { "" }
Write-Output "Tarea '$Nombre' creada: cada 10 min desde las $Desde durante $Horas h$extra, y al iniciar sesión."
