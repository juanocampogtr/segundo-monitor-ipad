@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Instalar Segundo Monitor en el iPad
set PYTHONUTF8=1
if not exist entorno\listo.txt (
  echo Preparando por primera vez. Puede tardar unos minutos...
  py -3 -m venv entorno 2>nul || python -m venv entorno || goto sinpython
  entorno\Scripts\python -m pip install -q --disable-pip-version-check "pymobiledevice3==11.82.0" || goto error
  echo ok> entorno\listo.txt
)
entorno\Scripts\python instalar.py
pause
exit /b
:sinpython
echo No encontre Python. Instalalo desde python.org y vuelve a intentarlo.
:error
echo Algo fallo. Copia lo que dice arriba y enviaselo a Claude.
pause
