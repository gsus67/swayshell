"""Señales de fin enviadas al grupo de un guion de prueba mientras su hijo falso está en marcha."""

import os
import signal
import tempfile
import time
from pathlib import Path

from tests.unit.probe_process import popen_in_group

END_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
SECONDS = 1.5

# Hijo falso: `argv` es carpeta y nombre. Captura Ctrl+C como un gestor de paquetes (SIGTERM y SIGHUP lo
# matan), dice que ha empezado, tarda y deja `.done` solo si llega al final.
FAKE_CHILD = f"""
import signal, sys, time
mark = sys.argv[1] + "/" + sys.argv[2]
signal.signal(signal.SIGINT, lambda *_: None)
open(mark + ".started", "w").close()
time.sleep({SECONDS})
open(mark + ".done", "w").close()
"""


def signal_group(args, ready, signum, timeout=20, **options):
    """Corre `args` en su grupo, le envía `signum` cuando aparece `ready` y devuelve (código, salida)."""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="backslashreplace") as output:
        with popen_in_group(args, stdout=output, stderr=output, **options) as process:
            deadline = time.monotonic() + timeout
            while not Path(ready).exists():
                if process.poll() is not None or time.monotonic() > deadline:
                    output.seek(0)
                    raise AssertionError(f"{ready} nunca apareció: {output.read()}")
                time.sleep(0.01)
            # El grupo, como hace el terminal con Ctrl+C o al cerrarse.
            os.killpg(process.pid, signum)
            status = process.wait(timeout=timeout)
        output.seek(0)
        return status, output.read()
