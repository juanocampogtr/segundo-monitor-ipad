"""Monitores de Windows: enumerar, encender/apagar el virtual y ubicarlo en DXGI."""
import ctypes
import sys
import time

WINDOWS = sys.platform == "win32"
VIRTUALES = ("virtual display driver", "mttvdd", "iddsampledriver")

if WINDOWS:
    from ctypes import wintypes as w

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("DeviceName", w.WCHAR * 32), ("DeviceString", w.WCHAR * 128),
                    ("StateFlags", w.DWORD), ("DeviceID", w.WCHAR * 128), ("DeviceKey", w.WCHAR * 128)]

    class DEVMODEW(ctypes.Structure):
        _fields_ = [("dmDeviceName", w.WCHAR * 32), ("dmSpecVersion", w.WORD), ("dmDriverVersion", w.WORD),
                    ("dmSize", w.WORD), ("dmDriverExtra", w.WORD), ("dmFields", w.DWORD),
                    ("x", w.LONG), ("y", w.LONG), ("dmDisplayOrientation", w.DWORD),
                    ("dmDisplayFixedOutput", w.DWORD), ("dmColor", ctypes.c_short),
                    ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                    ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                    ("dmFormName", w.WCHAR * 32), ("dmLogPixels", w.WORD), ("dmBitsPerPel", w.DWORD),
                    ("dmPelsWidth", w.DWORD), ("dmPelsHeight", w.DWORD), ("dmDisplayFlags", w.DWORD),
                    ("dmDisplayFrequency", w.DWORD), ("dmICMMethod", w.DWORD), ("dmICMIntent", w.DWORD),
                    ("dmMediaType", w.DWORD), ("dmDitherType", w.DWORD), ("dmReserved1", w.DWORD),
                    ("dmReserved2", w.DWORD), ("dmPanningWidth", w.DWORD), ("dmPanningHeight", w.DWORD)]

    class LUID(ctypes.Structure):
        _fields_ = [("bajo", w.DWORD), ("alto", w.LONG)]

    class ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [("Description", w.WCHAR * 128), ("VendorId", w.UINT), ("DeviceId", w.UINT),
                    ("SubSysId", w.UINT), ("Revision", w.UINT), ("DedicatedVideoMemory", ctypes.c_size_t),
                    ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t),
                    ("AdapterLuid", LUID), ("Flags", w.UINT)]

    class OUTPUT_DESC(ctypes.Structure):
        _fields_ = [("DeviceName", w.WCHAR * 32), ("DesktopCoordinates", w.RECT),
                    ("AttachedToDesktop", w.BOOL), ("Rotation", ctypes.c_int), ("Monitor", w.HMONITOR)]

    user32.EnumDisplayDevicesW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(DISPLAY_DEVICEW), w.DWORD]
    user32.EnumDisplaySettingsExW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(DEVMODEW), w.DWORD]
    user32.ChangeDisplaySettingsExW.argtypes = [w.LPCWSTR, ctypes.POINTER(DEVMODEW), w.HWND, w.DWORD, w.LPVOID]

ACTUAL = 0xFFFFFFFF
DM_POSICION, DM_ANCHO, DM_ALTO, DM_HZ, DM_BITS = 0x20, 0x80000, 0x100000, 0x400000, 0x40000


def activar_dpi():
    """Coordenadas en pixeles reales aunque Windows use escala de 125 %, 150 %, etc."""
    if WINDOWS:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            user32.SetProcessDPIAware()


def _modo(nombre, numero=ACTUAL):
    m = DEVMODEW()
    m.dmSize = ctypes.sizeof(m)
    return m if user32.EnumDisplaySettingsExW(nombre, numero, ctypes.byref(m), 0) else None


def _metodo(objeto, indice, *tipos):
    tabla = ctypes.cast(objeto, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *tipos)(tabla[indice])


def _liberar(objeto):
    _metodo(objeto, 2)(objeto)


def _dxgi():
    """nombre de pantalla -> (adaptador, salida, fabricante)"""
    # IID_IDXGIFactory1 {770aae78-f26f-4dba-a829-253c83d1b387}
    iid = (ctypes.c_ubyte * 16)(0x78, 0xAE, 0x0A, 0x77, 0x6F, 0xF2, 0xBA, 0x4D,
                                0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87)
    fabrica = ctypes.c_void_p()
    if ctypes.WinDLL("dxgi").CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(fabrica)) != 0:
        return {}
    mapa = {}
    try:
        for a in range(32):
            ad = ctypes.c_void_p()
            if _metodo(fabrica, 12, w.UINT, ctypes.POINTER(ctypes.c_void_p))(fabrica, a, ctypes.byref(ad)) != 0:
                break
            desc = ADAPTER_DESC1()
            _metodo(ad, 10, ctypes.POINTER(ADAPTER_DESC1))(ad, ctypes.byref(desc))
            for o in range(32):
                sal = ctypes.c_void_p()
                if _metodo(ad, 7, w.UINT, ctypes.POINTER(ctypes.c_void_p))(ad, o, ctypes.byref(sal)) != 0:
                    break
                od = OUTPUT_DESC()
                _metodo(sal, 7, ctypes.POINTER(OUTPUT_DESC))(sal, ctypes.byref(od))
                mapa[od.DeviceName] = (a, o, desc.VendorId)
                _liberar(sal)
            _liberar(ad)
    finally:
        _liberar(fabrica)
    return mapa


def listar():
    """Monitores encendidos, y tambien los virtuales apagados."""
    if not WINDOWS:
        return []
    dxgi, salida = _dxgi(), []
    for i in range(64):
        d = DISPLAY_DEVICEW()
        d.cb = ctypes.sizeof(d)
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(d), 0):
            break
        virtual = any(v in f"{d.DeviceString} {d.DeviceID}".lower() for v in VIRTUALES)
        encendido = bool(d.StateFlags & 1)
        if not encendido and not virtual:
            continue
        m = _modo(d.DeviceName) if encendido else None
        a, o, fab = dxgi.get(d.DeviceName, (None, None, None))
        salida.append(dict(
            nombre=d.DeviceName, adaptador_texto=d.DeviceString, virtual=virtual, encendido=encendido,
            principal=bool(d.StateFlags & 4), x=m.x if m else 0, y=m.y if m else 0,
            ancho=m.dmPelsWidth if m else 0, alto=m.dmPelsHeight if m else 0,
            hz=m.dmDisplayFrequency if m else 0, adaptador=a, salida=o, fabricante=fab,
        ))
    return salida


def buscar(nombre):
    return next((m for m in listar() if m["nombre"] == nombre), None)


def lugar(nombre):
    """(x, y) de un monitor encendido y el rectangulo de todo el escritorio, o None. Es rapido: se puede preguntar seguido."""
    if not WINDOWS:
        return None
    m = _modo(nombre)
    if not m or not m.dmPelsWidth:
        return None
    return (m.x, m.y), tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))


def modos(nombre):
    s, i = set(), 0
    while (m := _modo(nombre, i)) is not None:
        s.add((m.dmPelsWidth, m.dmPelsHeight, m.dmDisplayFrequency))
        i += 1
    return s


def mejor_modo(disponibles, ancho, alto, hz=60):
    """El modo a `hz` (si no hay, a 60) mas parecido a la pantalla del iPad: nativo, misma proporcion, o el mas cercano."""
    a60 = ([m for m in disponibles if hz - 1 <= m[2] <= hz and m[:2] == (ancho, alto)]
           or [m for m in disponibles if 59 <= m[2] <= 60] or list(disponibles))
    if not a60:
        return None
    if exactos := [m for m in a60 if m[:2] == (ancho, alto)]:
        return max(exactos, key=lambda m: m[2])
    prop = ancho / alto
    caben = [m for m in a60 if m[0] <= ancho * 1.2 and m[1] <= alto * 1.2] or a60
    return min(caben, key=lambda m: (round(abs(m[0] / m[1] - prop), 2), abs(m[0] - ancho), -m[2]))


def encender(nombre, ancho, alto, posicion=None, hz=60):
    """Enciende el monitor virtual con la resolucion del iPad. Devuelve el monitor o None."""
    m = buscar(nombre)
    if m is None or not m["virtual"]:
        return m
    elegido = mejor_modo(modos(nombre), ancho, alto, hz)
    if m["encendido"] and elegido and (m["ancho"], m["alto"], m["hz"]) == elegido:
        return m
    if elegido:
        if m["encendido"]:
            x, y = m["x"], m["y"]
        else:
            otros = [o for o in listar() if o["encendido"]]
            x, y = posicion or (max((o["x"] + o["ancho"] for o in otros), default=0), 0)
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        dm.dmFields = DM_POSICION | DM_ANCHO | DM_ALTO | DM_HZ | DM_BITS
        dm.x, dm.y, dm.dmBitsPerPel = x, y, 32
        dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency = elegido
        user32.ChangeDisplaySettingsExW(nombre, ctypes.byref(dm), None, 0x1 | 0x10000000, None)
        user32.ChangeDisplaySettingsExW(None, None, None, 0, None)
    for intento in range(20):
        m = buscar(nombre)
        if m and m["encendido"] and m["salida"] is not None:
            return m
        if intento == 8:  # segundo metodo: pedir a Windows el modo "Extender"
            user32.SetDisplayConfig(0, None, 0, None, 0x80 | 0x4)
        time.sleep(0.25)
    m = buscar(nombre)
    return m if m and m["encendido"] else None


def apagar(nombre):
    """Quita del escritorio el monitor virtual; Windows devuelve sus ventanas al principal."""
    m = buscar(nombre)
    if not m or not m["virtual"] or not m["encendido"] or m["principal"]:
        return None
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(dm)
    dm.dmFields = DM_POSICION | DM_ANCHO | DM_ALTO
    user32.ChangeDisplaySettingsExW(nombre, ctypes.byref(dm), None, 0x1 | 0x10000000, None)
    user32.ChangeDisplaySettingsExW(None, None, None, 0, None)
    return m["x"], m["y"]


CLAVE = r"Software\Microsoft\Windows\CurrentVersion\RunOnce"


def al_volver(activar):
    """Si el PC se apaga con el monitor virtual encendido, Windows lo prende solo al volver. Mientras esta encendido
    queda anotado que, en el proximo inicio de sesion, este mismo programa lo apague una vez y se cierre."""
    if not WINDOWS or not getattr(sys, "frozen", False):
        return
    import winreg
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLAVE) as k:
            if activar:
                winreg.SetValueEx(k, "SegundoMonitorApagar", 0, winreg.REG_SZ, f'"{sys.executable}" --apagar')
            else:
                winreg.DeleteValue(k, "SegundoMonitorApagar")
    except OSError:
        pass


def apagar_olvidados(intentos=1):
    """Apaga los monitores virtuales que quedaron encendidos sin nadie que los use. Devuelve cuantos eran."""
    n = 0
    for i in range(intentos):
        if i:
            time.sleep(1)  # recien iniciada la sesion, Windows todavia esta acomodando las pantallas
        for m in listar():
            if m["virtual"] and m["encendido"] and not m["principal"]:
                apagar(m["nombre"])
                n += 1
    return n
