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
        winget install --id VirtualDrivers.Virtual-Display-Driver -e --accept-source-agreements --accept-package-agreements --disable-interactivity
        $lugares = @("$env:LOCALAPPDATA\Microsoft\WinGet\Packages", "$env:ProgramFiles\WinGet\Packages") | Where-Object { Test-Path $_ }
        $paquete = Get-ChildItem $lugares -Directory -Filter 'VirtualDrivers.Virtual-Display-Driver*' | Select-Object -First 1
        if (-not $paquete) { Fin 'No se pudo descargar el controlador. Revisa tu conexion a internet e intenta de nuevo.' 2 }
        $arq = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'ARM64' } else { 'x86' }  # el paquete llama x86 a la version de 64 bits
        $inf = Join-Path $paquete.FullName "SignedDrivers\$arq\VDD\MttVDD.inf"
        $devcon = Join-Path $paquete.FullName 'Dependencies\devcon.exe'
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
