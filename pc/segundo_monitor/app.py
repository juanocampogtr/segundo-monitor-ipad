"""Ventana del programa y modo de consola."""
import argparse
import json
import logging
import logging.handlers
import os
import pathlib
import struct
import sys
import time

from . import __version__, diagnostico, pantallas, protocolo as P, retraso
from .motor import CALIDADES, Motor

CARPETA = pathlib.Path(os.environ.get("LOCALAPPDATA", pathlib.Path.home() / ".config")) / "SegundoMonitor"
AJUSTES = CARPETA / "ajustes.json"
BASICOS = {"monitor": None, "calidad": "Equilibrada", "dedo": "tactil", "apagar_virtual": True, "posicion": None, "hz120": True}

TEXTOS = {
    "sin_servicio": ("Falta el controlador de Apple", "Instala «Dispositivos Apple» desde Microsoft Store y vuelve a abrir este programa."),
    "sin_ipad": ("Conecta el iPad", "Usa el cable. Si el iPad pregunta, toca «Confiar»."),
    "sin_app": ("Abre la app en el iPad", "Abre «Segundo Monitor». Se conectará sola."),
    "sin_monitor": ("Falta el monitor virtual", "Pulsa «Preparar monitor virtual». Solo se hace una vez."),
    "conectado": ("Conectado", ""),
    "desconectado": ("Reconectando…", "Si tarda, abre la app en el iPad."),
    "error": ("No se pudo transmitir", ""),
}


def recurso(nombre):
    base = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parents[1]))
    return base / nombre


def ruta_ffmpeg():
    p = recurso("ffmpeg.exe")
    return str(p) if p.exists() else "ffmpeg"


def cargar():
    try:
        return {**BASICOS, **json.loads(AJUSTES.read_text("utf-8"))}
    except (OSError, ValueError):
        return dict(BASICOS)


def guardar(aj):
    CARPETA.mkdir(parents=True, exist_ok=True)
    AJUSTES.write_text(json.dumps(aj, ensure_ascii=False, indent=2), "utf-8")


def experimentos(motor, sesion):
    """Si hay un experimentos.json junto al programa, lo corre una vez y deja lo medido en el registro."""
    import threading
    ruta = pathlib.Path(sys.executable).parent / "experimentos.json"
    if not getattr(sys, "frozen", False) or not ruta.exists() or "modos" not in sesion.capacidades:
        return
    try:
        lista = json.loads(ruta.read_text("utf-8"))
        ruta.replace(ruta.with_name("experimentos-hecho.json"))
    except (OSError, ValueError) as e:
        logging.info("experimentos: %r", e)
        return

    def correr():
        sesion.fin.wait(4)
        try:
            retraso.experimentar(motor, diagnostico.comando(), diagnostico._lanzar_animacion, lista, logging.getLogger("segundo_monitor"))
        except Exception:
            logging.exception("experimentos")

    threading.Thread(target=correr, daemon=True).start()


def ventana(aj):
    import queue
    import tkinter as tk
    from tkinter import ttk

    cola = queue.SimpleQueue()

    def nuevo_motor():
        m = Motor(aj, ruta_ffmpeg(), al_cambiar=lambda *e: cola.put(e))
        m.al_conectar = lambda s: experimentos(m, s)
        return m

    motor = nuevo_motor()

    raiz = tk.Tk()
    raiz.title(f"Segundo Monitor {__version__}")
    raiz.resizable(False, False)
    if sys.platform == "win32" and recurso("icono.ico").exists():
        raiz.iconbitmap(default=str(recurso("icono.ico")))
    escala = raiz.winfo_fpixels("1i") / 96
    px = lambda n: round(n * escala)
    if "vista" in ttk.Style().theme_names():
        ttk.Style().theme_use("vista")
    marco = ttk.Frame(raiz, padding=px(24))
    marco.grid()
    marco.columnconfigure(1, minsize=px(270))

    titulo = ttk.Label(marco, text="Iniciando…", font=("Segoe UI Semibold", 17))
    titulo.grid(row=0, column=0, columnspan=2, sticky="w")
    detalle = ttk.Label(marco, font=("Segoe UI", 10), wraplength=px(400), justify="left")
    detalle.grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(4), px(20)))

    nombres, valores = [], []
    mon, cal, dedo = tk.StringVar(), tk.StringVar(value=aj["calidad"]), tk.StringVar()
    apagar = tk.BooleanVar(value=aj["apagar_virtual"])
    hz120 = tk.BooleanVar(value=aj["hz120"])
    DEDOS = {"Táctil (como una tableta)": "tactil", "Ratón (mejor para Blender)": "raton"}
    dedo.set(next(k for k, v in DEDOS.items() if v == aj["dedo"]))

    def fila(n, texto, variable, opciones):
        ttk.Label(marco, text=texto, font=("Segoe UI", 10)).grid(row=n, column=0, sticky="w", pady=px(5), padx=(0, px(16)))
        c = ttk.Combobox(marco, textvariable=variable, values=opciones, state="readonly", font=("Segoe UI", 10))
        c.grid(row=n, column=1, sticky="ew", pady=px(5))
        c.bind("<<ComboboxSelected>>", cambio)
        return c

    def cambio(_=None):
        if mon.get() in nombres:
            aj["monitor"] = valores[nombres.index(mon.get())]
        aj.update(calidad=cal.get(), dedo=DEDOS[dedo.get()], apagar_virtual=apagar.get(), hz120=hz120.get())
        guardar(aj)
        motor.aplicar_ajustes()
        marco.focus_set()

    def refrescar_monitores():
        nombres[:], valores[:] = ["Automático"], [None]
        for m in pantallas.listar():
            if m["virtual"]:
                texto = "Monitor virtual"
            else:
                texto = ("Pantalla principal (copia)" if m["principal"] else "Monitor") + f" · {m['ancho']} × {m['alto']}"
            if texto in nombres:
                texto += " · " + m["nombre"].strip("\\.")
            nombres.append(texto)
            valores.append(m["nombre"])
        cmon["values"] = nombres
        mon.set(nombres[valores.index(aj["monitor"])] if aj["monitor"] in valores else nombres[0])

    cmon = fila(2, "Mostrar", mon, [])
    cmon.configure(postcommand=refrescar_monitores)
    fila(3, "Calidad", cal, list(CALIDADES))
    fila(4, "Dedo", dedo, list(DEDOS))
    ttk.Checkbutton(marco, text="Apagar el monitor virtual cuando el iPad no esté", variable=apagar,
                    command=cambio).grid(row=5, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
    ttk.Checkbutton(marco, text="Menos retraso: 120 Hz y la gráfica a toda velocidad", variable=hz120,
                    command=cambio).grid(row=6, column=0, columnspan=2, sticky="w", pady=(px(4), px(16)))

    def preparar():
        import ctypes
        guion = recurso("preparar_monitor.ps1")
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "powershell.exe", f'-NoProfile -ExecutionPolicy Bypass -File "{guion}"', None, 1)

    def abrir_registro():
        os.startfile(CARPETA)

    botones = ttk.Frame(marco)
    botones.grid(row=7, column=0, columnspan=2, sticky="w")
    ttk.Button(botones, text="Preparar monitor virtual", command=preparar).pack(side="left", padx=(0, px(8)))
    ttk.Button(botones, text="Abrir registro", command=abrir_registro).pack(side="left")

    def diagnosticar(conectado=False):
        import threading
        v = tk.Toplevel(raiz)
        v.title("Retraso" if conectado else "Diagnóstico")
        texto = tk.Text(v, width=84, height=18, font=("Segoe UI", 10), wrap="word", padx=px(14), pady=px(12), relief="flat")
        texto.pack(fill="both", expand=True)
        copiar = ttk.Button(v, text="Copiar", state="disabled",
                            command=lambda: (raiz.clipboard_clear(), raiz.clipboard_append(texto.get("1.0", "end"))))
        copiar.pack(anchor="e", padx=px(14), pady=px(12))
        bdiag["state"] = bmed["state"] = "disabled"
        lineas = queue.SimpleQueue()

        def trabajo():
            if conectado:  # con el iPad conectado se mide el retraso real
                lineas.put("Midiendo unos 20 segundos. Deja libre la esquina superior izquierda del iPad…")
                try:
                    lineas.put(f"Segundo Monitor {__version__}\n" + motor.medir(diagnostico.comando()))
                except (ValueError, OSError) as e:
                    lineas.put(f"No se pudo medir. {e}")
                lineas.put(None)
                return
            motor.detener()
            try:
                diagnostico.correr(ruta_ffmpeg(), lineas.put)
            except Exception as e:
                lineas.put(f"ERROR: {e!r}")
            lineas.put(None)

        def leer():
            nonlocal motor
            while not lineas.empty():
                t = lineas.get()
                if t is None:
                    if not conectado:
                        motor = nuevo_motor()
                        motor.iniciar()
                    bdiag["state"] = bmed["state"] = "normal"
                    if v.winfo_exists():
                        copiar["state"] = "normal"
                    return
                if v.winfo_exists():
                    texto.insert("end", t + "\n")
            raiz.after(200, leer)

        threading.Thread(target=trabajo, daemon=True).start()
        leer()

    bdiag = ttk.Button(botones, text="Diagnóstico", command=diagnosticar)
    bdiag.pack(side="left", padx=(0, px(8)), before=botones.winfo_children()[1])
    bmed = ttk.Button(botones, text="Medir retraso", command=lambda: diagnosticar(True))
    bmed.pack(side="left", padx=(0, px(8)), before=bdiag)
    refrescar_monitores()
    estado = ["", ""]
    lugar = [aj["posicion"]]

    def tic():
        if aj["posicion"] != lugar[0]:  # se guarda ya, por si el PC se apaga sin cerrar el programa
            lugar[0] = aj["posicion"]
            guardar(aj)
        if raiz.state() == "normal" and raiz.winfo_width() < marco.winfo_reqwidth() * 0.9:
            raiz.geometry("")  # Windows a veces la deja reducida a la barra de titulo al cambiar los monitores
        while not cola.empty():
            estado[:] = cola.get()
            t, d = TEXTOS.get(estado[0], (estado[0], ""))
            titulo["text"], detalle["text"] = t, d or estado[1]
        if estado[0] == "conectado":
            s = motor.stats
            quieta = "  (imagen quieta)" if time.monotonic() - s["ultimo"] > 1.5 else ""
            hasta = f"{s['vista']} ms hasta la pantalla" if s["vista"] else f"{s['ms']} ms por el cable"
            detalle["text"] = f"{estado[1]}  ·  {s['fps']} fps{quieta}  ·  {hasta}  ·  {s['metodo']}"
        raiz.after(300, tic)

    def cerrar():
        raiz.withdraw()
        raiz.update()
        motor.detener()
        guardar(aj)
        raiz.destroy()

    raiz.protocol("WM_DELETE_WINDOW", cerrar)
    raiz.protocol("WM_SAVE_YOURSELF", lambda: (motor.detener(), guardar(aj)))  # Windows se esta apagando
    motor.iniciar()
    tic()
    raiz.mainloop()


def plena_velocidad():
    """Windows 11 frena los programas que no estan al frente; este trabaja justo cuando usas otra cosa."""
    if sys.platform != "win32":
        return
    import ctypes
    estado = (ctypes.c_uint32 * 3)(1, 0x1 | 0x4, 0)  # velocidad y precision del reloj
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.SetProcessInformation(ctypes.c_void_p(k.GetCurrentProcess()), 4, ctypes.byref(estado), 12)
    k.SetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess()), 0x8000)  # por encima de lo normal


def unica():
    """Evita dos copias abiertas a la vez."""
    if sys.platform != "win32":
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    unica.manija = k.CreateMutexW(None, False, "SegundoMonitorIPad")
    if ctypes.get_last_error() == 183:
        ctypes.windll.user32.MessageBoxW(None, "Segundo Monitor ya está abierto.", "Segundo Monitor", 0x40)
        return False
    return True


def main():
    p = argparse.ArgumentParser(description=f"Segundo Monitor {__version__}")
    p.add_argument("--consola", action="store_true", help="sin ventana")
    p.add_argument("--listar", action="store_true", help="muestra los monitores y termina")
    p.add_argument("--animar", help=argparse.SUPPRESS)
    p.add_argument("--parpadear", help=argparse.SUPPRESS)
    p.add_argument("--luz", help=argparse.SUPPRESS)
    p.add_argument("--apagar", action="store_true", help="apaga el monitor virtual y termina")
    p.add_argument("--modos", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--diagnostico", action="store_true", help="prueba cable, monitor y captura")
    p.add_argument("--tcp", help="equipo:puerto en vez del cable (desarrollo)")
    p.add_argument("--prueba", nargs="?", const=True, default=False, help="envia una imagen de prueba o un archivo de video")
    p.add_argument("--segundos", type=float, default=0, help="termina solo despues de este tiempo")
    a = p.parse_args()

    CARPETA.mkdir(parents=True, exist_ok=True)
    manejadores = [logging.handlers.RotatingFileHandler(CARPETA / "registro.txt", maxBytes=500_000, backupCount=1, encoding="utf-8")]
    if sys.stderr:
        manejadores.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG, handlers=manejadores, format="%(asctime)s %(levelname)s %(message)s")
    pantallas.activar_dpi()
    aj = cargar()
    plena_velocidad()
    if a.apagar:
        n = pantallas.apagar_olvidados(8)
        logging.info("al iniciar sesion: monitor virtual apagado %s veces", n)
        return
    if a.listar:
        print(json.dumps(pantallas.listar(), indent=2, ensure_ascii=False))
        return 0
    if a.animar:
        diagnostico.animar(*map(int, a.animar.split(",")))
        return 0
    if a.parpadear:
        retraso.parpadear(*map(int, a.parpadear.split(",")))
        return 0
    if a.diagnostico:
        print(diagnostico.correr(ruta_ffmpeg()))
        return 0
    if not (a.consola or a.prueba or a.tcp):
        if unica():
            ventana(aj)
        return 0
    tcp = None
    if a.tcp:
        equipo, puerto = a.tcp.rsplit(":", 1)
        tcp = equipo, int(puerto)
    motor = Motor(aj, ruta_ffmpeg(), tcp=tcp, prueba=a.prueba)
    motor.iniciar()
    fin = time.monotonic() + a.segundos if a.segundos else float("inf")
    maximo, vueltas = 0, 0
    try:
        while time.monotonic() < fin:
            time.sleep(1)
            if a.modos and motor.sesion and "modos" in motor.sesion.capacidades:  # recorre todas las formas de mostrar
                tipo, girada = vueltas // 4 % 5, vueltas // 20 % 2
                if vueltas % 4 == 0:
                    motor.sesion.detalles.clear()
                    motor.sesion.enviar(P.empacar_modo(tipo, 8, 3, P.DETALLAR | girada))
                elif vueltas % 4 == 3:
                    logging.info("modo %s girada %s: %s cuadros", tipo, girada, len(motor.sesion.detalles))
                vueltas += 1
            maximo = max(maximo, motor.stats["fps"])
            if a.luz and motor.sesion:
                motor.sesion.enviar(P.empacar(P.MEDIR, struct.pack(">Bff", 1, *map(float, a.luz.split(",")))))
                if motor.sesion.luces:
                    motor.stats["luces"] = max(len(motor.sesion.luces), motor.stats.get("luces", 0))
                if motor.sesion.pasos:
                    motor.stats["pasos"] = retraso.resumen_pasos(list(motor.sesion.pasos))
                logging.info("medidas %s", motor.stats)
    except (KeyboardInterrupt, OSError):
        pass
    motor.detener()
    print(json.dumps({"fps_max": maximo, "toques": motor.toques_recibidos, **motor.stats}, ensure_ascii=False))
    return 0
