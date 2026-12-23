# Segundo Monitor

Usa un iPad como segundo monitor de Windows **por el cable USB**, con toque y Apple Pencil con presión.

La conexión viaja solo por el cable: la app del iPad no escucha en la red Wi-Fi.

## Instalar en el PC (una vez)

1. Instala **Dispositivos Apple** desde Microsoft Store y ábrela con el iPad conectado. Toca **Confiar** en el iPad.
2. Descarga `SegundoMonitor-Windows.zip` de [Releases](../../releases), descomprímelo y abre `SegundoMonitor.exe`.
   Windows puede mostrar un aviso porque el programa no está firmado: **Más información → Ejecutar de todas formas**.
3. Pulsa **Preparar monitor virtual**. Instala [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver)
   y le agrega la resolución del iPad (2160 × 1620).

## Instalar en el iPad (una vez)

1. En [App Store Connect → Apps](https://appstoreconnect.apple.com/apps) crea una app para iOS con el identificador
   `com.juanocampo.segundomonitor`. Si no sale en la lista, regístralo primero en
   [Identifiers](https://developer.apple.com/account/resources/identifiers/list).
2. En **Usuarios y acceso → Integraciones → Claves de equipo**, crea una clave con acceso **Admin** y descarga el archivo `.p8`.
3. En este repositorio, **Settings → Secrets and variables → Actions**, agrega estos secretos:

   | Secreto | Qué es |
   |---|---|
   | `APPLE_API_KEY` | todo el contenido del archivo `.p8` |
   | `APPLE_API_KEY_ID` | el ID de la clave |
   | `APPLE_API_ISSUER_ID` | el Issuer ID, arriba de la lista de claves |
   | `APPLE_TEAM_ID` | el Team ID, en [Membership](https://developer.apple.com/account#MembershipDetailsCard) |

4. En **Actions → iPad → Run workflow**, ejecuta la compilación.
5. En App Store Connect, abre la app, pestaña **TestFlight**, y crea un grupo interno contigo. Instálala desde la app TestFlight del iPad.

Nunca subas el archivo `.p8` al repositorio. Las versiones de TestFlight caducan a los 90 días: basta con repetir el paso 4.

## Usar

Conecta el cable y abre la app en el iPad y el programa en el PC. En Windows, **Configuración → Pantalla**, elige la
escala del monitor nuevo (175 % o 200 % se lee bien) y arrástralo a la posición donde tienes el iPad.

| Gesto | Modo Táctil | Modo Ratón |
|---|---|---|
| Un dedo | toque | clic y arrastrar |
| Dos dedos | desplazar y zoom | desplazar; toque corto = clic derecho |
| Apple Pencil | lápiz con presión | lápiz con presión |

## Cómo está hecho

- `pc/`: Python. ffmpeg captura el monitor y comprime en la GPU; `usbmux.py` habla con el servicio de Apple.
- `ipad/`: Swift. Recibe H.264, lo decodifica por hardware y devuelve los toques.
- `.github/workflows/`: compilan y prueban ambas partes. La del iPad corre en un simulador recibiendo video real.

El programa de Windows incluye [FFmpeg](https://ffmpeg.org) (GPL).
