"""Une cable, captura y entrada. Se reconecta solo hasta que lo detengas."""
import collections
import json
import logging
import socket
import statistics
import struct
import threading
import time

from . import __version__, captura, cursor, entrada, pantallas, protocolo as P, retraso, usbmux

log = logging.getLogger("segundo_monitor")
CALIDADES = {"Fluida": 20, "Equilibrada": 40, "Máxima": 80}
PANTALLA_CAMBIO = "887a0026"  # DXGI_ERROR_ACCESS_LOST
EN_VUELO = 3  # cuadros enviados sin confirmar; limita el retraso acumulado
# Como muestra el iPad la imagen. Medido en un iPad 9 con la imagen en movimiento: con CADisplayLink (tipo 0) esperaba
# 43 ms, porque se formaba una cola de dos refrescos; con CAMetalDisplayLink (tipo 1) siempre sale en el siguiente.
# Girar la capa o UIUpdateLink no mejoran mas. El margen va fijo: al empezar un movimiento el iPad descarta uno o dos
# cuadros aunque sobre tiempo, y si el margen se ajustara solo, iria subiendo sin motivo. La app 1.2.1 los repone.
MODO = dict(tipo=1, margen=3, lienzos=3, banderas=P.FIJO)
MODO_SIN_REPONER = dict(tipo=1, margen=4, lienzos=3, banderas=P.FIJO)
IMPULSO = 3000  # ms a plena velocidad de la tarjeta tras cada cambio


class SinMonitor(Exception):
    pass


class Motor:
    def __init__(self, ajustes, ffmpeg="ffmpeg", tcp=None, prueba=False, al_cambiar=None, sistema=None):
        self.aj, self.ffmpeg, self.tcp, self.prueba = ajustes, ffmpeg, tcp, prueba
        self.al_cambiar = al_cambiar or (lambda *_: None)
        self.sistema = sistema
        self.parar_ev = threading.Event()
        self.reiniciar_ev = threading.Event()
        self.cap = None
        self.preferida = {}
        self.stats = dict(fps=0, ms=0, metodo="", mbps=0, ultimo=0.0, vista=0)
        self.sesion = None
        self.monitor = None
        self.toques_recibidos = 0
        self.estado = None
        self.limpio = False
        self.modo = dict(MODO)
        self.al_conectar = None  # se llama una vez por sesion, cuando ya hay imagen

    def _estado(self, clave, detalle=""):
        if (clave, detalle) != self.estado:
            self.estado = (clave, detalle)
            log.info("%s %s", clave, detalle)
            self.al_cambiar(clave, detalle)

    def iniciar(self):
        self.hilo = threading.Thread(target=self.correr, daemon=True)
        self.hilo.start()

    def detener(self):
        self.parar_ev.set()
        self._cortar_captura()
        self.hilo.join(8)

    def aplicar_ajustes(self):
        """Vuelve a empezar la captura con los ajustes nuevos, sin soltar el iPad."""
        self.preferida.clear()
        self.reiniciar_ev.set()
        self._cortar_captura()

    def _cortar_captura(self):
        c = self.cap
        if c and c.p.poll() is None:
            c.p.kill()

    # ---------- conexion ----------
    def _conectar(self):
        if self.tcp:
            try:
                return socket.create_connection(self.tcp, 2)
            except OSError as e:
                raise usbmux.SinApp(str(e)) from e
        ids = usbmux.dispositivos()
        if not ids:
            return None
        ultimo = None
        for i in ids:
            try:
                return usbmux.conectar(i, P.PUERTO)
            except usbmux.SinApp as e:
                ultimo = e
        raise ultimo

    def _limpiar(self):
        """Una vez, al empezar sin iPad: el monitor pudo quedar encendido si el PC se apago de golpe."""
        if self.limpio:
            return
        self.limpio = True
        if not self.prueba and self.aj.get("apagar_virtual", True) and pantallas.apagar_olvidados():
            log.info("el monitor virtual habia quedado encendido; se apago")
        pantallas.al_volver(False)

    def correr(self):
        while not self.parar_ev.is_set():
            espera = 1.0
            try:
                sock = self._conectar()
                if sock is None:
                    self._limpiar()
                    self._estado("sin_ipad")
                else:
                    with sock:
                        self._sesion(sock)
                    self._estado("desconectado")
            except usbmux.SinServicio:
                self._limpiar()
                self._estado("sin_servicio")
                espera = 3
            except usbmux.SinApp:
                self._limpiar()
                self._estado("sin_app")
            except SinMonitor as e:
                self._estado("sin_monitor", str(e))
                espera = 3
            except (OSError, ValueError, captura.ErrorCaptura) as e:
                log.info("sesion terminada: %r", e)
                if isinstance(e, captura.ErrorCaptura):
                    self._estado("error", str(e))
                    espera = 3
                else:
                    self._estado("desconectado")
            except Exception:
                log.exception("fallo inesperado")
                self._estado("error", "Fallo inesperado; mira el registro")
                espera = 3
            self.parar_ev.wait(espera)

    # ---------- sesion ----------
    def _monitor(self, ancho, alto):
        if self.prueba:
            return dict(nombre="prueba", x=0, y=0, ancho=ancho, alto=alto, virtual=False)
        lista = pantallas.listar()
        m = next((m for m in lista if m["nombre"] == self.aj.get("monitor")), None)
        if m is None:
            m = (next((m for m in lista if m["virtual"]), None)
                 or next((m for m in lista if not m["principal"]), None))
        if m is None:
            raise SinMonitor("Windows no tiene un segundo monitor")
        if m["virtual"]:
            pos = self.aj.get("posicion")
            m = pantallas.encender(m["nombre"], ancho, alto, tuple(pos) if pos else None,
                                   self.aj.get("hz") or (120 if self.aj.get("hz120", True) else 60))
            if m is None:
                raise SinMonitor("No se pudo encender el monitor virtual")
        return m

    def _sesion(self, sock):
        sock.settimeout(5)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 256 * 1024)
        if sock.family == socket.AF_INET:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(P.empacar_json(P.HOLA_PC, {"version": P.VERSION, "programa": __version__}))
        tipo, datos = P.leer(sock)
        if tipo != P.HOLA_IPAD:
            raise P.Cerrado("saludo inesperado")
        hola = json.loads(datos)
        if hola.get("version") != P.VERSION:
            raise captura.ErrorCaptura("La app del iPad y la del PC son de versiones distintas")
        sock.settimeout(None)
        s = self.sesion = _Sesion(self, sock, hola.get("capacidades", []))
        monitor = None
        try:
            lector = threading.Thread(target=s.leer, daemon=True)
            lector.start()
            threading.Thread(target=s._vigilar, daemon=True).start()
            if "tiempos" in s.capacidades:
                threading.Thread(target=s._sincronizar, daemon=True).start()
            if "modos" in s.capacidades:
                self.modo = dict(MODO if "repone" in s.capacidades else MODO_SIN_REPONER)
                s.enviar(P.empacar_modo(**self.modo))
            while not s.fin.is_set() and not self.parar_ev.is_set():
                self.reiniciar_ev.clear()
                try:
                    monitor = self._monitor(int(hola["ancho"]), int(hola["alto"]))
                except SinMonitor as e:
                    sock.sendall(P.empacar(P.AVISO, f"{e}. Revisa el programa del PC.".encode()))
                    self._estado("sin_monitor", str(e))
                    s.fin.wait(3)
                    continue
                self.limpio = True
                pantallas.al_volver(bool(monitor.get("virtual") and self.aj.get("apagar_virtual", True)))
                self.monitor = s.zona = monitor
                s.entrada_para(monitor)
                s.cursor_para(monitor)
                self._transmitir(s, monitor)
        finally:
            s.fin.set()
            self.sesion = None
            self._cortar_captura()
            s.cursor_para(None)
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            if s.entrada:
                s.entrada.cerrar()
            if monitor and monitor.get("virtual") and self.aj.get("apagar_virtual", True):
                pos = pantallas.apagar(monitor["nombre"])
                if pos:
                    self.aj["posicion"] = list(pos)
                    pantallas.al_volver(False)

    def medir(self, comando):
        s, m = self.sesion, self.monitor
        if not s or not m:
            raise ValueError("Conecta primero el iPad.")
        if "tiempos" not in s.capacidades:
            raise ValueError("Falta actualizar la app del iPad: corre «Instalar en iPad.bat».")
        if m.get("principal"):
            raise ValueError("Elige el monitor virtual para medir.")
        return f"{m['ancho']} × {m['alto']} a {m['hz']} Hz, {self.stats['metodo']}\n" + retraso.medir(s, m, comando)

    def _transmitir(self, s, monitor):
        mbps, fps = CALIDADES.get(self.aj.get("calidad"), 40), 60
        if self.prueba:
            ops = captura.opciones_prueba(monitor["ancho"], monitor["alto"], min(mbps, 20), 30,
                                          self.prueba if isinstance(self.prueba, str) else None)
        else:
            ops = captura.opciones(monitor, mbps, fps, s.cursor_aparte, self.aj.get("extras") or [f"impulso={IMPULSO if self.aj.get('hz120', True) else 0}"])
        clave = (monitor["nombre"], monitor["ancho"], monitor["alto"], monitor.get("hz"), monitor.get("adaptador"), s.cursor_aparte)
        ops = sorted(ops, key=lambda o: o[0] != self.preferida.get(clave))
        ultimo, reintentos = "", 0
        ops = collections.deque(ops)
        while ops:
            nombre, args = ops.popleft()
            if s.fin.is_set() or self.parar_ev.is_set() or self.reiniciar_ev.is_set():
                return
            log.info("captura: probando %s", nombre)
            enviados, inicio = 0, time.monotonic()
            with captura.abrir(self.ffmpeg, nombre, args, log) as cap:
                self.cap = cap
                # Un metodo que no entrega nada en 8 s se descarta.
                guardia = threading.Timer(8, self._cortar_captura)
                guardia.start()
                try:
                    for tipo, es_clave, datos, hora in cap:
                        if tipo == "config":
                            s.enviar(P.empacar(P.CONFIG, datos))
                            continue
                        guardia.cancel()
                        if not enviados:
                            self.preferida[clave] = nombre
                            self.stats["metodo"] = nombre
                            self._estado("conectado", f"{monitor['ancho']} × {monitor['alto']}" + (f" a {monitor['hz']} Hz" if monitor.get("hz") else ""))
                        s.cuadro(es_clave, datos, hora, cap.tomado, cap.comprimido)
                        enviados += 1
                        if self.al_conectar and not s.avisada:
                            s.avisada = True
                            self.al_conectar(s)
                except captura.ErrorCaptura as e:
                    ultimo = str(e)
                    log.info("captura %s: %s %s", nombre, e, list(cap.ultimas)[-3:])
                finally:
                    guardia.cancel()
                    self.cap = None
            if enviados:
                # Ya funcionaba: cambio de resolucion, pantalla de permisos, etc. Se retoma igual.
                if time.monotonic() - inicio < 2:
                    s.fin.wait(1)
                return
            if reintentos < 4 and any(PANTALLA_CAMBIO in u for u in cap.ultimas):
                # Al encender un monitor, Windows invalida la captura mientras acomoda las pantallas.
                # No es culpa del metodo: se repite el mismo en vez de caer a uno peor.
                reintentos += 1
                ops.appendleft((nombre, args))
                s.fin.wait(0.4)
        if not (s.fin.is_set() or self.parar_ev.is_set() or self.reiniciar_ev.is_set()):
            self.preferida.pop(clave, None)
            raise captura.ErrorCaptura(f"No se pudo capturar el monitor ({ultimo})")


class _Sesion:
    def __init__(self, motor, sock, capacidades=()):
        self.m, self.sock, self.capacidades = motor, sock, capacidades
        self.cursor_aparte = "cursor" in capacidades
        self.seguidor = None
        self.zona = None  # el monitor que se muestra; es el mismo objeto que usan la entrada y el cursor
        self.escribir = threading.Lock()
        self.reloj = retraso.Reloj()
        self.luces = collections.deque(maxlen=2000)
        self.pasos = collections.deque(maxlen=600)  # ms de cada uno de retraso.PASOS
        self.detalles = collections.deque(maxlen=2000)  # solo mientras se experimenta
        self.avisada, self.activo = False, 0
        self.fin = threading.Event()
        self.cupo = threading.Semaphore(EN_VUELO)
        self.salidas = collections.OrderedDict()
        self.enviados = {}
        self.candado = threading.Lock()
        self.numero = 0
        self.entrada = None
        self.t_stats, self.n_stats, self.b_stats, self.ms = time.monotonic(), 0, 0, []
        self.ultimo = self.t_stats

    def entrada_para(self, monitor):
        modo = self.m.aj.get("dedo", "tactil")
        if self.entrada and (self.entrada.zona, self.entrada.modo) == (monitor, modo):
            self.entrada.zona = monitor
            return
        if self.entrada:
            self.entrada.cerrar()
        self.entrada = entrada.Entrada(monitor, modo, self.m.sistema, log)

    def cursor_para(self, monitor):
        if self.seguidor and self.seguidor.m == monitor:
            self.seguidor.m = monitor
            return
        if self.seguidor:
            self.seguidor.cerrar()
            self.seguidor = None
        if monitor and self.cursor_aparte:
            self.seguidor = cursor.Seguidor(monitor, self._cursor, self.enviar)
            self.seguidor.start()

    def _vigilar(self):
        """Si se reacomodan las pantallas en Windows, el puntero y los toques siguen cayendo donde deben."""
        antes = None
        while not self.fin.wait(0.25):
            z = self.zona
            ahora = pantallas.lugar(z["nombre"]) if z else None
            if ahora is None or ahora == antes and ahora[0] == (z["x"], z["y"]):
                continue
            primera, antes = antes is None, ahora
            log.info("pantalla del iPad en %s; escritorio %s", *ahora)
            if z.get("virtual"):
                self.m.aj["posicion"] = list(ahora[0])
            if primera and ahora[0] == (z["x"], z["y"]):
                continue
            z["x"], z["y"] = ahora[0]
            if self.entrada:
                self.entrada.reacomodar()
            if self.seguidor:
                self.seguidor.repetir = True

    def _cursor(self, datos):
        self.enviar(datos)
        c, ahora = self.m.cap, time.monotonic()
        if c and c.orden and ahora - self.activo > 0.05:  # si se mueve el cursor, pronto cambiara algo
            self.activo = ahora
            c.orden(b"A")

    def _sincronizar(self):
        try:
            n = 0
            while not self.fin.is_set():
                self.enviar(P.empacar(P.RELOJ, struct.pack(">d", time.perf_counter())))
                n += 1
                self.fin.wait(0.05 if n < 20 else 1)
        except OSError:
            pass

    def _tiempos(self, datos):
        numero, recibido, listo, visto = struct.unpack(">Iddd", datos)
        with self.candado:
            t = self.enviados.pop(numero, None)
            for viejo in [k for k in self.enviados if k < numero]:
                del self.enviados[viejo]
        if t is None or not self.reloj.listo:
            return
        hora, tomado, comprimido, t = t
        llegada = self.reloj.a_pc(recibido)
        # Solo la captura propia sabe cuando dibujo Windows.
        antes = ((tomado - hora) * 1000, (comprimido - tomado) * 1000, (t - comprimido) * 1000) if hora and tomado else (None,) * 3
        self.pasos.append((*antes, (llegada - t) * 1000, (listo - recibido) * 1000, (visto - listo) * 1000))
        if len(self.pasos) % 30 == 0:
            self.m.stats["vista"] = round(statistics.median(sum(x or 0 for x in p) for p in list(self.pasos)[-60:]))

    def enviar(self, datos):
        try:
            with self.escribir:  # video, cursor y reloj escriben desde hilos distintos
                self.sock.sendall(datos)
        except OSError:
            self.fin.set()
            raise

    def cuadro(self, clave, datos, hora=0, tomado=0, comprimido=0):
        if not self.cupo.acquire(timeout=5) or self.fin.is_set():
            self.fin.set()
            raise P.Cerrado("el iPad dejo de responder")
        self.numero = (self.numero + 1) & 0xFFFFFFFF
        with self.candado:
            self.salidas[self.numero] = time.perf_counter()
            if "tiempos" in self.capacidades:
                self.enviados[self.numero] = (hora, tomado, comprimido, time.perf_counter())
        self.enviar(P.empacar(P.CUADRO, self.numero.to_bytes(4, "big") + bytes([clave]) + datos))
        self.b_stats += len(datos)

    def leer(self):
        try:
            while not self.fin.is_set():
                tipo, datos = P.leer(self.sock)
                if tipo == P.RECIBIDO:
                    self._confirmar(int.from_bytes(datos, "big"))
                elif tipo == P.TOQUES:
                    self.m.toques_recibidos += 1
                    if self.entrada:
                        self.entrada.recibir(P.leer_toques(datos))
                elif tipo == P.TIEMPOS:
                    self._tiempos(datos)
                elif tipo == P.ECO_RELOJ:
                    self.reloj.eco(*struct.unpack(">dd", datos))
                elif tipo == P.LUZ:
                    claro, hora = struct.unpack(">Bd", datos)
                    self.luces.append((hora, claro))
                elif tipo == P.DETALLE:
                    self.detalles.append(struct.unpack(">Iddddd", datos))
                elif tipo == P.PEDIR_CLAVE:
                    c = self.m.cap
                    if c and c.orden:
                        c.orden(b"K")
                    else:
                        self.m._cortar_captura()
        except Exception as e:
            log.info("el iPad se desconecto: %r", e)
        finally:
            self.fin.set()
            for _ in range(EN_VUELO):
                self.cupo.release()
            self.m._cortar_captura()

    def _confirmar(self, numero):
        with self.candado:
            t = self.salidas.pop(numero, None)
        if t is None:
            return
        self.cupo.release()
        c = self.m.cap
        if c and c.orden:
            c.orden(b"+")
        ahora = time.monotonic()
        if ahora - self.ultimo > 0.25:  # la imagen estuvo quieta: ese rato no cuenta para los fps
            self.t_stats, self.n_stats, self.b_stats, self.ms = ahora, 0, 0, []
        self.ultimo = self.m.stats["ultimo"] = ahora
        self.n_stats += 1
        self.ms.append((time.perf_counter() - t) * 1000)
        if (d := ahora - self.t_stats) >= 1:
            self.m.stats.update(fps=round(self.n_stats / d), ms=round(sorted(self.ms)[len(self.ms) // 2], 1),
                                mbps=round(self.b_stats * 8 / d / 1e6, 1))
            self.t_stats, self.n_stats, self.b_stats, self.ms = ahora, 0, 0, []
