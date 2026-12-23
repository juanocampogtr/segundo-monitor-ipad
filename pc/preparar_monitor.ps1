# Deja listo el monitor virtual con la resolucion del iPad. Requiere permisos de administrador.
param([switch]$SinPausa)
$ErrorActionPreference = 'Stop'
$xmlRuta = 'C:\VirtualDisplayDriver\vdd_settings.xml'
function Fin($texto, $codigo) {
    Write-Host "`n$texto`n"
    if (-not $SinPausa) { Read-Host 'Pulsa Enter para cerrar' }
    exit $codigo
}
function Dispositivo {
    Get-PnpDevice -Class Display -ErrorAction SilentlyContinue |
        Where-Object { $_.FriendlyName -like '*Virtual Display*' -or $_.InstanceId -like '*MTTVDD*' -or $_.HardwareID -contains 'Root\MttVDD' } |
        Select-Object -First 1
}
try {
    $d = Dispositivo
    if (-not $d) {
        Write-Host 'Descargando Virtual Display Driver (proyecto gratuito y de codigo abierto)...'
        # Version fija y verificada: si el archivo no es exactamente el oficial, no se instala.
        $url = 'https://github.com/VirtualDrivers/Virtual-Display-Driver/releases/download/25.7.23/VDD.Control.25.7.23.zip'
        $huella = 'A701F2272E9FCF382849B24F913C6DD07597B3B1116525F2E90182F019609154'
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = 'SilentlyContinue'
        $trabajo = Join-Path $env:ProgramFiles 'SegundoMonitor-Controlador'
        New-Item -ItemType Directory -Force $trabajo | Out-Null
        $zip = Join-Path $trabajo 'vdd.zip'
        Invoke-WebRequest -UseBasicParsing $url -OutFile $zip
        if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $huella) {
            Remove-Item $zip
            Fin 'El archivo descargado no coincide con el oficial, asi que no se instalo. Intenta de nuevo.' 2
        }
        Expand-Archive $zip $trabajo -Force
        Remove-Item $zip
        $arq = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'ARM64' } else { 'x86' }  # el paquete llama x86 a la version de 64 bits
        $inf = Get-ChildItem $trabajo -Recurse -Filter MttVDD.inf | Where-Object { $_.FullName -like "*\$arq\*" } | Select-Object -First 1 -ExpandProperty FullName
        $devcon = Get-ChildItem $trabajo -Recurse -Filter devcon.exe | Select-Object -First 1 -ExpandProperty FullName
        if (-not $inf -or -not $devcon) { Fin 'La descarga llego incompleta. Intenta de nuevo.' 2 }
        New-Item -ItemType Directory -Force (Split-Path $xmlRuta) | Out-Null
        if (-not (Test-Path $xmlRuta)) { Copy-Item (Join-Path (Split-Path $inf) 'vdd_settings.xml') $xmlRuta }
        Write-Host 'Instalando el controlador. Si Windows pregunta, pulsa Instalar.'
        & $devcon install $inf 'Root\MttVDD'
        Start-Sleep 3
        $d = Dispositivo
        if (-not $d) { Fin 'Windows no acepto el controlador. Copia lo que dice arriba y enviaselo a Claude.' 2 }
    }
    if (-not (Test-Path $xmlRuta)) { Fin "No encontre $xmlRuta" 3 }
    Copy-Item $xmlRuta "$xmlRuta.copia" -Force
    [xml]$x = Get-Content $xmlRuta -Raw
    $lista = $x.vdd_settings.SelectSingleNode('resolutions')
    foreach ($r in @(@(2160, 1620), @(1440, 1080))) {
        $hay = $lista.SelectNodes('resolution') | Where-Object { [int]$_.width -eq $r[0] -and [int]$_.height -eq $r[1] }
        if ($hay) { continue }
        $n = $x.CreateElement('resolution')
        foreach ($c in @(@('width', $r[0]), @('height', $r[1]), @('refresh_rate', 60))) {
            $e = $x.CreateElement($c[0]); $e.InnerText = "$($c[1])"; [void]$n.AppendChild($e)
        }
        [void]$lista.AppendChild($n)
    }
    $cuenta = $x.vdd_settings.SelectSingleNode('monitors/count')
    if ($cuenta -and [int]$cuenta.InnerText -lt 1) { $cuenta.InnerText = '1' }
    $x.Save($xmlRuta)
    Disable-PnpDevice -InstanceId $d.InstanceId -Confirm:$false
    Start-Sleep 2
    Enable-PnpDevice -InstanceId $d.InstanceId -Confirm:$false
    Start-Sleep 3
    Fin 'Listo. Ya puedes conectar el iPad.' 0
} catch {
    Fin "No se pudo terminar: $_" 1
}
