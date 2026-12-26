"""Se corre en Windows con el controlador virtual instalado."""
import json
import pathlib
import sys
import threading
import time
import tkinter as tk

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from segundo_monitor import entrada, pantallas, protocolo as P
from test_todo import toque

pantallas.activar_dpi()


def ver(t):
    print("---", t)
    for m in pantallas.listar():
        print(json.dumps(m))


ver("al inicio")
v = next((m for m in pantallas.listar() if m["virtual"]), None)
assert v, "Windows no muestra el monitor virtual"
n = v["nombre"]
print("modos:", sorted(pantallas.modos(n)))
m = pantallas.encender(n, 2160, 1620)
ver("encendido")
assert m and (m["ancho"], m["alto"]) == (2160, 1620), m
pos = pantallas.apagar(n)
time.sleep(2)
ver(f"apagado, estaba en {pos}")
m = pantallas.buscar(n)
assert m and not m["encendido"], "no se apago"

fallas = []
for lugar in (pos, (-2160, 0), (0, -1620)):
    pantallas.apagar(n)
    time.sleep(1)
    m = pantallas.encender(n, 2160, 1620, lugar)
    assert m and m["encendido"], "no volvio a encender"
    assert (m["ancho"], m["alto"]) == (2160, 1620)
    print("pedido", lugar, "quedo en", m["x"], m["y"])
    raiz = tk.Tk()
    raiz.overrideredirect(True)
    raiz.attributes("-topmost", True)
    raiz.geometry(f"{m['ancho']}x{m['alto']}+{m['x']}+{m['y']}")
    vistos = []
    raiz.bind("<Button-1>", lambda e: vistos.append((e.x_root, e.y_root)))
    raiz.update()
    e = entrada.Entrada(m, "tactil")

    def tocar():
        time.sleep(1.5)
        for tipo in (P.DEDO, P.LAPIZ):
            for fase in (P.BAJA, P.MUEVE, P.SUBE):
                e.recibir([toque(1, fase, .3, .7, tipo)])
                time.sleep(.05)
            time.sleep(1)
        e.modo = "raton"
        for fase in (P.BAJA, P.SUBE):
            e.recibir([toque(1, fase, .3, .7)])
            time.sleep(.05)
        time.sleep(1)
        raiz.after(0, raiz.quit)

    threading.Thread(target=tocar, daemon=True).start()
    raiz.mainloop()
    raiz.destroy()
    esperado = e._punto(toque(1, 0, .3, .7))
    e.cerrar()
    print("esperado", esperado, "recibidos (dedo, lapiz, raton):", vistos)
    if len(vistos) != 3 or any(abs(a - b) > 2 for t in vistos for a, b in zip(t, esperado)):
        fallas.append(lugar)
# 120 Hz y cursor aparte
m = pantallas.encender(n, 2160, 1620, pos, hz=120)
print("a 120:", m)
assert (m["ancho"], m["alto"], m["hz"]) == (2160, 1620, 120), m
import ctypes
import struct
import zlib
import base64
from segundo_monitor import cursor
mensajes = []
seg = cursor.Seguidor(m, mensajes.append)
raiz = tk.Tk()
raiz.overrideredirect(True)
raiz.attributes("-topmost", True)
raiz.geometry(f"900x600+{m['x'] + 200}+{m['y'] + 200}")
marcos = []
for i, c in enumerate(("arrow", "ibeam", "hand2", "crosshair")):
    f = tk.Frame(raiz, cursor=c, bg="gray")
    f.place(x=i * 225, y=0, width=225, height=600)
raiz.update()
seg.start()


def pasear():
    for i in range(4):
        ctypes.windll.user32.SetCursorPos(m["x"] + 200 + i * 225 + 100, m["y"] + 500)
        time.sleep(.1)
        ctypes.windll.user32.SetCursorPos(m["x"] + 200 + i * 225 + 110, m["y"] + 510)
        ctypes.windll.user32.mouse_event(1, 1, 0, 0, 0)  # como un raton de verdad: quita la supresion del toque
        ctypes.windll.user32.mouse_event(1, -1 & 0xFFFFFFFF, 0, 0, 0)
        time.sleep(.5)
        ci = cursor.CURSORINFO()
        ci.cbSize = ctypes.sizeof(ci)
        print("GetCursorInfo:", cursor.u.GetCursorInfo(ctypes.byref(ci)), ci.flags, ci.hCursor, ci.pt.x, ci.pt.y,
              "raton presente:", ctypes.windll.user32.GetSystemMetrics(19))
    ctypes.windll.user32.SetCursorPos(400, 400)  # pantalla principal
    time.sleep(.3)
    raiz.after(0, raiz.quit)


threading.Thread(target=pasear, daemon=True).start()
raiz.mainloop()
seg.cerrar()
raiz.destroy()
formas = [d[5:] for d in mensajes if d[0] == P.FORMA]
pos_ = [struct.unpack(">Bff", d[5:]) for d in mensajes if d[0] == P.CURSOR]
print(len(formas), "formas;", len(pos_), "posiciones;", [struct.unpack(">HHHHf", f[:12]) for f in formas])
print("ultimas:", pos_[-3:])
assert len(formas) >= 4 and pos_[-1][0] == 0
assert any(abs(p[1] - 310 / 2160) < .002 and abs(p[2] - 510 / 1620) < .002 for p in pos_), pos_
# Los cursores sobre fondo mitad claro, mitad oscuro, para verlos.
celda = 64
filas = [bytearray(3 * celda * len(formas)) for _ in range(celda * 2)]
for k, f in enumerate(formas):
    w, h, *_ = struct.unpack(">HHHHf", f[:12])
    px = f[12:]
    for y in range(celda * 2):
        fondo = 240 if y < celda else 30
        for x in range(celda):
            a = (0, 0, 0, 0)
            if x < w and y % celda < h:
                j = ((y % celda) * w + x) * 4
                a = px[j:j + 4]
            o = (k * celda + x) * 3
            filas[y][o:o + 3] = bytes(min(255, a[2 - c] + fondo * (255 - a[3]) // 255) for c in range(3))
t = lambda n_, d: struct.pack(">I", len(d)) + n_ + d + struct.pack(">I", zlib.crc32(n_ + d))
png = b"\x89PNG\r\n\x1a\n" + t(b"IHDR", struct.pack(">IIBBBBB", celda * len(formas), celda * 2, 8, 2, 0, 0, 0)) + t(
    b"IDAT", zlib.compress(b"".join(b"\0" + bytes(f) for f in filas))) + t(b"IEND", b"")
b = base64.b64encode(png).decode()
for i in range(0, len(b), 3000):
    print("CURSORES", b[i:i + 3000])

# Reacomodar las pantallas con el iPad conectado, como en Configuracion de Windows
import socket
from segundo_monitor.motor import Motor, _Sesion
pantallas.encender(n, 2160, 1620, pos, hz=120)
principal = next(x for x in pantallas.listar() if x["principal"])
motor = Motor({})
a, b = socket.socketpair()
s = _Sesion(motor, a, ["cursor"])
m = pantallas.buscar(n)
motor.monitor = s.zona = m
s.entrada_para(m)
s.cursor_para(m)
threading.Thread(target=s._vigilar, daemon=True).start()
llegan = []


def recibir():
    try:
        while True:
            tipo, d = P.leer(b)
            if tipo == P.CURSOR:
                llegan.append(struct.unpack(">Bff", d))
    except Exception:
        pass


threading.Thread(target=recibir, daemon=True).start()


class CABEZA(ctypes.Structure):
    _fields_ = [("tipo", ctypes.c_int32), ("tamano", ctypes.c_uint32), ("adaptador", ctypes.c_int64), ("id", ctypes.c_uint32)]


def escalar(nombre, porcentaje):
    """Cambia la escala como lo hace Configuracion. No tiene API publica; solo se usa aqui, para probar."""
    u = ctypes.windll.user32
    ESCALAS = (100, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500)
    np, nm = ctypes.c_uint32(), ctypes.c_uint32()
    u.GetDisplayConfigBufferSizes(2, ctypes.byref(np), ctypes.byref(nm))
    rutas, modos = (ctypes.c_ubyte * (72 * np.value))(), (ctypes.c_ubyte * (64 * nm.value))()
    u.QueryDisplayConfig(2, ctypes.byref(np), rutas, ctypes.byref(nm), modos, None)
    for i in range(np.value):
        adaptador, ident = struct.unpack_from("<qI", bytes(rutas), 72 * i)
        pide = ctypes.create_string_buffer(struct.pack("<iIqI", 1, 84, adaptador, ident) + bytes(64), 84)
        u.DisplayConfigGetDeviceInfo(pide)
        if pide.raw[20:].decode("utf-16-le").split("\0")[0] != nombre:
            continue
        lee = ctypes.create_string_buffer(struct.pack("<iIqI", -3, 32, adaptador, ident) + bytes(12), 32)
        r1 = u.DisplayConfigGetDeviceInfo(lee)
        menor, actual, mayor = struct.unpack_from("<iii", lee.raw, 20)
        recomendada = -menor
        rel = max(menor, min(mayor, ESCALAS.index(porcentaje) - recomendada))
        pone = ctypes.create_string_buffer(struct.pack("<iIqIi", -4, 24, adaptador, ident, rel), 24)
        r2 = u.DisplayConfigSetDeviceInfo(pone)
        time.sleep(1.5)
        return ESCALAS[recomendada + rel], r1, r2


def ppp(m_):
    x_, y_ = ctypes.c_uint(), ctypes.c_uint()
    h = cursor.u.MonitorFromPoint(cursor.w.POINT(m_["x"] + 5, m_["y"] + 5), 2)
    ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(h), 0, ctypes.byref(x_), ctypes.byref(y_))
    return x_.value


for x, y, e1, e2 in ((-2160, 0, 100, 100), (-2160, 400, 100, 200), (0, principal["alto"], 100, 150), (principal["ancho"], -300, 125, 225),
                     (-2160, -200, 150, 100)):
    print("escalas:", escalar(principal["nombre"], e1), escalar(n, e2), "ppp:", ppp(pantallas.buscar(principal["nombre"])), ppp(pantallas.buscar(n)))
    dm = pantallas.DEVMODEW()
    dm.dmSize = ctypes.sizeof(dm)
    dm.dmFields, dm.x, dm.y = pantallas.DM_POSICION, x, y
    r = pantallas.user32.ChangeDisplaySettingsExW(n, ctypes.byref(dm), None, 0x1, None)
    time.sleep(1.5)
    real = pantallas.buscar(n)
    raiz = tk.Tk()
    raiz.overrideredirect(True)
    raiz.attributes("-topmost", True)
    raiz.geometry(f"{real['ancho']}x{real['alto']}+{real['x']}+{real['y']}")
    vistos = []
    raiz.bind("<Button-1>", lambda e: vistos.append((e.x_root, e.y_root)))
    raiz.update()

    def probar():
        time.sleep(1)
        for fase in (P.BAJA, P.MUEVE, P.SUBE):
            s.entrada.recibir([toque(1, fase, .6, .2, P.LAPIZ)])
            time.sleep(.05)
        time.sleep(1)
        ctypes.windll.user32.SetCursorPos(real["x"] + 540, real["y"] + 1215)
        ctypes.windll.user32.mouse_event(1, 1, 0, 0, 0)
        ctypes.windll.user32.mouse_event(1, -1 & 0xFFFFFFFF, 0, 0, 0)
        time.sleep(.5)
        raiz.after(0, raiz.quit)

    threading.Thread(target=probar, daemon=True).start()
    raiz.mainloop()
    raiz.destroy()
    debe = (real["x"] + round(.6 * 2160), real["y"] + round(.2 * 1620))
    print("reacomodo", (x, y), "codigo", r, "quedo", (real["x"], real["y"]), "puntero", llegan[-1:], "lapiz", vistos, "debe", debe)
    if llegan[-1][0] != 1 or abs(llegan[-1][1] - .25) > .002 or abs(llegan[-1][2] - .75) > .002:
        fallas.append(("puntero", x, y))
    if len(vistos) != 1 or any(abs(i - j) > 2 for i, j in zip(vistos[0], debe)):
        fallas.append(("lapiz", x, y))
    if motor.aj.get("posicion") != [real["x"], real["y"]]:
        fallas.append(("guardar", motor.aj))
s.fin.set()
s.cursor_para(None)
s.entrada.cerrar()
# Quedo encendido tras un apagon: al abrir el programa sin iPad debe apagarse solo
m = pantallas.encender(n, 2160, 1620, pos, hz=120)
assert m and m["encendido"]
motor = Motor({}, tcp=("127.0.0.1", 9))
motor.iniciar()
fin = time.monotonic() + 15
while pantallas.buscar(n)["encendido"] and time.monotonic() < fin:
    time.sleep(.3)
print("olvidado:", pantallas.buscar(n))
assert not pantallas.buscar(n)["encendido"]
motor.detener()
pantallas.apagar(n)
assert not fallas, f"toques desviados con el monitor en {fallas}"
