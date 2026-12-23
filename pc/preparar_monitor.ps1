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
        winget install --id VirtualDrivers.Virtual-Display-Driver -e --accept-source-agreements --accept-package-agreements
        $d = Dispositivo
        if (-not $d) {
            Fin 'Abre "Virtual Driver Control" desde el menu Inicio, pulsa Install para instalar el controlador, y luego vuelve a pulsar "Preparar monitor virtual".' 2
        }
    }
    if (-not (Test-Path $xmlRuta)) { Fin "No encontre $xmlRuta. Abre Virtual Driver Control una vez y repite este paso." 3 }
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
