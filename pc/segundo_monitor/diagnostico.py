"""Comprueba el cable, el monitor virtual y cada forma de captura, sin necesitar la app del iPad."""
import pathlib
import platform
import subprocess
import sys
import time

from . import __version__, captura, pantallas, protocolo as P, usbmux
from .motor import log


def _cable():
    try:
        ids = usbmux.dispositivos()
    except usbmux.SinServicio:
        return "FALTA: no está el controlador de Apple. Instala «Dispositivos Apple» desde Microsoft Store."
    if not ids:
        return "FALTA: el controlador de Apple funciona, pero no ve ningún iPad por cable."
    for i in ids:
        try:
            usbmux.conectar(i, P.PUERTO).close()
            return "BIEN: iPad conectado y app abierta."
        except usbmux.SinApp:
            pass
    return "BIEN: iPad detectado por cable. La app del iPad aún no está abierta o instalada."


def animar(x, y, ancho, alto, rafagas=0):
    """Ventana con movimiento continuo sobre el monitor, para medir en condiciones reales."""
    import tkinter as tk
    raiz = tk.Tk()
    raiz.overrideredirect(True)
    raiz.attributes("-topmost", True)
    raiz.geometry(f"{ancho}x{alto}+{x}+{y}")
    c = tk.Canvas(raiz, bg="#20262d", highlightthickness=0)
    c.pack(fill="both", expand=True)
    c.create_text(ancho // 2, 60, text="Midiendo la fluidez…", fill="white", font=("Segoe UI", 28))
    barras = [c.create_rectangle(0, 0, 0, 0, fill=f, outline="") for f in ("#f2b705", "#4db6e2", "#e2574d")]
    ini = time.perf_counter()

    def paso():
        t = time.perf_counter() - ini
        if rafagas and t % 1 > 0.3:  # se mueve 0,3 s y descansa 0,7: para ver como arranca
            return raiz.after(1, paso)
        for i, b in enumerate(barras):
            px = int((t * (500 + 250 * i)) % ancho)
            c.coords(b, px, 150 + i * 200, px + 160, 310 + i * 200)
        raiz.after(1, paso)

    raiz.after(60000, raiz.destroy)
    paso()
    raiz.mainloop()


def comando():
    """Como volver a abrir este mismo programa."""
    return [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(pathlib.Path(sys.argv[0]).resolve())]


def _lanzar_animacion(m, rafagas=0):
    base = comando()
    zona = f"{m['x'] + 100},{m['y'] + 100},{min(1600, m['ancho'] - 200)},{min(900, m['alto'] - 200)}"
    return subprocess.Popen([*base, f"--animar={zona},{int(bool(rafagas))}"])


def correr(ffmpeg, avisar=lambda t: None):
    lineas = [f"Segundo Monitor {__version__} en {platform.platform()}"]

    def anotar(t):
        lineas.append(t)
        log.info("diagnostico: %s", t)
        avisar(t)

    try:
        anotar("Cable: " + _cable())
    except Exception as e:
        anotar(f"Cable: ERROR {e!r}")
    lista = pantallas.listar()
    virtual = next((m for m in lista if m["virtual"]), None)
    anotar("Monitor virtual: " + ("BIEN: instalado." if virtual else "FALTA: pulsa «Preparar monitor virtual»."))
    estaba = bool(virtual and virtual["encendido"])
    m = None
    if virtual:
        m = pantallas.encender(virtual["nombre"], 2160, 1620, hz=120)
        anotar(f"  Resolución: {m['ancho']} × {m['alto']} a {m['hz']} Hz" if m else "  ERROR: no se pudo encender.")
    m = m or next((x for x in lista if x["principal"]), None)
    animacion = None
    try:
        if m:
            fab = {captura.NVIDIA: "NVIDIA", captura.AMD: "AMD", captura.INTEL: "Intel"}.get(m["fabricante"], m["fabricante"])
            anotar(f"Captura de {m['nombre']} (gráfica: {fab}):")
            animacion = _lanzar_animacion(m)
            time.sleep(2)
            for nombre, args in captura.opciones(m, 40, 60, True):
                llegadas, pesos, esperas, ini = [], [], [], time.monotonic()
                try:
                    with captura.abrir(ffmpeg, nombre, args, log) as c:
                        for tipo, _, datos, hora in c:
                            if c.orden and tipo == "cuadro":
                                c.orden(b"+")
                            if tipo == "cuadro":
                                if hora:
                                    esperas.append((time.perf_counter() - hora) * 1000)
                                llegadas.append(time.perf_counter())
                                pesos.append(len(datos))
                                if len(llegadas) == 1:
                                    arranque = time.monotonic() - ini
                                if llegadas[-1] - llegadas[0] > 4 or time.monotonic() - ini > 12:
                                    break
                    saltos = sorted((q - p) * 1000 for p, q in zip(llegadas[10:], llegadas[11:]))
                    if len(saltos) < 20:
                        anotar(f"  {nombre}: funciona, pero llegaron muy pocos cuadros ({len(llegadas)})")
                        continue
                    anotar(f"  {nombre}: {1000 * len(saltos) / sum(saltos):.0f} fps, entre cuadros {saltos[len(saltos) // 2]:.1f} ms "
                           f"(los peores {saltos[int(len(saltos) * .95)]:.1f}), {sum(pesos) // len(pesos) // 1000} KB por cuadro, "
                           f"arranca en {arranque:.1f} s"
                           + (f"; de Windows a comprimido: {sorted(esperas)[len(esperas) // 2]:.1f} ms" if esperas else ""))
                except captura.ErrorCaptura:
                    motivo = next((u for u in c.ultimas if "rror" in u or "nvalid" in u or "upport" in u), "")
                    anotar(f"  {nombre}: no disponible. {motivo[:160]}")
    finally:
        if animacion:
            animacion.kill()
        if virtual and not estaba:
            pantallas.apagar(virtual["nombre"])
    anotar("Fin del diagnóstico.")
    return "\n".join(lineas)
