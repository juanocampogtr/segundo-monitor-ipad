"""Mide el retraso real: desde que un programa dibuja en Windows hasta que sale en la pantalla del iPad."""
import json
import random
import statistics
import struct
import subprocess
import sys
import threading
import time

from . import protocolo as P

LADO = 260


class Reloj:
    """Diferencia entre el reloj del iPad y el del PC. La ida y vuelta mas corta es la mas exacta."""

    def __init__(self):
        self.muestras = []

    def eco(self, enviado, hora_ipad):
        ahora = time.perf_counter()
        self.muestras = [m for m in self.muestras if ahora - m[2] < 60][-200:]
        self.muestras.append((ahora - enviado, hora_ipad - (enviado + ahora) / 2, ahora))

    @property
    def listo(self):
        return len(self.muestras) >= 5

    def a_pc(self, hora_ipad):
        return hora_ipad - min(self.muestras)[1]


def percentil(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(len(v) * p))]


def parpadear(x, y, veces):
    """Proceso aparte: un cuadro que cambia de blanco a negro y anuncia la hora exacta de cada cambio."""
    import tkinter as tk
    raiz = tk.Tk()
    raiz.overrideredirect(True)
    raiz.attributes("-topmost", True)
    raiz.geometry(f"{LADO}x{LADO}+{x}+{y}")
    raiz.configure(bg="black")
    raiz.update()
    n = 0

    def cambiar():
        nonlocal n
        n += 1
        claro = n % 2
        raiz.configure(bg="white" if claro else "black")
        raiz.update_idletasks()
        print(json.dumps([time.perf_counter(), claro]), flush=True)
        if n >= veces:
            raiz.after(400, raiz.destroy)
        else:
            raiz.after(random.randint(220, 300), cambiar)

    raiz.after(1200, cambiar)
    raiz.mainloop()


def emparejar(cambios, llegadas):
    """Retraso en ms de cada cambio: la primera llegada con esa luz, antes de 210 ms."""
    salida = []
    for t, claro in cambios:
        d = [(h - t) * 1000 for h, c in llegadas if c == claro and 0 < h - t < 0.21]
        if d:
            salida.append(min(d))
    return salida


def medir(sesion, monitor, comando, veces=60):
    """Texto con el resultado, o lanza ValueError."""
    if not sesion.reloj.listo:
        raise ValueError("Aún se están sincronizando los relojes; intenta en unos segundos.")
    x, y = monitor["x"] + 80, monitor["y"] + 80
    centro = ((80 + LADO / 2) / monitor["ancho"], (80 + LADO / 2) / monitor["alto"])
    sesion.luces.clear()
    sesion.pasos.clear()
    sesion.enviar(P.empacar(P.MEDIR, struct.pack(">Bff", 1, *centro)))
    cambios = []
    p = subprocess.Popen([*comando, f"--parpadear={x},{y},{veces}"], stdout=subprocess.PIPE,
                         creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    guardia = threading.Timer(40, p.kill)
    guardia.start()
    try:
        for linea in p.stdout:
            t, claro = json.loads(linea)
            cambios.append((t, claro))
        p.wait()
        time.sleep(0.3)
    finally:
        guardia.cancel()
        sesion.enviar(P.empacar(P.MEDIR, struct.pack(">Bff", 0, 0, 0)))
    llegadas = [(sesion.reloj.a_pc(h), c) for h, c in list(sesion.luces)]
    d = emparejar(cambios, llegadas)
    if len(d) < veces // 3:
        raise ValueError(f"Solo llegaron {len(d)} de {len(cambios)} cambios. Deja libre la esquina superior izquierda del iPad.")
    r = (f"Retraso total: {statistics.median(d):.0f} ms (el 95 % por debajo de {percentil(d, .95):.0f}; "
         f"mínimo {min(d):.0f}), con {len(d)} mediciones")
    return r + "\n" + resumen_pasos(list(sesion.pasos))


def resumen_pasos(pasos):
    if not pasos:
        return ""
    q, c, k, v = ([x for x in col if x is not None] for col in zip(*pasos))
    m = statistics.median
    antes = f"captura y compresión {m(q):.1f} ms, " if q else ""
    return (f"  De eso: {antes}cable {m(c):.1f} ms, descomprimir {m(k):.1f} ms, esperar la pantalla del iPad {m(v):.1f} ms. "
            f"El resto es Windows{'' if q else ', captura y compresión'}.")
