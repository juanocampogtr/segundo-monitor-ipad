"""Firma la app con tu certificado, en este PC, y la instala en el iPad por el cable.

Nada de tu certificado sale de este equipo.
"""
import argparse
import datetime
import json
import os
import pathlib
import plistlib
import subprocess
import sys
import tempfile
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parent
APP = "com.juanocampo.segundomonitor"
IPA = "https://github.com/juanocampogtr/segundo-monitor-ipad/releases/download/ipad/SegundoMonitor-sin-firmar.ipa"
CREDENCIALES = pathlib.Path(r"C:\TabletaPencil\app-ipad\credentials.json")


class Falta(Exception):
    pass


def leer_perfil(ruta):
    """El perfil es un plist dentro de un sobre firmado; basta con recortar el plist."""
    b = ruta.read_bytes()
    i, f = b.find(b"<?xml"), b.find(b"</plist>")
    if i < 0 or f < 0:
        return None
    try:
        return plistlib.loads(b[i:f + 8])
    except Exception:
        return None


def buscar_perfil(carpetas):
    ahora = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    buenos = []
    for c in carpetas:
        for r in c.glob("*.mobileprovision"):
            p = leer_perfil(r)
            ident = (p or {}).get("Entitlements", {}).get("application-identifier", "")
            if ident.endswith("." + APP) and p["ExpirationDate"] > ahora:
                buenos.append((p["CreationDate"], r, p))
    if not buenos:
        raise Falta("No encontré el perfil de Apple (archivo .mobileprovision) en Descargas.")
    _, ruta, perfil = max(buenos, key=lambda x: x[0])
    return ruta, perfil


def leer_credenciales(ruta):
    if not ruta.exists():
        raise Falta(f"No encontré {ruta}. Falta descargar el certificado desde Expo.")
    c = json.loads(ruta.read_text("utf-8"))["ios"]["distributionCertificate"]
    p12 = ruta.parent / c["path"]
    if not p12.exists():
        raise Falta(f"No encontré el certificado {p12}")
    return p12, c["password"]


def firmar(zsign, ipa, p12, clave, perfil, salida):
    r = subprocess.run([str(zsign), "-k", str(p12), "-p", clave, "-m", str(perfil), "-f", "-z", "6", "-o", str(salida), str(ipa)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode or not salida.exists():
        raise Falta("No se pudo firmar la app:\n" + (r.stdout + r.stderr).replace(clave, "***")[-1500:])


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--credenciales", type=pathlib.Path, default=CREDENCIALES)
    a.add_argument("--perfiles", type=pathlib.Path, action="append")
    a.add_argument("--zsign", type=pathlib.Path, default=AQUI / "zsign.exe")
    a.add_argument("--ipa", type=pathlib.Path)
    a.add_argument("--salida", type=pathlib.Path)
    a.add_argument("--solo-firmar", action="store_true")
    a = a.parse_args()
    carpetas = a.perfiles or [AQUI, pathlib.Path.home() / "Downloads", pathlib.Path.home() / "OneDrive" / "Downloads"]
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        print("1/4  Buscando tu certificado y el perfil del iPad...")
        p12, clave = leer_credenciales(a.credenciales)
        perfil, datos = buscar_perfil(carpetas)
        print(f"     Perfil «{datos['Name']}», vence el {datos['ExpirationDate']:%d/%m/%Y}")
        ipa = a.ipa
        if not ipa:
            print("2/4  Descargando la app...")
            ipa = t / "app.ipa"
            urllib.request.urlretrieve(IPA, ipa)
        print("3/4  Firmando en este PC...")
        salida = a.salida or t / "firmada.ipa"
        firmar(a.zsign, ipa, p12, clave, perfil, salida)
        if a.solo_firmar:
            print("Firmada:", salida)
            return 0
        print("4/4  Instalando en el iPad. Déjalo desbloqueado...")
        r = subprocess.run([sys.executable, "-m", "pymobiledevice3", "apps", "install", str(salida)],
                           env={**os.environ, "PYTHONUTF8": "1"})
        if r.returncode:
            raise Falta("No se pudo instalar. Revisa que el iPad esté conectado y desbloqueado, y que "
                        "«Dispositivos Apple» esté abierta. Copia lo que dice arriba y envíaselo a Claude.")
    print("\n¡Listo! Abre «Segundo Monitor» en el iPad.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Falta as e:
        print("\nFALTA:", e)
        sys.exit(1)
