"""Mensajes entre el PC y el iPad.

Cada mensaje es: tipo (1 byte) + longitud (4 bytes, big endian) + contenido.
Si cambias algo aqui, cambia tambien ipad/Sources/Protocolo.swift.
"""
import json
import struct

PUERTO = 24680
VERSION = 1
MAX_MENSAJE = 32 * 1024 * 1024

# PC -> iPad
HOLA_PC = 0x01  # json
CONFIG = 0x02  # avcC (SPS y PPS)
CUADRO = 0x03  # numero u32, clave u8, H.264 con longitudes de 4 bytes
AVISO = 0x04  # texto utf-8

# iPad -> PC
HOLA_IPAD = 0x10  # json
TOQUES = 0x11  # cantidad u8 + _TOQUE por cada uno
RECIBIDO = 0x12  # numero u32
PEDIR_CLAVE = 0x13  # vacio

_CAB = struct.Struct(">BI")
_TOQUE = struct.Struct(">BBBHHHbb")

DEDO, LAPIZ = 0, 1
BAJA, MUEVE, SUBE, CANCELA = 0, 1, 2, 3


class Cerrado(ConnectionError):
    pass


def empacar(tipo, datos=b""):
    return _CAB.pack(tipo, len(datos)) + datos


def empacar_json(tipo, objeto):
    return empacar(tipo, json.dumps(objeto).encode())


def leer_exacto(sock, n):
    partes = bytearray(n)
    vista = memoryview(partes)
    leido = 0
    while leido < n:
        k = sock.recv_into(vista[leido:])
        if not k:
            raise Cerrado("conexion cerrada")
        leido += k
    return bytes(partes)


def leer(sock):
    tipo, n = _CAB.unpack(leer_exacto(sock, _CAB.size))
    if n > MAX_MENSAJE:
        raise Cerrado(f"mensaje demasiado grande: {n}")
    return tipo, leer_exacto(sock, n) if n else b""


def leer_toques(datos):
    """Lista de dict con id, tipo, fase, x, y, presion (0..1), incl_x, incl_y (grados)."""
    n = datos[0]
    if len(datos) != 1 + n * _TOQUE.size:
        raise ValueError("toques mal formados")
    salida = []
    for i in range(n):
        ident, tipo, fase, x, y, p, ix, iy = _TOQUE.unpack_from(datos, 1 + i * _TOQUE.size)
        salida.append(
            dict(id=ident, tipo=tipo, fase=fase, x=x / 65535, y=y / 65535,
                 presion=p / 65535, incl_x=ix, incl_y=iy)
        )
    return salida


def empacar_toques(toques):
    return bytes([len(toques)]) + b"".join(
        _TOQUE.pack(t["id"], t["tipo"], t["fase"], round(t["x"] * 65535), round(t["y"] * 65535),
                    round(t["presion"] * 65535), t["incl_x"], t["incl_y"])
        for t in toques
    )
