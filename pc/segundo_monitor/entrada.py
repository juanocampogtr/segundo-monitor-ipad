"""Convierte los toques del iPad en toque, lapiz o raton de Windows."""
import ctypes
import sys
import threading
import time

from .protocolo import BAJA, CANCELA, LAPIZ, MUEVE, SUBE

WINDOWS = sys.platform == "win32"
PT_TOUCH, PT_PEN = 2, 3
EN_RANGO, EN_CONTACTO = 0x2, 0x4
F_CANCELA, F_BAJA, F_MUEVE, F_SUBE = 0x8000, 0x10000, 0x20000, 0x40000

LONG, UINT, DWORD, HANDLE = ctypes.c_int32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p


class PUNTO(ctypes.Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class RECTANGULO(ctypes.Structure):
    _fields_ = [("izq", LONG), ("arr", LONG), ("der", LONG), ("aba", LONG)]


class POINTER_INFO(ctypes.Structure):
    _fields_ = [("pointerType", UINT), ("pointerId", UINT), ("frameId", UINT), ("pointerFlags", UINT),
                ("sourceDevice", HANDLE), ("hwndTarget", HANDLE), ("ptPixelLocation", PUNTO),
                ("ptHimetricLocation", PUNTO), ("ptPixelLocationRaw", PUNTO),
                ("ptHimetricLocationRaw", PUNTO), ("dwTime", DWORD), ("historyCount", UINT),
                ("InputData", LONG), ("dwKeyStates", DWORD), ("PerformanceCount", ctypes.c_uint64),
                ("ButtonChangeType", LONG)]


class POINTER_TOUCH_INFO(ctypes.Structure):
    _fields_ = [("pointerInfo", POINTER_INFO), ("touchFlags", UINT), ("touchMask", UINT),
                ("rcContact", RECTANGULO), ("rcContactRaw", RECTANGULO), ("orientation", UINT),
                ("pressure", UINT)]


class POINTER_PEN_INFO(ctypes.Structure):
    _fields_ = [("pointerInfo", POINTER_INFO), ("penFlags", UINT), ("penMask", UINT), ("pressure", UINT),
                ("rotation", UINT), ("tiltX", LONG), ("tiltY", LONG)]


class _Union(ctypes.Union):
    _fields_ = [("touch", POINTER_TOUCH_INFO), ("pen", POINTER_PEN_INFO)]


class POINTER_TYPE_INFO(ctypes.Structure):
    _fields_ = [("type", UINT), ("u", _Union)]


class Sistema:
    """Llamadas reales a Windows. Las pruebas usan una imitacion."""

    def __init__(self):
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.u.CreateSyntheticPointerDevice.restype = HANDLE
        self.u.CreateSyntheticPointerDevice.argtypes = [UINT, UINT, UINT]
        self.u.InjectSyntheticPointerInput.argtypes = [HANDLE, ctypes.POINTER(POINTER_TYPE_INFO), UINT]
        self.u.DestroySyntheticPointerDevice.argtypes = [HANDLE]
        self.u.DestroySyntheticPointerDevice.restype = None
        self.u.mouse_event.argtypes = [DWORD, DWORD, DWORD, DWORD, ctypes.c_size_t]
        self.u.mouse_event.restype = None
        self.disp = {}

    def inyectar(self, clase, infos):
        if clase not in self.disp:
            self.disp[clase] = self.u.CreateSyntheticPointerDevice(clase, 10 if clase == PT_TOUCH else 1, 1)
        arreglo = (POINTER_TYPE_INFO * len(infos))(*infos)
        if self.u.InjectSyntheticPointerInput(self.disp[clase], arreglo, len(infos)):
            return 0
        return ctypes.get_last_error() or -1

    def origen_virtual(self):
        return self.u.GetSystemMetrics(76), self.u.GetSystemMetrics(77)

    def mover(self, x, y):
        self.u.SetCursorPos(x, y)

    def boton(self, bandera, dato=0):
        self.u.mouse_event(bandera, 0, 0, dato & 0xFFFFFFFF, 0)

    def cerrar(self):
        for d in self.disp.values():
            if d:
                self.u.DestroySyntheticPointerDevice(d)
        self.disp.clear()


class Entrada:
    def __init__(self, zona, modo="tactil", sistema=None, registro=None):
        self.zona, self.modo, self.registro = zona, modo, registro
        self.s = sistema or (Sistema() if WINDOWS else None)
        self.activos = {}
        self.candado = threading.RLock()
        self.vivo = True
        self.raton = None
        if self.s:
            threading.Thread(target=self._sostener, daemon=True).start()

    def reacomodar(self):
        """Las pantallas cambiaron de lugar: se suelta todo y se crean de nuevo los punteros."""
        self.soltar_todo()
        if self.s:
            with self.candado:
                self.s.cerrar()

    def _punto(self, t):
        z = self.zona
        return (z["x"] + min(z["ancho"] - 1, int(t["x"] * z["ancho"])),
                z["y"] + min(z["alto"] - 1, int(t["y"] * z["alto"])))

    def recibir(self, toques):
        if not self.s:
            return
        with self.candado:
            lapiz = [t for t in toques if t["tipo"] == LAPIZ]
            dedos = [t for t in toques if t["tipo"] != LAPIZ]
            if lapiz:
                self._puntero(PT_PEN, lapiz[:1])
            if dedos:
                self._puntero(PT_TOUCH, dedos) if self.modo == "tactil" else self._como_raton(dedos)

    def _puntero(self, clase, toques):
        previos = self.activos.setdefault(clase, {})
        envio = {}
        for t in toques:
            fase, previo = t["fase"], t["id"] in previos
            if fase == BAJA and previo:
                fase = MUEVE
            if fase == MUEVE and not previo:
                fase = BAJA
            if fase in (SUBE, CANCELA) and not previo:
                continue
            envio[t["id"]] = {**t, "fase": fase}
        if not envio:
            return
        # Windows exige que cada envio incluya todos los contactos que siguen abajo.
        for i, t in previos.items():
            envio.setdefault(i, {**t, "fase": MUEVE})
        error = self.s.inyectar(clase, [self._info(clase, t) for t in envio.values()])
        if error:
            if self.registro:
                self.registro.debug("toque rechazado por Windows: %s", error)
            previos.clear()
            return
        for i, t in envio.items():
            if t["fase"] in (SUBE, CANCELA):
                previos.pop(i, None)
            else:
                previos[i] = t

    def _info(self, clase, t):
        x, y = self._punto(t)
        ox, oy = self.s.origen_virtual()
        info = POINTER_TYPE_INFO(type=clase)
        base = info.u.touch if clase == PT_TOUCH else info.u.pen
        p = base.pointerInfo
        p.pointerType, p.pointerId = clase, t["id"]
        p.pointerFlags = {
            BAJA: F_BAJA | EN_RANGO | EN_CONTACTO, MUEVE: F_MUEVE | EN_RANGO | EN_CONTACTO,
            SUBE: F_SUBE, CANCELA: F_SUBE | F_CANCELA,
        }[t["fase"]]
        p.ptPixelLocation = PUNTO(x - ox, y - oy)
        presion = max(1, round(t["presion"] * 1024))
        if clase == PT_TOUCH:
            base.touchMask, base.pressure = 0x1 | 0x4, 512
            base.rcContact = RECTANGULO(x - ox - 4, y - oy - 4, x - ox + 4, y - oy + 4)
        else:
            base.penMask, base.pressure = 0x1 | 0x4 | 0x8, presion
            base.tiltX, base.tiltY = t["incl_x"], t["incl_y"]
        return info

    def _sostener(self):
        """Windows suelta un contacto quieto si no recibe novedades; las repetimos."""
        while self.vivo:
            time.sleep(0.05)
            with self.candado:
                for clase, previos in self.activos.items():
                    if previos:
                        self._puntero(clase, [{**t, "fase": MUEVE} for t in list(previos.values())])

    # Modo raton: un dedo = clic izquierdo, dos dedos = rueda, toque corto con dos = clic derecho.
    def _como_raton(self, dedos):
        g = self.raton
        abajo = [t for t in dedos if t["fase"] in (BAJA, MUEVE)]
        if g is None:
            if not abajo:
                return
            g = self.raton = dict(dedos={}, clic=False, dos=False, movio=False, y=0.0, resto=0.0, t=time.monotonic())
        for t in dedos:
            if t["fase"] in (SUBE, CANCELA):
                g["dedos"].pop(t["id"], None)
            else:
                g["dedos"][t["id"]] = t
        n = len(g["dedos"])
        if n >= 2:
            medio = sum(t["y"] for t in g["dedos"].values()) / n
            if not g["dos"]:
                if g["clic"]:
                    self.s.boton(0x4)
                    g["clic"] = False
                g.update(dos=True, y=medio, inicio=medio)
            else:
                if abs(medio - g["inicio"]) > 0.01:
                    g["movio"] = True
                if g["movio"]:
                    g["resto"] += (medio - g["y"]) * 2400
                    entero = int(g["resto"])
                    if entero:
                        self.s.boton(0x800, entero)
                        g["resto"] -= entero
                g["y"] = medio
        elif n == 1 and not g["dos"]:
            t = next(iter(g["dedos"].values()))
            self.s.mover(*self._punto(t))
            if not g["clic"]:
                self.s.boton(0x2)
                g["clic"] = True
        elif n == 0:
            if g["clic"]:
                self.s.boton(0x4)
            elif g["dos"] and not g["movio"] and time.monotonic() - g["t"] < 0.4:
                self.s.boton(0x8)
                self.s.boton(0x10)
            self.raton = None

    def soltar_todo(self):
        if not self.s:
            return
        with self.candado:
            for clase, previos in self.activos.items():
                if previos:
                    self._puntero(clase, [{**t, "fase": CANCELA} for t in list(previos.values())])
            if self.raton and self.raton["clic"]:
                self.s.boton(0x4)
            self.raton = None

    def cerrar(self):
        self.vivo = False
        self.soltar_todo()
        if self.s:
            with self.candado:
                self.s.cerrar()
