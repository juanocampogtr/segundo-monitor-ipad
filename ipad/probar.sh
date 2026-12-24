#!/bin/bash
# Compila la app, la abre en un iPad simulado y le manda video real desde el programa del PC.
# Se corre desde la raiz del repo, en un Mac con xcodegen y ffmpeg.
set -eo pipefail
(cd ipad && xcodegen generate)
ID=$(xcrun simctl list devices available -j | python3 -c "
import json,sys
d=[x for r,l in json.load(sys.stdin)['devices'].items() if 'iOS' in r for x in l if 'iPad' in x['name']]
print(next((x for x in d if '(A16)' in x['name']), d[0])['udid'])")
xcrun simctl boot $ID && xcrun simctl bootstatus $ID
cd ipad
xcodebuild build-for-testing -project SegundoMonitor.xcodeproj -scheme SegundoMonitor \
  -destination id=$ID -derivedDataPath dd CODE_SIGNING_ALLOWED=NO | grep -E "error|warning: |BUILD|SUCCEEDED|FAILED"
# Cuadro que parpadea arriba a la izquierda, para comprobar tambien la medicion del retraso.
ffmpeg -y -loglevel error -i ../pc/tests/escritorio.mp4 -vf "drawbox=x=40:y=40:w=160:h=160:c=black:t=fill,drawbox=x=40:y=40:w=160:h=160:c=white:t=fill:enable='lt(mod(t,0.8),0.4)'" -c:v libx264 -preset veryfast -crf 20 ../parpadeo.mp4
(cd ../pc && python3 main.py --tcp 127.0.0.1:24680 --prueba ../parpadeo.mp4 --luz 0.083,0.111 --modos --segundos 900 > ../pc.log 2>&1) &
PC=$!
xcrun simctl io $ID recordVideo --codec h264 --force ../sim.mov & VID=$!
xcodebuild test-without-building -project SegundoMonitor.xcodeproj -scheme SegundoMonitor \
  -destination id=$ID -derivedDataPath dd -resultBundlePath ../prueba.xcresult | grep -E "error|Test Case|TEST|Executed" || R=$?
kill -INT $VID; wait $VID || true
exit ${R:-0}
