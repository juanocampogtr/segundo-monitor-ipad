import subprocess
import sys

subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "gdigrab", "-i", "desktop", "-frames:v", "1", sys.argv[1]], check=True)
