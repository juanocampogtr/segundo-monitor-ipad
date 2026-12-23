"""Comprueba el cable, el monitor virtual y cada forma de captura, sin necesitar la app del iPad."""
import platform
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
        m = pantallas.encender(virtual["nombre"], 2160, 1620)
        anotar(f"  Resolución: {m['ancho']} × {m['alto']} a {m['hz']} Hz" if m else "  ERROR: no se pudo encender.")
    m = m or next((x for x in lista if x["principal"]), None)
    try:
        if m:
            fab = {captura.NVIDIA: "NVIDIA", captura.AMD: "AMD", captura.INTEL: "Intel"}.get(m["fabricante"], m["fabricante"])
            anotar(f"Captura de {m['nombre']} (gráfica: {fab}):")
            for nombre, args in captura.opciones(m, 40, 60):
                n, ini, primero = 0, time.monotonic(), None
                try:
                    with captura.Captura(ffmpeg, args, log) as c:
                        for tipo, _, _ in c:
                            if tipo == "cuadro":
                                primero = primero or time.monotonic()
                                n += 1
                                if time.monotonic() - primero > 3:
                                    break
                    anotar(f"  {nombre}: BIEN, {n / (time.monotonic() - primero):.0f} fps, arranca en {primero - ini:.1f} s")
                except captura.ErrorCaptura:
                    anotar(f"  {nombre}: no disponible")
    finally:
        if virtual and not estaba:
            pantallas.apagar(virtual["nombre"])
    anotar("Fin del diagnóstico.")
    return "\n".join(lineas)
