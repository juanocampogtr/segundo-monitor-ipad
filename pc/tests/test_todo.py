import json
import pathlib
import plistlib
import shutil
import socket
import struct
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from segundo_monitor import captura, entrada, pantallas, protocolo as P, usbmux
from segundo_monitor.motor import Motor

ZONA = dict(x=-2160, y=100, ancho=2160, alto=1620)


def toque(i, fase, x, y, tipo=P.DEDO, p=0.5):
    return dict(id=i, tipo=tipo, fase=fase, x=x, y=y, presion=p, incl_x=10, incl_y=-20)


class Falso:
    def __init__(self):
        self.envios, self.raton = [], []

    def inyectar(self, clase, infos):
        r = []
        for i in infos:
            b = i.u.touch if clase == 2 else i.u.pen
            q = b.pointerInfo
            r.append((q.pointerId, q.pointerFlags, q.ptPixelLocation.x, q.ptPixelLocation.y, b.pressure))
        self.envios.append((clase, r))
        return 0

    def origen_virtual(self):
        return -2160, 0

    def mover(self, x, y):
        self.raton.append(("mover", x, y))

    def boton(self, b, d=0):
        self.raton.append((b, d))

    def cerrar(self):
        pass


class IPad(threading.Thread):
    """Imita la app del iPad."""

    def __init__(self, sin_responder=False):
        super().__init__(daemon=True)
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.puerto = self.srv.getsockname()[1]
        self.config, self.cuadros, self.claves, self.sesiones = [], [], 0, 0
        self.sin_responder = sin_responder
        self.sock = None

    def run(self):
        while True:
            try:
                self.sock, _ = self.srv.accept()
            except OSError:
                return
            self.sesiones += 1
            try:
                self._atender(self.sock)
            except OSError:
                pass

    def _atender(self, s):
        assert P.leer(s)[0] == P.HOLA_PC
        s.sendall(P.empacar_json(P.HOLA_IPAD, {"version": 1, "ancho": 640, "alto": 480}))
        while True:
            t, d = P.leer(s)
            if t == P.CONFIG:
                self.config.append(d)
            elif t == P.CUADRO:
                self.cuadros.append(d[5:])
                self.claves += d[4]
                if not self.sin_responder:
                    s.sendall(P.empacar(P.RECIBIDO, d[:4]))
                if len(self.cuadros) == 5:
                    s.sendall(P.empacar(P.TOQUES, P.empacar_toques([toque(1, P.BAJA, .5, .5)])))


def hasta(cond, seg=15):
    fin = time.time() + seg
    while time.time() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


necesita_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sin ffmpeg")


@necesita_ffmpeg
def test_sesion_completa_y_reconexion():
    ip, falso = IPad(), Falso()
    ip.start()
    m = Motor({}, tcp=("127.0.0.1", ip.puerto), prueba=True, sistema=falso)
    m.iniciar()
    assert hasta(lambda: len(ip.cuadros) > 40)
    assert ip.config[0][0] == 1 and ip.claves >= 1  # avcC version 1
    c = ip.cuadros[10]
    assert struct.unpack(">I", c[:4])[0] <= len(c) - 4  # longitudes AVCC
    assert falso.envios and falso.envios[0][1][0][1] & 0x10000
    assert hasta(lambda: m.stats["fps"] > 15)
    ip.sock.sendall(P.empacar(P.PEDIR_CLAVE))
    assert hasta(lambda: len(ip.config) >= 2 and ip.claves >= 2)
    assert ip.sesiones == 1
    n = len(ip.cuadros)
    ip.sock.shutdown(socket.SHUT_RDWR)
    assert hasta(lambda: ip.sesiones >= 2 and len(ip.cuadros) > n + 5)
    t = time.time()
    m.detener()
    assert not m.hilo.is_alive() and time.time() - t < 5


@necesita_ffmpeg
def test_no_acumula_si_el_ipad_no_responde():
    ip = IPad(sin_responder=True)
    ip.start()
    m = Motor({}, tcp=("127.0.0.1", ip.puerto), prueba=True, sistema=Falso())
    m.iniciar()
    assert hasta(lambda: len(ip.cuadros) == 3)
    time.sleep(1)
    assert len(ip.cuadros) == 3
    assert hasta(lambda: ip.sesiones >= 2)  # se rinde y reconecta
    m.detener()


def test_usbmux():
    srv = socket.create_server(("127.0.0.1", 0))
    pedidos = []

    def atender():
        for _ in range(3):
            c, _a = srv.accept()
            n, *_r = struct.unpack("<IIII", usbmux._leer(c, 16))
            q = plistlib.loads(usbmux._leer(c, n - 16))
            pedidos.append(q)
            if q["MessageType"] == "ListDevices":
                r = {"DeviceList": [
                    {"DeviceID": 7, "Properties": {"ConnectionType": "USB"}},
                    {"DeviceID": 8, "Properties": {"ConnectionType": "Network"}}]}
            else:
                r = {"MessageType": "Result", "Number": 0 if q["DeviceID"] == 7 else 3}
            b = plistlib.dumps(r)
            c.sendall(struct.pack("<IIII", 16 + len(b), 1, 8, 1) + b)
            if r.get("Number") == 0:
                c.sendall(b"eco")

    threading.Thread(target=atender, daemon=True).start()
    d = srv.getsockname()
    assert usbmux.dispositivos(d) == [7]
    s = usbmux.conectar(7, 24680, d)
    assert usbmux._leer(s, 3) == b"eco"
    assert pedidos[1]["PortNumber"] == ((24680 & 0xFF) << 8 | 24680 >> 8)
    with pytest.raises(usbmux.SinApp):
        usbmux.conectar(9, 24680, d)


def test_toques_ida_y_vuelta():
    t = [toque(3, P.MUEVE, 0.25, 1.0, P.LAPIZ, 1.0)]
    r = P.leer_toques(P.empacar_toques(t))[0]
    assert r["id"] == 3 and abs(r["x"] - .25) < 1e-4 and r["y"] == 1 and r["incl_y"] == -20
    with pytest.raises(ValueError):
        P.leer_toques(b"\x02abc")


def test_tactil_incluye_contactos_quietos():
    f = Falso()
    e = entrada.Entrada(ZONA, "tactil", f)
    e.vivo = False
    e.recibir([toque(1, P.BAJA, 0, 0)])
    e.recibir([toque(2, P.BAJA, .5, .5)])
    ultimo = [x for x in f.envios if len(x[1]) == 2][-1]
    assert {i[0]: i[1] & 0x70000 for i in ultimo[1]} == {2: 0x10000, 1: 0x20000}
    assert f.envios[0][1][0][2:4] == (0, 100)  # relativo al origen del escritorio
    e.recibir([toque(1, P.SUBE, 0, 0)])
    assert list(e.activos[2]) == [2]
    e.soltar_todo()
    assert f.envios[-1][1][0][1] == 0x40000 | 0x8000 and not e.activos[2]


def test_lapiz_con_presion():
    f = Falso()
    e = entrada.Entrada(ZONA, "raton", f)
    e.recibir([toque(1, P.BAJA, .5, .5, P.LAPIZ, .25)])
    assert f.envios[0][0] == 3 and f.envios[0][1][0][4] == 256
    e.cerrar()


def test_raton():
    f = Falso()
    e = entrada.Entrada(ZONA, "raton", f)
    e.recibir([toque(1, P.BAJA, 0, 0)])
    e.recibir([toque(1, P.SUBE, 0, 0)])
    assert f.raton == [("mover", -2160, 100), (2, 0), (4, 0)]
    f.raton.clear()
    e.recibir([toque(1, P.BAJA, .4, .4), toque(2, P.BAJA, .5, .4)])
    e.recibir([toque(1, P.SUBE, .4, .4), toque(2, P.SUBE, .5, .4)])
    assert f.raton == [(8, 0), (16, 0)]
    f.raton.clear()
    e.recibir([toque(1, P.BAJA, .4, .4), toque(2, P.BAJA, .5, .4)])
    e.recibir([toque(1, P.MUEVE, .4, .5), toque(2, P.MUEVE, .5, .5)])
    e.recibir([toque(1, P.SUBE, .4, .5)])
    e.recibir([toque(2, P.SUBE, .5, .5)])
    assert f.raton[0][0] == 0x800 and abs(f.raton[0][1] - 240) <= 1 and len(f.raton) == 1
    e.cerrar()


def test_mejor_modo():
    m = {(1920, 1080, 60), (2160, 1620, 60), (1440, 1080, 60), (2160, 1620, 120)}
    assert pantallas.mejor_modo(m, 2160, 1620) == (2160, 1620, 60)
    assert pantallas.mejor_modo(m - {(2160, 1620, 60), (2160, 1620, 120)}, 2160, 1620) == (1440, 1080, 60)
    assert pantallas.mejor_modo(m, 2160, 1620, 120) == (2160, 1620, 120)
    assert pantallas.mejor_modo(m, 2360, 1640, 120)[2] == 60
    assert pantallas.mejor_modo(set(), 1, 1) is None


def test_opciones_segun_gpu():
    base = dict(nombre="x", x=0, y=0, ancho=2160, alto=1620, salida=1, adaptador=0)
    n = [o[0] for o in captura.opciones({**base, "fabricante": captura.NVIDIA}, 40, 60)]
    a = [o[0] for o in captura.opciones({**base, "fabricante": captura.AMD}, 40, 60)]
    assert n[:2] == ["NVIDIA al instante", "NVIDIA directo"] and a[0] == "AMD directo" and n[-1] == a[-1] == "compatible"


@necesita_ffmpeg
def test_nivel_corregido_en_la_cabecera():
    base = dict(nombre="x", x=0, y=0, ancho=2160, alto=1620, salida=1, adaptador=0, fabricante=captura.NVIDIA)
    args = dict(captura.opciones(base, 40, 60))["NVIDIA al instante"]
    filtro = args[args.index("-bsf:v"):][:2]
    fuente = ["-f", "lavfi", "-i", "testsrc2=size=640x480:rate=240", "-c:v", "libx264", "-preset", "ultrafast",
              "-tune", "zerolatency", "-level", "6.0", *filtro]
    with captura.Captura("ffmpeg", fuente) as c:
        tipo, _, avcc, _ = next(iter(c))
    assert tipo == "config" and avcc[3] == 52 and avcc[8 + 3] == 52


class IPadNuevo(IPad):
    """Dibuja a 15 ms de recibir, con un reloj adelantado 1000 s."""

    def _atender(self, s):
        self.cursores, self.formas, self.modos, luz = [], [], [], 0
        ahora = lambda: time.perf_counter() + 1000
        P.leer(s)
        s.sendall(P.empacar_json(P.HOLA_IPAD, {"version": 1, "ancho": 640, "alto": 480, "capacidades": ["cursor", "tiempos", "modos", "repone"]}))
        while True:
            t, d = P.leer(s)
            if t == P.CUADRO:
                r = ahora()
                self.cuadros.append(d[5:])
                s.sendall(P.empacar(P.RECIBIDO, d[:4]) + P.empacar(P.TIEMPOS, d[:4] + struct.pack(">ddd", r, r + .005, r + .015)))
            elif t == P.RELOJ:
                s.sendall(P.empacar(P.ECO_RELOJ, d + struct.pack(">d", ahora())))
            elif t == P.CURSOR:
                self.cursores.append(struct.unpack(">Bff", d))
            elif t == P.FORMA:
                self.formas.append(d)
            elif t == P.MODO:
                self.modos.append(struct.unpack(">BfBB", d))


@necesita_ffmpeg
def test_cursor_y_tiempos():
    ip = IPadNuevo()
    ip.start()
    m = Motor({}, tcp=("127.0.0.1", ip.puerto), prueba=True, sistema=Falso())
    m.iniciar()
    assert hasta(lambda: m.stats["vista"] and (pantallas.WINDOWS or len(ip.formas) == 1) and len(ip.cuadros) > 60)
    assert 14 <= m.stats["vista"] <= 30, m.stats
    if not pantallas.WINDOWS:
        assert len(ip.cursores) > 50
        w, h, cx, cy, e = struct.unpack(">HHHHf", ip.formas[0][:12])
        assert (w, h, cx, e) == (48, 48, 24, 1.0) and len(ip.formas[0]) == 12 + 48 * 48 * 4
    m.detener()


@necesita_ffmpeg
def test_experimentos(caplog):
    import logging

    from segundo_monitor import retraso
    ip = IPadNuevo()
    ip.start()
    m = Motor({}, tcp=("127.0.0.1", ip.puerto), prueba=True, sistema=Falso())
    listos = []
    m.al_conectar = listos.append
    m.iniciar()
    assert hasta(lambda: listos)
    assert listos == [m.sesion] and ip.modos == [(1, 3.0, 3, P.FIJO)]

    class Nada:
        poll = lambda s: None
        kill = lambda s: None

    with caplog.at_level(logging.INFO):
        retraso.experimentar(m, [], lambda mon, r: Nada(), [dict(tipo=1, azar=1, girada=1, segundos=1)], logging.getLogger("x"))
    assert hasta(lambda: len(ip.modos) == 3)
    assert ip.modos[1:] == [(1, 3.0, 3, P.FIJO | P.DETALLAR | P.GIRADA | P.AZAR), (1, 3.0, 3, P.FIJO)]
    r = json.loads(next(x for x in caplog.messages if x.startswith("experimento {")).split(" ", 1)[1])
    assert r["cuadros"] > 10 and 14 <= sum(x or 0 for x in r["pasos"]) <= 40, r
    assert hasta(lambda: len(listos) == 1 and m.stats["fps"] > 10)
    m.detener()


def test_reacomodar_pantallas(monkeypatch):
    from segundo_monitor.motor import _Sesion
    donde = [(-2160, 1060)]
    monkeypatch.setattr(pantallas, "lugar", lambda n: (donde[0], (-2160, 0, 4720, 2680)))
    monkeypatch.setattr("segundo_monitor.motor.cursor.Seguidor.start", lambda s: None)
    m = Motor({}, sistema=Falso())
    a, b = socket.socketpair()
    s = _Sesion(m, a, ["cursor"])
    z = dict(nombre="v", x=-2160, y=1060, ancho=2160, alto=1620, virtual=True)
    s.zona = z
    s.entrada_para(z)
    s.cursor_para(z)
    igual = dict(z)  # la captura se reinicio y el monitor se volvio a leer
    s.zona = igual
    s.entrada_para(igual)
    s.cursor_para(igual)
    threading.Thread(target=s._vigilar, daemon=True).start()
    assert hasta(lambda: m.aj.get("posicion") == [-2160, 1060])
    assert s.entrada._punto(toque(1, 0, .5, .5)) == (-1080, 1870) and not s.seguidor.repetir
    donde[0] = (2560, 0)
    assert hasta(lambda: s.seguidor.repetir)
    assert s.entrada._punto(toque(1, 0, .5, .5)) == (3640, 810)
    assert (s.seguidor.m["x"], s.seguidor.m["y"]) == (2560, 0) and m.aj["posicion"] == [2560, 0]
    s.fin.set()
    s.entrada.cerrar()
    a.close(), b.close()


def test_cursor_transparencia_e_inversion():
    from segundo_monitor.cursor import componer
    # transparente, rojo opaco, blanco al 50 %, invertido, transparente
    negro = bytes([0, 0, 0, 0, 0, 0, 255, 0, 128, 128, 128, 0, 255, 255, 255, 0, 0, 0, 0, 0])
    blanco = bytes([255, 255, 255, 0, 0, 0, 255, 0, 255, 255, 255, 0, 0, 0, 0, 0, 255, 255, 255, 0])
    r = componer(5, 1, negro, blanco)
    assert r[0:4] == b"\0\0\0\0" and r[4:8] == b"\0\0\xff\xff" and r[8:12] == bytes([128] * 4)
    assert r[12:16] == b"\0\0\0\xff" and r[16:20] == b"\xff" * 4


def test_retraso_se_empareja_bien():
    from segundo_monitor.retraso import emparejar
    cambios = [(1.0, 1), (1.25, 0), (1.5, 1), (1.75, 0)]
    llegadas = [(1.03, 1), (1.3, 0), (1.76, 0)]
    assert [round(x) for x in emparejar(cambios, llegadas)] == [30, 50, 10]


def test_captura_propia_va_primero_solo_con_cursor_aparte(monkeypatch, tmp_path):
    base = dict(nombre="x", x=0, y=0, ancho=2160, alto=1620, hz=120, salida=1, adaptador=0, fabricante=captura.NVIDIA)
    (tmp_path / "captura.exe").write_bytes(b"")
    monkeypatch.setattr(captura, "ruta_propia", lambda: tmp_path / "captura.exe")
    con = captura.opciones(base, 20, 60, True)
    assert [o[0] for o in con[:3]] == [captura.PROPIA, "NVIDIA al instante", "NVIDIA directo"] and con[0][1] == ["x", "45", "27"]
    assert captura.PROPIA not in dict(captura.opciones(base, 20, 60, False))
    assert "draw_mouse=0" in " ".join(con[1][1]) and "draw_mouse=1" in " ".join(captura.opciones(base, 20, 60)[0][1])


def test_captura_propia_lee_y_da_cupo(monkeypatch, tmp_path):
    falso = tmp_path / "captura.exe"
    falso.write_text("#!/usr/bin/env python3\nimport sys,struct\no=sys.stdout.buffer\n"
                     "o.write(struct.pack('>BI',1,3)+b'abc');o.flush()\n"
                     "n=0\nwhile True:\n b=sys.stdin.buffer.raw.read(1)\n if not b: break\n"
                     " d=struct.pack('>Bqqq',b==b'K' or n==0,20000000,30000000,40000000)+bytes([n]);n+=1\n o.write(struct.pack('>BI',2,len(d))+d);o.flush()\n")
    falso.chmod(0o755)
    monkeypatch.setattr(captura, "ruta_propia", lambda: falso)
    if pantallas.WINDOWS:
        pytest.skip("el imitador es un guion de Unix")
    with captura.CapturaPropia([], cupos=2) as c:
        it = iter(c)
        assert next(it) == ("config", True, b"abc", 0)
        assert next(it) == ("cuadro", True, b"\0", 2.0) and next(it) == ("cuadro", False, b"\1", 2.0)
        assert (c.tomado, c.comprimido) == (3.0, 4.0)
        c.orden(b"K")
        assert next(it) == ("cuadro", True, b"\2", 2.0)


@necesita_ffmpeg
def test_reintenta_si_windows_esta_acomodando_las_pantallas(monkeypatch):
    lanzados, buenas = [], captura.opciones_prueba(640, 480, 5, 30)[0][1]
    original = captura.abrir

    def abrir(ffmpeg, nombre, args, registro=None):
        lanzados.append(nombre)
        c = original(ffmpeg, nombre, args if len(lanzados) > 2 else ["-i", "no-existe-887a0026"], registro)
        return c

    monkeypatch.setattr(captura, "abrir", abrir)
    monkeypatch.setattr(captura, "opciones_prueba", lambda *a, **k: [("rapido", buenas), ("lento", buenas)])
    ip = IPad()
    ip.start()
    m = Motor({}, tcp=("127.0.0.1", ip.puerto), prueba=True, sistema=Falso())
    m.iniciar()
    assert hasta(lambda: len(ip.cuadros) > 5)
    assert lanzados == ["rapido"] * 3 and m.stats["metodo"] == "rapido"
    m.detener()
