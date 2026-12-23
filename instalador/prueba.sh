#!/bin/bash
# Comprueba el flujo de firma con un certificado inventado y una app minima.
set -euo pipefail
export MSYS2_ARG_CONV_EXCL='/CN='
Z=$(realpath "$1"); AQUI=$(cd "$(dirname "$0")" && pwd); T=$(mktemp -d); cd "$T"
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 30 -subj "/CN=CA de prueba/O=Prueba/C=US" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -keyout k.pem -out c.csr -subj "/CN=iPhone Distribution: Prueba (AAAAAAAAAA)/OU=AAAAAAAAAA/O=Prueba/C=US" 2>/dev/null
openssl x509 -req -in c.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out c.pem -days 30 2>/dev/null
mkdir -p cred descargas Payload/P.app
openssl pkcs12 -export -inkey k.pem -in c.pem -certfile ca.pem -out cred/d.p12 -passout pass:secreta
echo '{"password":"secreta"}' > cred/datos.json; python -c "import shutil; shutil.make_archive('descargas/cert','zip','cred'); shutil.make_archive('descargas/otro','zip','Payload')"
python - <<'P'
import plistlib,datetime as d,subprocess,struct
der=subprocess.run(["openssl","x509","-in","c.pem","-outform","DER"],capture_output=True,check=True).stdout
n=d.datetime.now()
plistlib.dump({"Name":"Prueba","TeamIdentifier":["AAAAAAAAAA"],"CreationDate":n,"ExpirationDate":n+d.timedelta(9),"DeveloperCertificates":[der],
 "ProvisionedDevices":["x"],"Entitlements":{"application-identifier":"AAAAAAAAAA.com.juanocampo.segundomonitor","com.apple.developer.team-identifier":"AAAAAAAAAA","get-task-allow":False}},open("p.plist","wb"))
plistlib.dump({"CFBundleIdentifier":"com.juanocampo.segundomonitor","CFBundleExecutable":"P","CFBundleName":"P","CFBundleVersion":"1","CFBundleShortVersionString":"1"},open("Payload/P.app/Info.plist","wb"))
# Mach-O arm64 minimo: __TEXT y __LINKEDIT
def seg(n,va,vs,fo,fs,p,secs=b""):
    return struct.pack("<II16sQQQQiiII",0x19,72+len(secs),n,va,vs,fo,fs,p,p,len(secs)//80,0)+secs
sec=struct.pack("<16s16sQQIIIIIIII",b"__text",b"__TEXT",0x100002000,16,0x2000,2,0,0,0x80000400,0,0,0)
c=seg(b"__TEXT",0x100000000,0x4000,0,0x4000,5,sec)+seg(b"__LINKEDIT",0x100004000,0x4000,0x4000,16,1)
open("Payload/P.app/P","wb").write((struct.pack("<IIIIIIII",0xFEEDFACF,0x0100000C,0,2,2,len(c),0,0)+c).ljust(0x4000,b"\0")+b"\0"*16)
import zipfile,os
with zipfile.ZipFile("a.ipa","w") as z:
    for r,_,fs in os.walk("Payload"):
        for f in fs: z.write(os.path.join(r,f))
P
openssl smime -sign -binary -nodetach -in p.plist -signer c.pem -inkey k.pem -outform DER -out descargas/x.mobileprovision
python "$AQUI/instalar.py" --firma firma --perfiles descargas --zsign "$Z" --ipa a.ipa --salida f.ipa --solo-firmar
[ ! -e descargas/cert.zip ] && [ -e descargas/otro.zip ] && [ ! -e descargas/x.mobileprovision ]
rm f.ipa; python "$AQUI/instalar.py" --firma firma --perfiles descargas --zsign "$Z" --ipa a.ipa --salida f.ipa --solo-firmar   # la segunda vez usa lo ya guardado
python - <<'P'
import zipfile
z=zipfile.ZipFile("f.ipa"); n=z.namelist(); print(n)
assert "Payload/P.app/_CodeSignature/CodeResources" in n and "Payload/P.app/embedded.mobileprovision" in n
b=z.read("Payload/P.app/P"); assert b"\xfa\xde\x0c\xc0" in b and b"com.juanocampo.segundomonitor" in b
print("firma de prueba correcta")
P
