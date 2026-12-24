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


def medir_ms(sesion, monitor, comando, veces=60):
    """Retraso total de cada cambio, en ms, o lanza ValueError."""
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
    return d


def medir(sesion, monitor, comando, veces=60):
    """Texto con el resultado, o lanza ValueError."""
    d = medir_ms(sesion, monitor, comando, veces)
    r = (f"Retraso total: {statistics.median(d):.0f} ms (el 95 % por debajo de {percentil(d, .95):.0f}; "
         f"mínimo {min(d):.0f}), con {len(d)} mediciones")
    return r + "\n" + resumen_pasos(list(sesion.pasos))


PASOS = ("Windows la entrega", "comprimir", "salir del PC", "cable", "descomprimir", "esperar la pantalla del iPad")


def medianas(pasos):
    """Mediana de cada paso en ms; None si no se pudo medir."""
    return [statistics.median(v) if (v := [x for x in col if x is not None]) else None for col in zip(*pasos)]


def resumen_pasos(pasos):
    if not pasos:
        return ""
    partes = [f"{n} {m:.1f} ms" for n, m in zip(PASOS, medianas(pasos)) if m is not None]
    return "  De eso: " + ", ".join(partes) + ". El resto es Windows dibujando."


def experimentar(motor, comando, lanzar_animacion, lista, registro):
    """Prueba en el iPad real varias formas de mostrar la imagen y anota lo medido en el registro."""
    animacion = rafagas = None
    try:
        for n, e in enumerate(lista):
            s = motor.sesion
            if not s or s.fin.is_set():
                return registro.info("experimento: se corto la conexion")
            antes = (motor.aj.get("extras"), motor.aj.get("hz"))
            motor.aj["extras"], motor.aj["hz"] = e.get("extras"), e.get("hz")
            if antes != (motor.aj["extras"], motor.aj["hz"]):
                motor.aplicar_ajustes()
                s.fin.wait(4)
            banderas = motor.modo["banderas"] & P.FIJO | P.DETALLAR * bool(e.get("detalle", 1)) | P.GIRADA * bool(e.get("girada")) | P.AZAR * bool(e.get("azar")) | P.FIJO * bool(e.get("fijo"))
            s.enviar(P.empacar_modo(e.get("tipo", motor.modo["tipo"]), e.get("margen", motor.modo["margen"]), e.get("lienzos", 3), banderas))
            r = dict(n=n, **e)
            if e.get("segundos"):
                if animacion and rafagas != e.get("rafagas"):
                    animacion.kill()
                    animacion = None
                if not animacion or animacion.poll() is not None:
                    rafagas = e.get("rafagas")
                    animacion = lanzar_animacion(motor.monitor, rafagas)
                    s.fin.wait(2.5)
                s.fin.wait(1)
                s.pasos.clear()
                s.detalles.clear()
                s.fin.wait(e["segundos"])
            else:
                if animacion:
                    animacion.kill()
                    animacion = None
                s.fin.wait(1.5)
                s.detalles.clear()
                try:
                    d = medir_ms(s, motor.monitor, comando, e.get("veces", 24))
                    r["total"] = [round(statistics.median(d), 1), round(min(d), 1), round(percentil(d, .95), 1), len(d)]
                except ValueError as x:
                    r["total"] = str(x)
            pasos, detalles = list(s.pasos), list(s.detalles)
            r["hz_real"] = (motor.monitor or {}).get("hz")
            r["pasos"] = [m if m is None else round(m, 1) for m in medianas(pasos)] if pasos else []
            r["cuadros"] = len(pasos)
            # margen, grafica, visto y previsto respecto al limite, y limite desde el primero, en decimas de ms
            cero = detalles[0][3] if detalles else 0
            r["detalle"] = [[round((x - y) * 1e4) for x, y in ((li, di), (gp, di), (vi, li), (me, li), (li, cero))]
                            for _, di, gp, li, me, vi in detalles[-e.get("muestras", 150):]]
            registro.info("experimento %s", json.dumps(r, ensure_ascii=False, separators=(",", ":")))
    finally:
        if animacion:
            animacion.kill()
        motor.aj.pop("extras", None)
        motor.aj.pop("hz", None)
        motor.aplicar_ajustes()
        if motor.sesion:
            motor.sesion.enviar(P.empacar_modo(**motor.modo))
        registro.info("experimentos terminados")
