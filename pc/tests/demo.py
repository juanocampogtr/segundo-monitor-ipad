"""Se corre en Windows: graba exactamente el video que recibiria el iPad, con toques y lapiz reales."""
import ctypes
import logging
import math
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import time

AQUI = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(AQUI.parent), str(AQUI)]
from segundo_monitor import pantallas, protocolo as P
from segundo_monitor.motor import Motor
from test_todo import IPad, hasta, toque

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
pantallas.activar_dpi()


class Grabador(IPad):
    def _atender(self, s):
        P.leer(s)
        s.sendall(P.empacar_json(P.HOLA_IPAD, {"version": 1, "ancho": 2160, "alto": 1620}))
        while True:
            t, d = P.leer(s)
            if t == P.CONFIG:
                self.config.append(d)
            elif t == P.CUADRO:
                self.cuadros.append((time.time(), d[5:]))
                s.sendall(P.empacar(P.RECIBIDO, d[:4]))


ip = Grabador()
ip.start()
motor = Motor({"apagar_virtual": False, "calidad": "Fluida"}, tcp=("127.0.0.1", ip.puerto))
motor.iniciar()
assert hasta(lambda: len(ip.cuadros) > 5, 40), motor.estado
m = next(x for x in pantallas.listar() if x["virtual"])
edge = pathlib.Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
nav = subprocess.Popen([str(edge), f"--app={(AQUI / 'demo.html').as_uri()}", f"--user-data-dir={tempfile.mkdtemp()}",
                        "--no-first-run", "--force-device-scale-factor=2", f"--window-position={m['x'] // 2 + 40},{40}",
                        "--window-size=1000,700"])
u = ctypes.windll.user32


def buscar():
    hallado = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def f(h, _):
        b = ctypes.create_unicode_buffer(200)
        u.GetWindowTextW(ctypes.c_void_p(h), b, 200)
        if u.IsWindowVisible(ctypes.c_void_p(h)) and b.value.lower().startswith("demo"):
            hallado.append((h, b.value))
        return True

    u.EnumWindows(f, None)
    return hallado[0] if hallado else (None, "")


assert hasta(lambda: buscar()[0], 30), "Edge no abrio"
h = ctypes.c_void_p(buscar()[0])
u.SetWindowPos(h, ctypes.c_void_p(-1), m["x"] + 60, m["y"] + 60, 2040, 1420, 0x40)
time.sleep(4)
inicio = len(ip.cuadros)


def mandar(*ts):
    ip.sock.sendall(P.empacar(P.TOQUES, P.empacar_toques(list(ts))))
    time.sleep(1 / 60)


time.sleep(1)
for vuelta in range(2):  # desplazar con dos dedos
    mandar(toque(1, P.BAJA, .15, .75), toque(2, P.BAJA, .22, .75))
    for i in range(45):
        y = .75 - .5 * (i / 44)
        mandar(toque(1, P.MUEVE, .15, y), toque(2, P.MUEVE, .22, y))
    mandar(toque(1, P.SUBE, .15, .25), toque(2, P.SUBE, .22, .25))
    time.sleep(.8)
print("tras desplazar:", buscar()[1])
for k in range(3):  # tres trazos con presion variable
    for i in range(100):
        a = i / 99
        x, y = .45 + .46 * a, .35 + .2 * k + .07 * math.sin(a * 12.6)
        mandar(toque(3, P.BAJA if i == 0 else P.MUEVE, x, y, P.LAPIZ, .05 + .9 * math.sin(a * math.pi) ** 2))
    mandar(toque(3, P.SUBE, x, y, P.LAPIZ, 0))
    time.sleep(.3)
time.sleep(1.5)
titulo = buscar()[1]
print("al final:", titulo, motor.stats)
fin = len(ip.cuadros)
motor.detener()
nav.kill()

avcc, i, juegos = ip.config[-1], 5, b""
for mascara in (0x1F, 0xFF):
    n = avcc[i] & mascara
    i += 1
    for _ in range(n):
        k = struct.unpack(">H", avcc[i:i + 2])[0]
        juegos += b"\0\0\0\1" + avcc[i + 2:i + 2 + k]
        i += 2 + k
salida = bytearray(juegos)
for _, c in ip.cuadros:
    j = 0
    while j < len(c):
        k = struct.unpack(">I", c[j:j + 4])[0]
        salida += b"\0\0\0\1" + c[j + 4:j + 4 + k]
        j += 4 + k
pathlib.Path("demo.h264").write_bytes(salida)
dur = ip.cuadros[fin - 1][0] - ip.cuadros[inicio][0]
fps = (fin - inicio) / dur
print(f"{fin - inicio} cuadros en {dur:.1f} s = {fps:.1f} fps")
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", f"{fps:.3f}", "-i", "demo.h264",
                "-vf", f"trim=start_frame={inicio},setpts=PTS-STARTPTS,scale=1440:-2", "-c:v", "libx264", "-crf", "24",
                "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "demo.mp4"], check=True)
_, tipo, presion, corrido = titulo.split()
assert tipo == "pen" and float(presion) > .8, "el lapiz no llego con presion"
assert int(corrido) > 200, "no se desplazo con dos dedos"
