"""Dibuja el icono de la app (iPad y Windows)."""
import pathlib
from PIL import Image, ImageDraw

raiz = pathlib.Path(__file__).resolve().parents[1]
S = 4096
i = Image.new("RGB", (S, S), "#F2B705")
d = ImageDraw.Draw(i)
r = lambda *c, rad, **k: d.rounded_rectangle([v * 4 for v in c], rad * 4, **k)
r(150, 250, 700, 640, rad=36, fill="#13171C")   # monitor
r(370, 640, 480, 730, rad=0, fill="#13171C")
r(280, 715, 570, 760, rad=20, fill="#13171C")
r(480, 420, 900, 800, rad=60, fill="#F2B705")   # separacion
r(510, 450, 880, 770, rad=44, fill="#13171C")   # iPad
r(545, 485, 845, 735, rad=14, fill="#FFFFFF")
i = i.resize((1024, 1024), Image.LANCZOS)
i.save(raiz / "ipad/Assets.xcassets/AppIcon.appiconset/icono.png")
i.save(raiz / "pc/icono.ico", sizes=[(n, n) for n in (16, 32, 48, 256)])
