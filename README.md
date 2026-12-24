# Segundo Monitor

Usa un iPad como segundo monitor de Windows **por el cable USB**, con toque y Apple Pencil con presión.

La conexión viaja solo por el cable: la app del iPad no escucha en la red Wi-Fi.

## Instalar en el PC (una vez)

1. Instala **Dispositivos Apple** desde Microsoft Store y ábrela con el iPad conectado. Toca **Confiar** en el iPad.
2. Descarga `SegundoMonitor-Windows.zip` de [Releases](../../releases), descomprímelo y abre `SegundoMonitor.exe`.
   Windows puede mostrar un aviso porque el programa no está firmado: **Más información → Ejecutar de todas formas**.
3. Pulsa **Preparar monitor virtual**. Instala [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver)
   y le agrega la resolución del iPad (2160 × 1620).

## Instalar en el iPad

La app se firma en tu propio PC y entra por el cable, sin App Store ni TestFlight. Necesitas una cuenta de Apple
Developer, un certificado de distribución (`.p12`) y un perfil *ad hoc* para `com.juanocampo.segundomonitor` que incluya
tu iPad. Déjalos en Descargas la primera vez: el instalador los guarda en una carpeta que solo abre tu usuario.

1. Descarga `InstalarEnIPad.zip` de [Releases](../../releases) y descomprímelo.
2. Con el iPad conectado y desbloqueado, abre **Instalar en iPad.bat**.

Para actualizar, repite el paso 2: siempre baja la última versión. Nunca subas el certificado ni el perfil al repositorio.

## Usar

Conecta el cable y abre la app en el iPad y el programa en el PC. En Windows, **Configuración → Pantalla**, elige la
escala del monitor nuevo (175 % o 200 % se lee bien) y arrástralo a la posición donde tienes el iPad.

| Gesto | Modo Táctil | Modo Ratón |
|---|---|---|
| Un dedo | toque | clic y arrastrar |
| Dos dedos | desplazar y zoom | desplazar; toque corto = clic derecho |
| Apple Pencil | lápiz con presión | lápiz con presión |

## Retraso

Medido en un iPad 9 (60 Hz) con una RTX 4060, desde que un programa dibuja en Windows hasta que se ve en el iPad:
**unos 42 ms**. El botón **Medir retraso** lo mide en tu equipo y lo separa por pasos.

| Paso | ms |
|---|---|
| Windows dibuja y entrega la imagen | 8 |
| Comprimir en la tarjeta | 2 |
| Cable | 1 |
| Descomprimir en el iPad | 5 |
| Esperar el refresco de la pantalla del iPad | 26 |

Lo que queda es casi todo de la pantalla: iPadOS muestra cada imagen un refresco (17 ms) después de recibirla, y hay que
esperar en promedio medio refresco más. El cursor viaja aparte del video y llega antes.

## Cómo está hecho

- `pc/`: Python. `captura/captura.cpp` toma cada imagen apenas Windows la presenta y la comprime en la tarjeta NVIDIA;
  con otras tarjetas lo hace ffmpeg. `usbmux.py` habla con el servicio de Apple.
- `ipad/`: Swift. Recibe H.264, lo decodifica por hardware, lo dibuja con Metal y devuelve los toques.
- `.github/workflows/` y `codemagic.yaml`: compilan y prueban ambas partes. La del iPad corre en un simulador recibiendo video real.

El programa de Windows incluye [FFmpeg](https://ffmpeg.org) (GPL).
