"""Firma la app con tu certificado, en este PC, y la instala en el iPad por el cable.

Nada de tu certificado sale de este equipo.
"""
import argparse
import datetime
import getpass
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

AQUI = pathlib.Path(__file__).resolve().parent
APP = "com.juanocampo.segundomonitor"
IPA = "https://github.com/juanocampogtr/segundo-monitor-ipad/releases/download/ipad/SegundoMonitor-sin-firmar.ipa"
FIRMA = pathlib.Path(r"C:\TabletaPencil\firma")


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


def _cargar(p12, clave):
    from cryptography.hazmat.primitives.serialization import pkcs12
    try:
        llave, cert, _ = pkcs12.load_key_and_certificates(p12.read_bytes(), clave.encode() if clave else None)
        return cert if llave else None
    except ValueError:
        return None


def _textos(contenido):
    """Posibles contrasenas dentro de un archivo pequeno de texto o json."""
    try:
        texto = contenido.decode("utf-8-sig")
    except UnicodeDecodeError:
        return []
    salida = []

    def recorrer(o):
        if isinstance(o, dict):
            for v in o.values():
                recorrer(v)
        elif isinstance(o, list):
            for v in o:
                recorrer(v)
        elif isinstance(o, str):
            salida.append(o)

    try:
        recorrer(json.loads(texto))
    except ValueError:
        for linea in texto.splitlines():
            salida += [linea.strip(), linea.split(":", 1)[-1].strip(), linea.split("=", 1)[-1].strip()]
    return [t for t in salida if 0 < len(t) < 200]


def privada(carpeta):
    """Carpeta que solo puede abrir tu usuario de Windows."""
    carpeta.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        quien = os.environ.get("USERDOMAIN", ".") + "\\" + os.environ["USERNAME"]
        r = subprocess.run(["icacls", str(carpeta), "/inheritance:r", "/grant:r", f"{quien}:(OI)(CI)F"], capture_output=True)
        if r.returncode:
            raise Falta(f"No pude proteger la carpeta {carpeta}")


def preparar_certificado(firma, descargas, huellas):
    """Deja el certificado en `firma`. Lo busca en Descargas la primera vez y lo quita de ahi."""
    p12, clave_txt = firma / "certificado.p12", firma / "clave.txt"
    if p12.exists() and clave_txt.exists():
        clave = clave_txt.read_text("utf-8")
        if _cargar(p12, clave):
            return p12, clave
    candidatos = []
    for c in descargas:
        for r in [*c.glob("*.p12"), *c.glob("*.zip")]:
            if r.suffix == ".p12" or (r.stat().st_size < 1_000_000 and zipfile.is_zipfile(r)):
                candidatos.append(r)
    for origen in sorted(candidatos, key=lambda r: r.stat().st_mtime, reverse=True):
        posibles = [""]
        if origen.suffix == ".zip":
            with zipfile.ZipFile(origen) as z:
                n = next((i for i in z.infolist() if i.filename.lower().endswith(".p12")), None)
                if not n:
                    continue
                datos = z.read(n)
                for i in z.infolist():
                    if i is not n and i.file_size < 20_000:
                        posibles += _textos(z.read(i))
        else:
            datos = origen.read_bytes()
        privada(firma)
        p12.write_bytes(datos)
        clave = next((c for c in posibles if _cargar(p12, c)), None)
        if clave is None:
            print(f"     El certificado «{origen.name}» tiene contraseña. En Expo la ves en el menú del certificado.")
            print("     Escríbela aquí (no se ve mientras escribes) y pulsa Enter.")
            clave = getpass.getpass("     Contraseña: ").strip()
        cert = _cargar(p12, clave)
        if not cert:
            p12.unlink()
            raise Falta("Esa contraseña no abre el certificado.")
        from cryptography.hazmat.primitives.serialization import Encoding
        if cert.public_bytes(Encoding.DER) not in huellas:
            p12.unlink()
            continue
        clave_txt.write_text(clave, "utf-8")
        origen.unlink()
        print(f"     Certificado guardado en {firma} y borrado de Descargas.")
        return p12, clave
    raise Falta("No encontré en Descargas el certificado de Expo que corresponde a este perfil.")


def firmar(zsign, ipa, p12, clave, perfil, salida):
    r = subprocess.run([str(zsign), "-k", str(p12), "-p", clave, "-m", str(perfil), "-f", "-z", "6", "-o", str(salida), str(ipa)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode or not salida.exists():
        raise Falta("No se pudo firmar la app:\n" + (r.stdout + r.stderr).replace(clave, "***")[-1500:])


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--firma", type=pathlib.Path, default=FIRMA)
    a.add_argument("--perfiles", type=pathlib.Path, action="append")
    a.add_argument("--zsign", type=pathlib.Path, default=AQUI / "zsign.exe")
    a.add_argument("--ipa", type=pathlib.Path)
    a.add_argument("--salida", type=pathlib.Path)
    a.add_argument("--solo-firmar", action="store_true")
    a = a.parse_args()
    carpetas = a.perfiles or [pathlib.Path.home() / "Downloads", pathlib.Path.home() / "OneDrive" / "Downloads", AQUI]
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        print("1/4  Buscando tu certificado y el perfil del iPad...")
        perfil, datos = buscar_perfil([a.firma, *carpetas])
        p12, clave = preparar_certificado(a.firma, carpetas, datos["DeveloperCertificates"])
        if perfil.parent != a.firma:
            perfil = shutil.move(perfil, a.firma / "segundo-monitor.mobileprovision")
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
