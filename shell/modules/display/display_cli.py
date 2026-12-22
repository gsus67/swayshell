#!/usr/bin/python3
"""Lectura y ajuste de pantallas y distribución de teclado mediante swaymsg.

Subcomandos: status, layout-next, mode NAME WxH@Hz, scale NAME N.
Todo valor recibido se valida antes de llegar a swaymsg; nunca se usa una shell.
Salida: un objeto JSON con "ok" y, si falla, una clave de error de I18n.
"""

import json
import os
import re
import subprocess
import sys

SWAYMSG = "/usr/bin/swaymsg"
TIMEOUT_SECONDS = 5
MAX_OUTPUT_BYTES = 1 << 20
MAX_OUTPUTS = 16
MAX_MODES = 64
MAX_TEXT = 80
MAX_LAYOUTS = 32

NAME_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,40}")
MODE_PATTERN = re.compile(r"\d{3,5}x\d{3,5}(@\d{1,3}(\.\d{1,3})?Hz)?")
SCALE_PATTERN = re.compile(r"(0|[1-9]\d?)(\.\d)?")
SCALE_MIN = 0.5
SCALE_MAX = 4.0
MAX_COORDINATE = 1 << 20
TRANSFORMS = ("normal", "90", "180", "270", "flipped", "flipped-90", "flipped-180", "flipped-270")

ERROR_SWAYMSG = "display.error_swaymsg"
ERROR_USAGE = "display.error_usage"
ERROR_ROOT = "display.error_root"
ERROR_NAME = "display.error_invalid_name"
ERROR_UNKNOWN_OUTPUT = "display.error_unknown_output"
ERROR_MODE = "display.error_invalid_mode"
ERROR_UNKNOWN_MODE = "display.error_unknown_mode"
ERROR_SCALE = "display.error_invalid_scale"


class DisplayError(Exception):
    """Fallo controlado; el mensaje es una clave del catálogo de I18n."""

    def __init__(self, key):
        super().__init__(key)
        self.key = key


def clean_text(value):
    """Texto de terceros (marca, modelo, serie): sin caracteres de control y acotado."""
    if not isinstance(value, str):
        return ""
    return "".join(char for char in value if char.isprintable())[:MAX_TEXT].strip()


def format_mode(mode):
    """Convierte un modo de sway (refresco en mHz) en WxH@Hz, o None si no es válido."""
    if not isinstance(mode, dict):
        return None
    width, height, refresh = mode.get("width"), mode.get("height"), mode.get("refresh", 0)
    for number in (width, height, refresh):
        if type(number) is not int or number < 0:
            return None
    if not 100 <= width <= 99999 or not 100 <= height <= 99999:
        return None
    text = f"{width}x{height}"
    if refresh:
        hertz = f"{refresh / 1000:.3f}".rstrip("0").rstrip(".")
        text += f"@{hertz}Hz"
    return text if MODE_PATTERN.fullmatch(text) else None


def parse_position(rect):
    """Esquina (x, y) de la pantalla en el escritorio, o (None, None) si no es válida."""
    if isinstance(rect, dict):
        position = (rect.get("x"), rect.get("y"))
        if all(type(number) is int and abs(number) <= MAX_COORDINATE for number in position):
            return position
    return None, None


def parse_outputs(data):
    """Pantallas de get_outputs, también las apagadas; ignora entradas mal formadas.

    Las salidas que no son de escritorio (visores) se omiten. Una apagada no tiene modo,
    escala, posición ni rotación: Sway no los describe.
    """
    if not isinstance(data, list):
        raise DisplayError(ERROR_SWAYMSG)
    outputs = []
    for item in data:
        if not isinstance(item, dict) or item.get("non_desktop") is True:
            continue
        name = item.get("name")
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
            continue
        active = item.get("active") is True
        scale, transform = item.get("scale"), item.get("transform")
        x, y = parse_position(item.get("rect")) if active else (None, None)
        modes = []
        for raw in item.get("modes") if isinstance(item.get("modes"), list) else []:
            text = format_mode(raw)
            if text is not None and text not in modes:
                modes.append(text)
            if len(modes) >= MAX_MODES:
                break
        if not active:
            scale, transform, mode = None, "", ""
        else:
            scale = round(float(scale), 2) if type(scale) in (int, float) and 0 < scale < 100 else 1.0
            transform = transform if transform in TRANSFORMS else ""
            mode = format_mode(item.get("current_mode")) or ""
        outputs.append({
            "name": name,
            "make": clean_text(item.get("make")),
            "model": clean_text(item.get("model")),
            "serial": clean_text(item.get("serial")),
            "active": active,
            "mode": mode,
            "scale": scale,
            "x": x,
            "y": y,
            "transform": transform,
            "modes": modes,
        })
        if len(outputs) >= MAX_OUTPUTS:
            break
    return outputs


def parse_keyboard(data):
    """Distribución del primer teclado de get_inputs, o None si no hay ninguno."""
    if not isinstance(data, list):
        raise DisplayError(ERROR_SWAYMSG)
    for item in data:
        if not isinstance(item, dict) or item.get("type") != "keyboard":
            continue
        names = item.get("xkb_layout_names")
        layouts = [clean_text(name) for name in names if isinstance(name, str)][:MAX_LAYOUTS] \
            if isinstance(names, list) else []
        index = item.get("xkb_active_layout_index")
        return {
            "layouts": layouts,
            "active": clean_text(item.get("xkb_active_layout_name")),
            "index": index if type(index) is int and index >= 0 else None,
        }
    return None


def validate_name(name, outputs=None):
    """Valida el formato del nombre y, si se pasan las pantallas, que exista."""
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise DisplayError(ERROR_NAME)
    if outputs is None:
        return name
    for output in outputs:
        if output["name"] == name:
            return output
    raise DisplayError(ERROR_UNKNOWN_OUTPUT)


def validate_mode(mode, output):
    """Valida el formato del modo y que la pantalla lo anuncie."""
    if not isinstance(mode, str) or not MODE_PATTERN.fullmatch(mode):
        raise DisplayError(ERROR_MODE)
    if mode not in output["modes"]:
        raise DisplayError(ERROR_UNKNOWN_MODE)
    return mode


def validate_scale(value):
    """Escala de 0.5 a 4 con un decimal como máximo; devuelve el texto canónico."""
    if not isinstance(value, str) or not SCALE_PATTERN.fullmatch(value):
        raise DisplayError(ERROR_SCALE)
    number = float(value)
    if not SCALE_MIN <= number <= SCALE_MAX:
        raise DisplayError(ERROR_SCALE)
    return f"{number:g}"


def default_executor(argv):
    """Ejecuta swaymsg sin shell y devuelve su salida estándar."""
    try:
        result = subprocess.run(  # noqa: S603 - ruta absoluta, lista de argumentos validados
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise DisplayError(ERROR_SWAYMSG) from None
    if result.returncode != 0 or len(result.stdout) > MAX_OUTPUT_BYTES:
        raise DisplayError(ERROR_SWAYMSG)
    try:
        return result.stdout.decode("utf-8")
    except UnicodeError:
        raise DisplayError(ERROR_SWAYMSG) from None


def query(executor, kind):
    try:
        return json.loads(executor([SWAYMSG, "-r", "-t", kind]))
    except (ValueError, TypeError):
        raise DisplayError(ERROR_SWAYMSG) from None


def command(executor, *words):
    """Envía un comando a sway y exige que todas las respuestas sean correctas."""
    try:
        # "--" cierra las opciones de swaymsg: ninguna palabra puede leerse como opción.
        replies = json.loads(executor([SWAYMSG, "-r", "--", *words]))
    except (ValueError, TypeError):
        raise DisplayError(ERROR_SWAYMSG) from None
    if not isinstance(replies, list) or not replies or any(
        not isinstance(reply, dict) or reply.get("success") is not True for reply in replies
    ):
        raise DisplayError(ERROR_SWAYMSG)


def status(executor):
    outputs = parse_outputs(query(executor, "get_outputs"))
    keyboard = parse_keyboard(query(executor, "get_inputs"))
    return {"ok": True, "outputs": outputs, "keyboard": keyboard}


def run(argv, executor=default_executor):
    """Despacha un subcomando y devuelve el objeto JSON de respuesta."""
    if os.geteuid() == 0:
        raise DisplayError(ERROR_ROOT)
    action, args = (argv[0], argv[1:]) if argv else ("", [])
    if action == "status" and not args:
        return status(executor)
    if action == "layout-next" and not args:
        command(executor, "input", "type:keyboard", "xkb_switch_layout", "next")
        return {"ok": True}
    if action in ("mode", "scale") and len(args) == 2:
        name, value = args
        validate_name(name)
        if action == "scale":
            value = validate_scale(value)
        # Solo se ajusta una pantalla encendida.
        output = validate_name(name, [item for item in status(executor)["outputs"] if item["active"]])
        if action == "mode":
            value = validate_mode(value, output)
        command(executor, "output", name, action, value)
        return {"ok": True}
    raise DisplayError(ERROR_USAGE)


def main(argv=None, executor=default_executor, stdout=None):
    stdout = stdout or sys.stdout
    try:
        result, code = run(sys.argv[1:] if argv is None else argv, executor), 0
    except DisplayError as error:
        result, code = {"ok": False, "error": error.key}, 1
    stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
