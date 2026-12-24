"""Captura y compresion con ffmpeg. Todo ocurre en la GPU cuando es posible."""
import collections
import subprocess
import sys
import threading

NVIDIA, AMD, INTEL = 0x10DE, 0x1002, 0x8086


class ErrorCaptura(Exception):
    pass


class LectorFLV:
    """Separa el flujo FLV en (tipo, clave, datos). Cada cuadro trae su tamano,
    asi que se entrega en cuanto llega, sin esperar al siguiente."""

    def __init__(self, archivo):
        self.f = archivo
        if self._leer(3) != b"FLV":
            raise ErrorCaptura("ffmpeg no entrego video")
        self._leer(10)

    def _leer(self, n):
        b = self.f.read(n)
        if len(b) != n:
            raise ErrorCaptura("ffmpeg se detuvo")
        return b

    def __iter__(self):
        while True:
            cab = self._leer(11)
            datos = self._leer(int.from_bytes(cab[1:4], "big"))
            self._leer(4)
            if cab[0] != 9 or len(datos) < 5 or datos[0] & 0x0F != 7:
                continue
            if datos[1] == 0:
                yield "config", True, datos[5:]
            elif datos[1] == 1:
                yield "cuadro", datos[0] >> 4 == 1, datos[5:]


def _codificador(nombre, mbps, fps):
    tasa = ["-b:v", f"{mbps}M", "-maxrate", f"{mbps}M", "-bufsize", f"{max(1000, mbps * 1000 * 2 // fps)}k"]
    comun = ["-bf", "0", "-g", str(fps * 10)]
    if nombre == "h264_nvenc":
        return ["-c:v", nombre, "-preset", "p3", "-tune", "ull", "-rc", "cbr", "-delay", "0",
                "-zerolatency", "1", "-profile:v", "high", *tasa, *comun]
    if nombre == "h264_amf":
        return ["-c:v", nombre, "-usage", "ultralowlatency", "-quality", "balanced", "-rc", "cbr",
                "-profile:v", "high", *tasa, *comun]
    return ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", *tasa, *comun]


def _nvidia_al_instante(monitor, mbps, fps, veces, raton):
    """Entrega cada cuadro en cuanto Windows lo dibuja, en vez de despertarse a intervalos fijos
    (el reloj de Windows es impreciso y se saltaba cuadros). Con la imagen quieta no manda nada,
    asi que la calidad es constante y no depende de cuadros posteriores."""
    ritmo = fps * veces
    cq = {20: 27, 40: 23}.get(mbps, 19)
    # El codificador reparte por `ritmo`, no por los cuadros reales. 240M: lo que admite el nivel 5.2.
    tope = min(240, mbps * 2 * veces)
    return ["-init_hw_device", f"d3d11va=dx:{monitor['adaptador']}", "-filter_hw_device", "dx",
            "-filter_complex", f"ddagrab=output_idx={monitor['salida']}:framerate={ritmo}:draw_mouse={raton}:dup_frames=0",
            "-fps_mode", "passthrough", "-c:v", "h264_nvenc", "-preset", "p3", "-tune", "ull", "-delay", "0",
            "-zerolatency", "1", "-profile:v", "high", "-rc", "vbr", "-cq", str(cq), "-b:v", "0", "-maxrate", f"{tope}M",
            "-bufsize", f"{mbps * 2 * 1000 // fps}k", "-bf", "0", "-g", "1200",
            # NVENC anota el nivel segun `ritmo`; los cuadros reales son 60 y caben en 5.2, que el iPad decodifica.
            "-bsf:v", "h264_metadata=level=5.2"]


def opciones(monitor, mbps, fps, cursor_aparte=False):
    """Formas de capturar el monitor, de la mejor a la mas compatible: (nombre, argumentos)."""
    lista, raton = [], 0 if cursor_aparte else 1
    if monitor.get("salida") is not None:
        captura = (f"ddagrab=output_idx={monitor['salida']}:framerate={fps}:draw_mouse={raton}")
        base = ["-init_hw_device", f"d3d11va=dx:{monitor['adaptador']}", "-filter_hw_device", "dx"]
        bajada = captura + ",hwdownload,format=bgra"
        if monitor["fabricante"] == NVIDIA:
            lista.append(("NVIDIA directo", base + ["-filter_complex", captura], "h264_nvenc"))
        if monitor["fabricante"] == AMD:
            lista.append(("AMD directo", base + ["-filter_complex", captura], "h264_amf"))
        lista.append(("NVIDIA con copia", base + ["-filter_complex", bajada], "h264_nvenc"))
        lista.append(("procesador", base + ["-filter_complex", bajada + ",format=yuv420p"], "libx264"))
    gdi = ["-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", str(raton),
           "-offset_x", str(monitor["x"]), "-offset_y", str(monitor["y"]),
           "-video_size", f"{monitor['ancho']}x{monitor['alto']}", "-i", "desktop"]
    lista.append(("compatible con NVIDIA", gdi, "h264_nvenc"))
    lista.append(("compatible", gdi + ["-vf", "format=yuv420p"], "libx264"))
    salida = [(n, e + _codificador(c, mbps, fps)) for n, e, c in lista]
    if monitor.get("salida") is not None and monitor["fabricante"] == NVIDIA:
        # Medido en una RTX 4060: a 2x salen ~60-69 fps parejos (peor caso 17 ms). A 4x salian 135 fps
        # en un monitor de 60 Hz: cuadros repetidos que solo ocupaban el cable y el iPad.
        salida.insert(0, ("NVIDIA al instante", _nvidia_al_instante(monitor, mbps, fps, 4 if monitor.get("hz", 60) > 100 else 2, raton)))
    return salida


def opciones_prueba(ancho, alto, mbps, fps, archivo=None):
    if archivo:
        e = ["-re", "-stream_loop", "-1", "-i", archivo, "-vf", "format=yuv420p"]
    else:
        e = ["-re", "-f", "lavfi", "-i", f"testsrc2=size={ancho}x{alto}:rate={fps}", "-vf", "format=yuv420p"]
    return [("prueba", e + _codificador("libx264", mbps, fps))]


class Captura:
    """Un proceso de ffmpeg. Usalo con `with` e iteralo."""

    def __init__(self, ffmpeg, argumentos, registro=None):
        self.ultimas = collections.deque(maxlen=12)
        self.registro = registro
        banderas = 0
        if sys.platform == "win32":
            banderas = subprocess.CREATE_NO_WINDOW | subprocess.HIGH_PRIORITY_CLASS
        self.p = subprocess.Popen(
            [ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin", *argumentos,
             "-an", "-flags", "+low_delay", "-f", "flv", "-flvflags", "no_duration_filesize",
             "-flush_packets", "1", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=banderas,
        )
        self._hilo = threading.Thread(target=self._errores, daemon=True)
        self._hilo.start()

    def _errores(self):
        for linea in self.p.stderr:
            texto = linea.decode("utf-8", "replace").rstrip()
            self.ultimas.append(texto)
            if self.registro:
                self.registro.debug("ffmpeg: %s", texto)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cerrar()

    def __iter__(self):
        return iter(LectorFLV(self.p.stdout))

    def cerrar(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()
        self._hilo.join(1)
        self.p.stdout.close()
