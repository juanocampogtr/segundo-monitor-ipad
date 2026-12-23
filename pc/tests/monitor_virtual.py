"""Se corre en Windows con el controlador virtual instalado."""
import json
import pathlib
import sys
import threading
import time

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
    import tkinter as tk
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
pantallas.apagar(n)
assert not fallas, f"toques desviados con el monitor en {fallas}"
