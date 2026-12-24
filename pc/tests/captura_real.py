"""Se corre en Windows: captura el escritorio de verdad y prueba el toque inyectado."""
import ctypes
import json
import logging
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from segundo_monitor import captura, entrada, pantallas, protocolo as P
from segundo_monitor.motor import Motor
from test_todo import IPad, hasta, toque

logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(message)s")
pantallas.activar_dpi()
lista = pantallas.listar()
print(json.dumps(lista, indent=1))
assert lista, "no se encontro ningun monitor"
m = next(x for x in lista if x["encendido"])

print("tamanos:", ctypes.sizeof(entrada.POINTER_INFO), ctypes.sizeof(entrada.POINTER_TYPE_INFO))
assert ctypes.sizeof(entrada.POINTER_INFO) == 96 and ctypes.sizeof(entrada.POINTER_TYPE_INFO) == 152

for nombre, args in captura.opciones(m, 20, 30):
    ini, n = time.time(), 0
    try:
        with captura.abrir("ffmpeg", nombre, args) as c:
            for tipo, clave, datos, _ in c:
                n += tipo == "cuadro"
                if n == 30:
                    break
        print(f"OK     {nombre}: 30 cuadros en {time.time() - ini:.1f} s")
    except captura.ErrorCaptura:
        print(f"no va  {nombre}: {list(c.ultimas)[-2:]}")

# La captura propia, sin comprimir porque aqui no hay NVIDIA: debe despertar con cada imagen nueva.
import subprocess
animacion = subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve().parents[1] / "main.py"), f"--animar={m['x']},{m['y']},600,500"])
time.sleep(3)
try:
    with captura.CapturaPropia([m["nombre"], "0", "0"]) as c:
        freno = __import__("threading").Timer(15, c.p.kill)
        freno.start()
        edades, t0 = [], time.perf_counter()
        for tipo, clave, datos, hora in c:
            if hora:
                edades.append((time.perf_counter() - hora) * 1000)
            c.orden(b"+")
            if len(edades) >= 60:
                break
        freno.cancel()
    print(f"OK     captura propia: 60 cuadros en {time.perf_counter() - t0:.1f} s; de Windows al programa {sorted(edades)[30]:.2f} ms")
    propia_ok = True
except captura.ErrorCaptura:
    print("no va  captura propia:", list(c.ultimas))
animacion.kill()

for clase, tipo in ((entrada.PT_TOUCH, P.DEDO), (entrada.PT_PEN, P.LAPIZ)):
    e = entrada.Entrada(m, "tactil")
    e.s.mover(5, 5)
    err = [e.s.inyectar(clase, [e._info(clase, toque(1, f, .6, .5, tipo))]) for f in (P.BAJA, P.MUEVE, P.SUBE)]
    time.sleep(.3)
    p = entrada.PUNTO()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    print("toque" if tipo == P.DEDO else "lapiz", "errores:", err, "cursor:", p.x, p.y, "esperado:", e._punto(toque(1, 0, .6, .5)))
    e.cerrar()

ip = IPad()
ip.start()
motor = Motor({"monitor": m["nombre"], "calidad": "Fluida"}, tcp=("127.0.0.1", ip.puerto))
motor.iniciar()
ok = hasta(lambda: len(ip.cuadros) > 60, 60)
print("sesion:", len(ip.cuadros), motor.stats)
motor.detener()
assert ok, "no llego video del escritorio"
