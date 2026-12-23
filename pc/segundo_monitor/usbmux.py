"""Conexion TCP con el iPad a traves del cable USB.

El servicio de Apple para Windows (incluido en iTunes y en "Dispositivos Apple")
escucha en 127.0.0.1:27015 y tuneliza conexiones hacia puertos del iPad.
"""
import plistlib
import socket
import struct
import sys

_CAB = struct.Struct("<IIII")  # longitud total, version, tipo, etiqueta
_PLIST = 8


class SinServicio(Exception):
    """No esta instalado o iniciado el servicio de Apple."""


class SinApp(Exception):
    """El iPad esta conectado pero la app no esta abierta."""


def _abrir(direccion=None):
    try:
        if direccion is None and sys.platform != "win32":
            s = socket.socket(socket.AF_UNIX)
            s.settimeout(5)
            s.connect("/var/run/usbmuxd")
            return s
        return socket.create_connection(direccion or ("127.0.0.1", 27015), 5)
    except OSError as e:
        raise SinServicio(str(e)) from e


def _leer(s, n):
    b = b""
    while len(b) < n:
        parte = s.recv(n - len(b))
        if not parte:
            raise ConnectionError("usbmux cerro la conexion")
        b += parte
    return b


def _pedir(s, **campos):
    cuerpo = plistlib.dumps(
        {"ClientVersionString": "segundo-monitor", "ProgName": "segundo-monitor",
         "kLibUSBMuxVersion": 3, **campos}
    )
    s.sendall(_CAB.pack(_CAB.size + len(cuerpo), 1, _PLIST, 1) + cuerpo)
    total, *_ = _CAB.unpack(_leer(s, _CAB.size))
    return plistlib.loads(_leer(s, total - _CAB.size))


def dispositivos(direccion=None):
    """Identificadores de los dispositivos conectados por cable (no por Wi-Fi)."""
    with _abrir(direccion) as s:
        r = _pedir(s, MessageType="ListDevices")
    return [
        d["DeviceID"] for d in r.get("DeviceList", [])
        if d.get("Properties", {}).get("ConnectionType", "USB") == "USB"
    ]


def conectar(dispositivo, puerto, direccion=None):
    s = _abrir(direccion)
    try:
        r = _pedir(s, MessageType="Connect", DeviceID=dispositivo, PortNumber=socket.htons(puerto))
        if r.get("Number") != 0:
            raise SinApp(f"codigo {r.get('Number')}")
        return s
    except BaseException:
        s.close()
        raise
