"""Sigue el cursor de Windows y lo manda aparte del video, para que el iPad lo dibuje sin esperar."""
import ctypes
import struct
import sys
import threading
import time

from . import protocolo as P

WINDOWS = sys.platform == "win32"
_FORMA = struct.Struct(">HHHHf")
_POS = struct.Struct(">Bff")

if WINDOWS:
    from ctypes import wintypes as w

    u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")

    class CURSORINFO(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hCursor", w.HANDLE), ("pt", w.POINT)]

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", w.BOOL), ("x", w.DWORD), ("y", w.DWORD), ("mascara", w.HBITMAP), ("color", w.HBITMAP)]

    class BITMAP(ctypes.Structure):
        _fields_ = [("tipo", w.LONG), ("ancho", w.LONG), ("alto", w.LONG), ("fila", w.LONG), ("planos", w.WORD),
                    ("bits", w.WORD), ("datos", ctypes.c_void_p)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                    ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD), ("a", w.LONG),
                    ("b", w.LONG), ("c", w.DWORD), ("d", w.DWORD)]

    u.GetIconInfo.argtypes = [w.HANDLE, ctypes.POINTER(ICONINFO)]
    u.GetDC.argtypes, u.GetDC.restype = [w.HWND], w.HDC
    u.ReleaseDC.argtypes = [w.HWND, w.HDC]
    u.DrawIconEx.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, w.HANDLE, ctypes.c_int, ctypes.c_int, w.UINT, w.HBRUSH, w.UINT]
    u.MonitorFromPoint.argtypes, u.MonitorFromPoint.restype = [w.POINT, w.DWORD], w.HMONITOR
    g.GetObjectW.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p]
    g.CreateCompatibleDC.argtypes, g.CreateCompatibleDC.restype = [w.HDC], w.HDC
    g.CreateDIBSection.argtypes = [w.HDC, ctypes.c_void_p, w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD]
    g.CreateDIBSection.restype = w.HBITMAP
    g.SelectObject.argtypes, g.SelectObject.restype = [w.HDC, w.HANDLE], w.HANDLE
    g.DeleteObject.argtypes = [w.HANDLE]
    g.DeleteDC.argtypes = [w.HDC]


def componer(ancho, alto, sobre_negro, sobre_blanco):
    """BGRA premultiplicado a partir del cursor dibujado sobre negro y sobre blanco."""
    salida, invertidos = bytearray(ancho * alto * 4), []
    for i in range(0, ancho * alto * 4, 4):
        n, b = sobre_negro[i:i + 3], sobre_blanco[i:i + 3]
        alfa = 255 - (b[1] - n[1])
        if alfa > 255 + 64:  # pixel que invierte el fondo, como la barra de texto: se dibuja negro con borde
            invertidos.append(i // 4)
            salida[i:i + 4] = b"\0\0\0\xff"
        else:
            alfa = max(0, min(255, alfa))
            salida[i:i + 4] = bytes((min(n[0], alfa), min(n[1], alfa), min(n[2], alfa), alfa))
    for p in invertidos:
        x, y = p % ancho, p // ancho
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            if 0 <= x + dx < ancho and 0 <= y + dy < alto:
                j = ((y + dy) * ancho + x + dx) * 4
                if salida[j + 3] == 0:
                    salida[j:j + 4] = b"\xff\xff\xff\xff"
    return bytes(salida)


def _forma(manija):
    """(ancho, alto, centro_x, centro_y, pixeles) o None."""
    ii = ICONINFO()
    if not u.GetIconInfo(manija, ctypes.byref(ii)):
        return None
    try:
        bm = BITMAP()
        g.GetObjectW(ii.color or ii.mascara, ctypes.sizeof(bm), ctypes.byref(bm))
        ancho, alto = bm.ancho, bm.alto if ii.color else bm.alto // 2
    finally:
        for h in (ii.color, ii.mascara):
            if h:
                g.DeleteObject(h)
    if not (0 < ancho <= 512 and 0 < alto <= 512):
        return None
    dc0 = u.GetDC(None)
    dc = g.CreateCompatibleDC(dc0)
    u.ReleaseDC(None, dc0)
    cab = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), ancho, -alto, 1, 32, 0, 0, 0, 0, 0, 0)
    datos = ctypes.c_void_p()
    mapa = g.CreateDIBSection(dc, ctypes.byref(cab), 0, ctypes.byref(datos), None, 0)
    viejo = g.SelectObject(dc, mapa)
    vistas = []
    try:
        for fondo in (0, 255):
            ctypes.memset(datos, fondo, ancho * alto * 4)
            u.DrawIconEx(dc, 0, 0, manija, ancho, alto, 0, None, 3)
            g.GdiFlush()
            vistas.append(ctypes.string_at(datos, ancho * alto * 4))
    finally:
        g.SelectObject(dc, viejo)
        g.DeleteObject(mapa)
        g.DeleteDC(dc)
    return ancho, alto, min(ii.x, ancho - 1), min(ii.y, alto - 1), componer(ancho, alto, *vistas)


def _escala(ancho, monitor):
    """Windows agranda el cursor segun la escala del monitor, pero a veces entrega el dibujo pequeno."""
    base = u.GetSystemMetrics(13)
    dx, dy = w.UINT(96), w.UINT(96)
    try:
        m = u.MonitorFromPoint(w.POINT(monitor["x"] + 1, monitor["y"] + 1), 2)
        ctypes.WinDLL("shcore").GetDpiForMonitor(w.HANDLE(m), 0, ctypes.byref(dx), ctypes.byref(dy))
        esperado = u.GetSystemMetricsForDpi(13, dx.value)
    except (OSError, AttributeError):
        return 1.0
    return esperado / ancho if ancho == base or ancho == 32 < esperado else 1.0


LATIDO = 0.1


class Seguidor(threading.Thread):
    """`mandar(datos)` se llama cuando algo cambia. `latir(datos)` repite la posicion cada LATIDO segundos: si el iPad
    pasa mas de un cuarto de segundo sin dibujar, descarta los dos primeros cuadros del siguiente movimiento (33 ms)."""

    def __init__(self, monitor, mandar, latir=None):
        super().__init__(daemon=True)
        self.m, self.mandar, self.latir, self.vivo = monitor, mandar, latir or (lambda d: None), True
        self.repetir = False  # vuelve a mandar forma y posicion

    def cerrar(self):
        self.vivo = False
        if self is not threading.current_thread():
            self.join(1)

    def run(self):
        try:
            self._seguir() if WINDOWS else self._simular()
        except OSError:
            pass  # se corto la conexion; la sesion ya se entera por su lado

    def _seguir(self):
        antes, manija, ultimo = None, None, 0
        formas = {}
        while self.vivo:
            z = self.m  # sus coordenadas cambian si se reacomodan las pantallas
            if self.repetir:
                self.repetir, antes, manija = False, None, None
            ci = CURSORINFO()
            ci.cbSize = ctypes.sizeof(ci)
            if u.GetCursorInfo(ctypes.byref(ci)):
                x, y = (ci.pt.x - z["x"]) / z["ancho"], (ci.pt.y - z["y"]) / z["alto"]
                # flags 1 = visible; 2 = oculto porque se esta usando el toque
                pos = (1, x, y) if ci.flags == 1 and ci.hCursor and 0 <= x < 1 and 0 <= y < 1 else (0, 0.0, 0.0)
                if pos[0] and ci.hCursor != manija:
                    if ci.hCursor not in formas or len(formas) > 64:
                        formas[ci.hCursor] = _forma(ci.hCursor)
                    if f := formas[ci.hCursor]:
                        self.mandar(P.empacar(P.FORMA, _FORMA.pack(*f[:4], _escala(f[0], z)) + f[4]))
                    manija = ci.hCursor
                ahora = time.monotonic()
                if pos != antes:
                    antes, ultimo = pos, ahora
                    self.mandar(P.empacar(P.CURSOR, _POS.pack(*pos)))
                elif ahora - ultimo > LATIDO:
                    ultimo = ahora
                    self.latir(P.empacar(P.CURSOR, _POS.pack(*pos)))
            time.sleep(0.002)

    def _simular(self):
        """Para las pruebas sin Windows: un cuadrado que da vueltas."""
        import math
        n = 48
        px = b"".join(b"\x30\x30\xe0\xff" if 4 <= i % n < n - 4 and 4 <= i // n < n - 4 else b"\xff\xff\xff\xff" for i in range(n * n))
        self.mandar(P.empacar(P.FORMA, _FORMA.pack(n, n, n // 2, n // 2, 1.0) + px))
        t = 0.0
        while self.vivo:
            t += 0.03
            self.mandar(P.empacar(P.CURSOR, _POS.pack(1, .5 + .3 * math.cos(t), .5 + .3 * math.sin(t))))
            time.sleep(0.008)
