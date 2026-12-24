"""Captura y compresion. Primero con el programa propio (captura/captura.cpp) y, si no se puede, con ffmpeg."""
import collections
import pathlib
import struct
import subprocess
import sys
import threading

NVIDIA, AMD, INTEL = 0x10DE, 0x1002, 0x8086


PROPIA = "captura propia"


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


def ruta_propia():
    base = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parents[1]))
    return base / "captura.exe"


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


def opciones(monitor, mbps, fps, cursor_aparte=False, extras=()):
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
        if cursor_aparte and ruta_propia().exists():
            cq, tope = {20: (27, 45), 40: (23, 80)}.get(mbps, (19, 120))
            salida.insert(0, (PROPIA, [monitor["nombre"], str(tope), str(cq), *extras]))
        salida.insert(1 if salida[0][0] == PROPIA else 0, ("NVIDIA al instante", _nvidia_al_instante(monitor, mbps, fps, 4 if monitor.get("hz", 60) > 100 else 2, raton)))
    return salida


def opciones_prueba(ancho, alto, mbps, fps, archivo=None):
    if archivo:
        e = ["-re", "-stream_loop", "-1", "-i", archivo, "-vf", "format=yuv420p"]
    else:
        e = ["-re", "-f", "lavfi", "-i", f"testsrc2=size={ancho}x{alto}:rate={fps}", "-vf", "format=yuv420p"]
    return [("prueba", e + _codificador("libx264", mbps, fps))]


def abrir(ffmpeg, nombre, argumentos, registro=None):
    if nombre == PROPIA:
        return CapturaPropia(argumentos, registro)
    return Captura(ffmpeg, argumentos, registro)


class Captura:
    """Un proceso de ffmpeg. Usalo con `with` e iteralo: (tipo, clave, datos, hora)."""

    orden = None  # ffmpeg no recibe ordenes
    tomado = comprimido = 0  # horas del ultimo cuadro, si se saben

    def __init__(self, ffmpeg, argumentos, registro=None):
        self.ultimas = collections.deque(maxlen=12)
        self.registro = registro
        self.p = self._lanzar([ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin", *argumentos,
                               "-an", "-flags", "+low_delay", "-f", "flv", "-flvflags", "no_duration_filesize",
                               "-flush_packets", "1", "pipe:1"])
        self._hilo = threading.Thread(target=self._errores, daemon=True)
        self._hilo.start()

    @staticmethod
    def _lanzar(comando, **mas):
        banderas = 0
        if sys.platform == "win32":
            banderas = subprocess.CREATE_NO_WINDOW | subprocess.HIGH_PRIORITY_CLASS
        return subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=banderas, **mas)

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
        for tipo, clave, datos in LectorFLV(self.p.stdout):
            yield tipo, clave, datos, 0

    def cerrar(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()
        self._hilo.join(1)
        self.p.stdout.close()


class CapturaPropia(Captura):
    """captura.exe: manda un cuadro solo cuando hay lugar, y siempre el mas nuevo."""

    def __init__(self, argumentos, registro=None, cupos=2):
        self.ultimas, self.registro = collections.deque(maxlen=12), registro
        self.p = self._lanzar([str(ruta_propia()), *argumentos], stdin=subprocess.PIPE, bufsize=0)
        self._hilo = threading.Thread(target=self._errores, daemon=True)
        self._hilo.start()
        self.orden(b"+" * cupos)

    def orden(self, b):
        """b"+" = cabe un cuadro mas; b"K" = el siguiente completo; b"A" = hay actividad."""
        try:
            self.p.stdin.write(b)
        except (OSError, ValueError):
            pass

    def _leer(self, n):
        partes = bytearray()
        while len(partes) < n:
            b = self.p.stdout.read(n - len(partes))
            if not b:
                raise ErrorCaptura("la captura se detuvo")
            partes += b
        return bytes(partes)

    def __iter__(self):
        frecuencia = _frecuencia()
        while True:
            tipo, n = struct.unpack(">BI", self._leer(5))
            datos = self._leer(n)
            if tipo == 1:
                yield "config", True, datos, 0
            else:
                clave, hora, tomado, comprimido = struct.unpack_from(">Bqqq", datos)
                self.tomado, self.comprimido = tomado / frecuencia, comprimido / frecuencia
                yield "cuadro", bool(clave), datos[25:], hora / frecuencia


def _frecuencia():
    """Pulsos por segundo del reloj de Windows; time.perf_counter() usa el mismo."""
    if sys.platform != "win32":
        return 1e7
    import ctypes
    f = ctypes.c_int64()
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(f))
    return f.value
