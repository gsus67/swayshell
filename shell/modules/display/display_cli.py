"""Lectura y ajuste de pantallas y distribución de teclado mediante swaymsg.

Subcomandos: status, layout-next, mode NAME WxH@Hz, scale NAME N, position NAME X Y,
transform NAME VALOR, enable NAME, disable NAME, vrr NAME on|off, move NAME X Y,
rotate NAME 0|90|180|270, apply JSON, apply-save JSON, restore JSON, save, rescue,
brightness, brightness-set backlight|ddc REF PERCENT, scenes, scene-save NOMBRE [replace], scene-delete NOMBRE,
scene-apply NOMBRE.
`vrr` (sincronización adaptable) responde "unsupported" si la salida no la admite; no es un error.
Si falla otra cosa (otra pantalla, el modo o una lectura), sí lo es. `enable` busca sitio a la pantalla
para que no pise a otra.
`move` y `rotate` calculan la posición de todas las pantallas encendidas: sin huecos y desde 0 0
(Xwayland puede fallar con coordenadas negativas).
`apply` rechaza la orden entera si algo no cuadra; `restore` y `apply-save`, con los que el
panel repone al cerrarse, omiten las pantallas ausentes o apagadas y reponen el resto.
Una entrada de JSON puede llevar `make`, `model` y `serial` tal como los da `status`: si en el
conector hay otro monitor, `apply` la trata como ausente y `restore` y `apply-save` la omiten.
`mode`, `scale`, `position`, `move`, `rotate`, `enable`, `disable` y `vrr` admiten al final esos tres
datos como objeto JSON y, con otro monitor en el conector, no ordenan nada.
Todo valor recibido se valida antes de llegar a swaymsg; nunca se usa una shell.
Cada cambio de pantalla se verifica releyendo get_outputs; si falla, se restaura el
estado anterior. Nunca se apaga la última pantalla con imagen. Los cambios son en vivo;
solo `save` y `apply-save` (que repone como `restore` y, si se cumple, guarda) escriben el
bloque gestionado de outputs.conf, y `scene-save` y `scene-delete`, el archivo de escenas.
`rescue` enciende las pantallas si la configuración ha dejado apagadas todas.
Las escenas son disposiciones con nombre: `scene-save` guarda la actual (cada monitor, por marca, modelo y
serie antes que por conector) en display-scenes.json, en el perfil del usuario y con escritura atómica.
`scene-apply` la repone como `apply`, solo en las pantallas que difieren; si falta un monitor encendido de
la escena, no ordena nada, y si ya está tal cual, responde `unchanged`. Una escena es la disposición
entera: un monitor encendido que no figura en ella (conectado después de guardarla) se apaga, para que no
quede encima de otro. `scene-save` con un nombre que ya existe falla con `display.error_scene_exists`
(se comprueba con el cerrojo tomado) y no toca nada; solo lo sustituye con `replace` tras el nombre, que
el panel manda cuando el usuario lo confirma. El nombre se normaliza a NFC (la misma «é» compuesta o descompuesta es la misma escena).
`scenes` lista los nombres sin depender de Sway: si no se pueden leer las pantallas, `missing`, `lit`
(los monitores que la escena deja encendidos) y `monitors` (las identidades de las pantallas con las que
calculó la lista) son null (se desconocen) y la escena se puede aplicar o borrar igualmente desde la línea
de órdenes. `scene-apply` lee la escena con el cerrojo de pantallas ya
tomado: un `scene-save` o `scene-delete` simultáneo no deja aplicar una versión vieja o borrada.
`brightness` lee el brillo de las pantallas encendidas: la interna (eDP, LVDS, DSI) con brightnessctl y las
externas por DDC/CI con ddcutil, sin root ni cambios de grupos: si el usuario no puede abrir los buses
i2c de una tarjeta de vídeo, lo dice (`state`) y no intenta elevar. Cada panel interno usa la
retroiluminación que el núcleo cuelga de su conector; con varios paneles, el que no tiene la suya queda sin
control. Solo se ejecuta al abrir el panel, nunca al arrancar.
`brightness-set` recibe el `kind` y el `ref` (dispositivo o bus i2c) que dio `brightness`. Las dos órdenes
se excluyen entre sí (`brightness_lock`), también las lanzadas sueltas al cerrar el panel.
Salida: un objeto JSON con "ok" y, si falla, una clave de error de I18n ("warnings" es
la lista de claves de los avisos sobre algo que sí se ha hecho).
"""

import fcntl
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import time
import unicodedata
from contextlib import contextmanager, suppress
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell import outputs_config, sway_reload
from swayshell.config import xdg_dir
from swayshell.sway_config import (
    ConfigBusy,
    config_lock,
    expand_config,
    file_version,
    write_file,
)

SWAYMSG = "/usr/bin/swaymsg"
BRIGHTNESSCTL = "/usr/bin/brightnessctl"
DDCUTIL = "/usr/bin/ddcutil"
TIMEOUT_SECONDS = 5
MAX_OUTPUT_BYTES = 1 << 20
# La configuración principal y sus includes que `save` llega a revisar.
MAX_REVIEW_BYTES = 1 << 20
MAX_OUTPUTS = 16
MAX_MODES = 64
MAX_TEXT = 80
MAX_LAYOUTS = 32
MAX_SCENES = 16
SCENES_FILE = "display-scenes.json"
# Caben todas las pantallas con la identidad más larga (tres textos de MAX_TEXT en UTF-8).
MAX_LAYOUT_BYTES = 32768
# Sway responde antes de aplicar la configuración (la aplaza unos 10 ms): se espera antes
# de la primera lectura y se relee unas pocas veces.
SETTLE_SECONDS = 0.1
VERIFY_ATTEMPTS = 5
VERIFY_DELAY_SECONDS = 0.2

# La detección de ddcutil recorre todos los buses: tarda más que una lectura.
DETECT_TIMEOUT_SECONDS = 20
# Lo que una orden de brillo espera a que acabe otra: la lectura más larga con los plazos agotados
# (swaymsg, detect y, por cada pantalla, brightnessctl o getvcp).
BRIGHTNESS_LOCK_SECONDS = TIMEOUT_SECONDS + DETECT_TIMEOUT_SECONDS + MAX_OUTPUTS * TIMEOUT_SECONDS
# Las señales con las que se para una orden de brillo: el panel manda SIGTERM al cerrarse.
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
MAX_I2C_BUSES = 64
MAX_BACKLIGHTS = 16
I2C_DEV_DIR = Path("/dev")
I2C_SYS_DIR = Path("/sys/class/i2c-dev")
BACKLIGHT_SYS_DIR = Path("/sys/class/backlight")
# La regla udev de ddcutil (ATTRS{class}=="0x03*") da acceso (uaccess) a los buses con algún ancestro de la
# clase PCI de vídeo, sea cual sea su subclase e interfaz.
VIDEO_CLASS = re.compile(r"0x03[0-9a-f]{4}", re.ASCII)
MAX_SYSFS_ANCESTORS = 8
CONNECTOR_DIR = re.compile(r"card\d+-([A-Za-z0-9._:-]{1,40})", re.ASCII)
INTERNAL_PATTERN = re.compile(r"(eDP|LVDS|DSI)-\d{1,3}", re.ASCII)
DEVICE_PATTERN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", re.ASCII)
BUS_PATTERN = re.compile(r"\d{1,3}", re.ASCII)
PERCENT_PATTERN = re.compile(r"\d{1,3}", re.ASCII)
DETECT_BUS = re.compile(r"^\s+I2C bus:\s+/dev/i2c-(\d{1,3})\s*$", re.MULTILINE | re.ASCII)
DETECT_CONNECTOR = re.compile(r"^\s+DRM[_ ]connector:\s+card\d+-([A-Za-z0-9._:-]{1,40})\s*$", re.MULTILINE | re.ASCII)
# Lectura de `ddcutil getvcp 10` sin --brief:
# «VCP code 0x10 (Brightness): current value = 30, max value = 100».
BRIGHTNESS_VCP = re.compile(r"current value =\s*(\d{1,5}),\s*max value =\s*(\d{1,5})", re.ASCII)
# Respuesta de `getvcp 10` cuando el monitor no tiene ese control (sale con código distinto de 0).
# Con --brief ddcutil escribe «VCP 10 ERR» ante cualquier error, no solo ante este: no se usa.
UNSUPPORTED_VCP = re.compile(r"Unsupported feature code", re.ASCII)
NAME_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,40}")
# El nombre de una escena es texto del usuario: sin barras ni nada que se lea como ruta u opción.
# Una letra o un dígito de cualquier idioma (nunca «_»), y los signos y el espacio que se admiten entre ellos.
# Base de un nombre: solo letras (categorías Unicode L*) y dígitos decimales (Nd); los demás numéricos
# («½», «①», «Ⅻ», «²») no lo son. Las marcas combinantes (la tilde suelta, la vocal de «हिन्दी») y los
# unidores de ancho cero (U+200C, U+200D) los acepta scene_name_ok() solo en su sitio.
SCENE_JOINERS = "\u200c\u200d"
# Puntos sin glifo que la categoría deja pasar como letra (Lo: los rellenos Hangul U+115F, U+1160, U+3164 y
# U+FFA0) o como marca (Mn): los Default_Ignorable_Code_Point (U+034F, U+17B4-17B5, U+180B-180D y U+180F,
# los selectores de variación U+FE00-FE0F y U+E0100-E01EF) y los demás que son solo control o relleno
# (el relleno khitan U+16FE4 y los unidores U+2D7F de tifinagh y U+1107F de numeración brahmi). No se ven, así
# que no cuentan como base ni como marca de un nombre. U+200C y U+200D, también ignorables, son SCENE_JOINERS.
SCENE_INVISIBLE = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2D7F, 0x2D7F),
                   (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0x1107F, 0x1107F), (0x16FE4, 0x16FE4),
                   (0xE0100, 0xE01EF))
SCENE_SEPARATORS = " .()+-"
SCENE_NAME_MAX = 40
# Marcas combinantes seguidas que admite una letra o un dígito: cubre las escrituras reales (vietnamita 2,
# tailandés 3, hebreo con puntos y acento 4, tibetano apilado) y deja fuera el texto «zalgo» apilado.
SCENE_MARKS_MAX = 4
MODE_PATTERN = re.compile(r"\d{3,5}x\d{3,5}(@\d{1,3}(\.\d{1,3})?Hz)?", re.ASCII)
SCALE_PATTERN = re.compile(r"(0|[1-9]\d?)(\.\d{1,2})?", re.ASCII)
COORDINATE_PATTERN = re.compile(r"-?(0|[1-9]\d{0,6})", re.ASCII)
SCALE_MIN = 0.5
SCALE_MAX = 4.0
# Sway ajusta la escala a múltiplos de 1/120 y aquí se lee con dos decimales.
SCALE_TOLERANCE = 0.011
MAX_COORDINATE = 1 << 20
TRANSFORMS = ("normal", "90", "180", "270", "flipped", "flipped-90", "flipped-180", "flipped-270")
# Qué monitor es, además de en qué conector está; no se ordena nada con ello.
IDENTITY_KEYS = ("make", "model", "serial")
SETTING_KEYS = frozenset(("active", "mode", "scale", "transform", "x", "y", "vrr"))
ENTRY_KEYS = SETTING_KEYS.union(("name",), IDENTITY_KEYS)
ANGLES = ("0", "90", "180", "270")
# Los giros de un cuarto de vuelta intercambian el ancho y el alto.
SIDEWAYS = frozenset(("90", "270", "flipped-90", "flipped-270"))

ERROR_SWAYMSG = "display.error_swaymsg"
ERROR_USAGE = "display.error_usage"
ERROR_ROOT = "display.error_root"
ERROR_NAME = "display.error_invalid_name"
ERROR_UNKNOWN_OUTPUT = "display.error_unknown_output"
ERROR_MODE = "display.error_invalid_mode"
ERROR_UNKNOWN_MODE = "display.error_unknown_mode"
ERROR_SCALE = "display.error_invalid_scale"
ERROR_POSITION = "display.error_invalid_position"
ERROR_TRANSFORM = "display.error_invalid_transform"
ERROR_LAYOUT = "display.error_invalid_layout"
ERROR_LAST_OUTPUT = "display.error_last_output"
ERROR_NOT_APPLIED = "display.error_not_applied"
ERROR_RESTORE = "display.error_restore"
ERROR_BUSY = "display.error_busy"
ERROR_NO_IMAGE = "display.error_no_image"
ERROR_NOT_INCLUDED = "display.error_not_included"
ERROR_CONFIG_UNREADABLE = "display.error_config_unreadable"
ERROR_CONFIG_TOO_LARGE = "display.error_config_too_large"
ERROR_OUTPUTS_FILE = "display.error_outputs_file"
ERROR_CONFIG_INVALID = "display.error_config_invalid"
ERROR_UNCHECKED = "display.error_unchecked"
ERROR_SCENE_NAME = "display.error_invalid_scene"
ERROR_SCENE_UNKNOWN = "display.error_scene_unknown"
ERROR_SCENE_EXISTS = "display.error_scene_exists"
ERROR_SCENE_MISSING = "display.error_scene_missing"
ERROR_SCENE_FILE = "display.error_scenes_file"
ERROR_SCENE_LIMIT = "display.error_scenes_limit"
ERROR_RESTORE_FILE = "display.error_restore_file"
ERROR_UNREVERTED = "display.error_unreverted"
ERROR_BRIGHTNESS = "display.error_brightness"
ERROR_BRIGHTNESS_MISSING = "display.error_brightness_missing"
ERROR_BRIGHTNESS_DENIED = "display.error_brightness_denied"
WARN_USER_OUTPUTS = "display.warn_user_outputs"
WARN_UNCHECKED = "display.warn_unchecked"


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


def parse_rect(rect):
    """(x, y, ancho, alto) lógicos en el escritorio; None en la esquina o el tamaño no válidos."""
    if not isinstance(rect, dict):
        rect = {}
    position, size = (rect.get("x"), rect.get("y")), (rect.get("width"), rect.get("height"))
    if not all(type(number) is int and abs(number) <= MAX_COORDINATE for number in position):
        position = None, None
    if not all(type(number) is int and 0 < number <= MAX_COORDINATE for number in size):
        size = None, None
    return (*position, *size)


def parse_outputs(data):
    """Pantallas de get_outputs, también las apagadas; ignora entradas mal formadas.

    Las salidas que no son de escritorio (visores) se omiten. Una apagada no tiene modo,
    escala, posición ni rotación: Sway no los describe. `power` indica si da imagen: una
    activa puede no darla (`output … power off`).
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
        x, y, width, height = parse_rect(item.get("rect") if active else None)
        modes = []
        for raw in item.get("modes") if isinstance(item.get("modes"), list) else []:
            text = format_mode(raw)
            if text is not None and text not in modes:
                modes.append(text)
            if len(modes) >= MAX_MODES:
                break
        # Sway no dice si la pantalla admite la sincronización adaptable: solo si está activa.
        # Sin ese dato (salida apagada, sin el campo) `vrr` es None y no se puede cambiar.
        sync = item.get("adaptive_sync_status")
        vrr = {"enabled": True, "disabled": False}.get(sync) if active and isinstance(sync, str) else None
        if not active:
            scale, exact, transform, mode = None, None, "", ""
        else:
            number = float(scale) if type(scale) in (int, float) and 0 < scale < 100 else 1.0
            # La redondeada es la que se muestra; la exacta, la que se repone al revertir.
            scale, exact = round(number, 2), round(number, 6)
            transform = transform if transform in TRANSFORMS else ""
            mode = format_mode(item.get("current_mode")) or ""
        outputs.append({
            "name": name,
            "make": clean_text(item.get("make")),
            "model": clean_text(item.get("model")),
            "serial": clean_text(item.get("serial")),
            "active": active,
            "power": active and item.get("power") is not False,
            "mode": mode,
            "scale": scale,
            "exact_scale": exact,
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "transform": transform,
            "vrr": vrr,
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
    """Escala de 0.5 a 4 con dos decimales como máximo; devuelve el texto canónico."""
    if not isinstance(value, str) or not SCALE_PATTERN.fullmatch(value):
        raise DisplayError(ERROR_SCALE)
    number = float(value)
    if not SCALE_MIN <= number <= SCALE_MAX:
        raise DisplayError(ERROR_SCALE)
    return f"{number:g}"


def validate_coordinate(value):
    """Coordenada entera escrita en texto; devuelve el número."""
    if isinstance(value, str) and COORDINATE_PATTERN.fullmatch(value):
        number = int(value)
        if abs(number) <= MAX_COORDINATE:
            return number
    raise DisplayError(ERROR_POSITION)


def validate_transform(value):
    """Rotación o reflejo de la lista cerrada de Sway."""
    if not isinstance(value, str) or value not in TRANSFORMS:
        raise DisplayError(ERROR_TRANSFORM)
    return value


def unique_keys(pairs):
    """Objeto JSON sin claves repetidas."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DisplayError(ERROR_LAYOUT)
    return result


def valid_identity(value):
    return isinstance(value, str) and len(value) <= MAX_TEXT


def validate_entry(entry):
    """Comprueba tipos y rangos de una pantalla de la disposición, sin consultar a Sway."""
    if (not isinstance(entry, dict) or "name" not in entry or not SETTING_KEYS.intersection(entry)
            or not ENTRY_KEYS.issuperset(entry)):
        raise DisplayError(ERROR_LAYOUT)
    validate_name(entry["name"])
    if not all(valid_identity(entry[key]) for key in IDENTITY_KEYS if key in entry):
        raise DisplayError(ERROR_LAYOUT)
    if "active" in entry and type(entry["active"]) is not bool:
        raise DisplayError(ERROR_LAYOUT)
    # De una pantalla que se apaga no se describe nada más.
    if entry.get("active") is False and len(SETTING_KEYS.intersection(entry)) != 1:
        raise DisplayError(ERROR_LAYOUT)
    if "mode" in entry and (not isinstance(entry["mode"], str) or not MODE_PATTERN.fullmatch(entry["mode"])):
        raise DisplayError(ERROR_MODE)
    if "scale" in entry:
        scale = entry["scale"]
        if type(scale) not in (int, float) or not SCALE_MIN <= scale <= SCALE_MAX:
            raise DisplayError(ERROR_SCALE)
        # Dos decimales, o un paso de 1/120 como los de Sway, que es lo que da `exact_scale`.
        if round(scale, 2) != scale and abs(scale * 120 - round(scale * 120)) > 1e-3:
            raise DisplayError(ERROR_SCALE)
    if "transform" in entry:
        validate_transform(entry["transform"])
    if "x" in entry or "y" in entry:
        for axis in ("x", "y"):
            number = entry.get(axis)
            if type(number) is not int or abs(number) > MAX_COORDINATE:
                raise DisplayError(ERROR_POSITION)
    if "vrr" in entry and type(entry["vrr"]) is not bool:
        raise DisplayError(ERROR_LAYOUT)
    return entry


def parse_layout(text):
    """Disposición completa: lista JSON de pantallas, estricta y acotada."""
    if not isinstance(text, str) or len(text.encode("utf-8", "replace")) > MAX_LAYOUT_BYTES:
        raise DisplayError(ERROR_LAYOUT)
    try:
        data = json.loads(text, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise DisplayError(ERROR_LAYOUT) from None
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_OUTPUTS:
        raise DisplayError(ERROR_LAYOUT)
    entries = [validate_entry(entry) for entry in data]
    if len({entry["name"] for entry in entries}) != len(entries):
        raise DisplayError(ERROR_LAYOUT)
    return entries


def parse_identity(text):
    """El monitor que nombra una orden de una pantalla: {make, model, serial}, estricto y acotado."""
    if len(text.encode("utf-8", "replace")) > MAX_LAYOUT_BYTES:
        raise DisplayError(ERROR_LAYOUT)
    try:
        data = json.loads(text, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise DisplayError(ERROR_LAYOUT) from None
    if not isinstance(data, dict) or set(data) != set(IDENTITY_KEYS) or not all(map(valid_identity, data.values())):
        raise DisplayError(ERROR_LAYOUT)
    return data


def default_executor(argv):
    """Ejecuta swaymsg sin shell y devuelve su salida estándar."""
    try:
        result = subprocess.run(  # noqa: S603 - absolute path, validated argument list, no shell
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


def read_outputs(executor):
    """Pantallas actuales y lo que hace falta además para restaurarlas.

    Devuelve las pantallas, la escala sin redondear de cada una y los nombres de las que usan
    un modo que no anuncian (solo se repone con `--custom`).
    """
    return describe(query(executor, "get_outputs"))


def describe(data):
    """Lo mismo que read_outputs, a partir de una respuesta de get_outputs ya leída."""
    outputs = parse_outputs(data)
    named = [item for item in data if isinstance(item, dict) and isinstance(item.get("name"), str)]
    scales = {
        item["name"]: item["scale"] for item in named
        if type(item.get("scale")) in (int, float) and 0 < item["scale"] < 100
    }
    # Contra la lista completa de Sway, no la acotada que se muestra.
    custom = {
        item["name"] for item in named
        if format_mode(item.get("current_mode")) not in map(
            format_mode, item["modes"] if isinstance(item.get("modes"), list) else [])
    }
    return outputs, scales, custom


def matches(outputs, wanted):
    """Indica si las pantallas tienen los valores pedidos ({nombre: {campo: valor}})."""
    found = {output["name"]: output for output in outputs}
    for name, fields in wanted.items():
        current = found.get(name)
        if current is None:
            return False
        for key, value in fields.items():
            if key == "scale":
                if current["scale"] is None or abs(current["scale"] - value) > SCALE_TOLERANCE:
                    return False
            elif current[key] != value:
                return False
    return True


def wait_for(executor, predicate):
    """Relee las pantallas, un número acotado de veces, hasta que cumplan la condición."""
    for attempt in range(VERIFY_ATTEMPTS):
        # Sin la primera espera se leería el estado anterior a lo que se acaba de ordenar.
        time.sleep(VERIFY_DELAY_SECONDS if attempt else SETTLE_SECONDS)
        if predicate(read_outputs(executor)[0]):
            return True
    return False


def disable_output(executor, name, leaving):
    """Apaga una pantalla solo si en ese momento otra, que no se vaya a apagar, da imagen.

    `leaving` son todas las que se apagan en este cambio, incluida `name`.
    """
    def another_lit(outputs):
        return any(output["power"] and output["name"] not in leaving for output in outputs)

    if not wait_for(executor, another_lit):
        raise DisplayError(ERROR_LAST_OUTPUT)
    command(executor, "output", name, "disable")


def settings_words(values):
    """Palabras de Sway para modo, escala, rotación y posición ya validados."""
    words = []
    for key in ("mode", "scale", "transform"):
        if key in values:
            value = values[key]
            words += [key, value if isinstance(value, str) else f"{value:.6g}"]
    if "x" in values:
        words += ["position", str(values["x"]), str(values["y"])]
    if "vrr" in values:
        words += ["adaptive_sync", "on" if values["vrr"] else "off"]
    return words


def restore(executor, before, scales, custom, touched):
    """Devuelve las pantallas al estado anterior; indica si se ha comprobado.

    Se restauran los ajustes de las pantallas tocadas y la posición de todas las que estaban
    encendidas, porque Sway recoloca las que no tienen posición fija. De las no tocadas que
    daban imagen se comprueba además que la dan con el mismo modo.
    """
    wanted = {}
    for output in before:
        name = output["name"]
        if not output["active"]:
            if name in touched:
                wanted[name] = {"active": False}
            continue
        fields = {"active": True}
        if output["power"]:
            fields["power"] = True
        if output["x"] is not None:
            fields.update(x=output["x"], y=output["y"])
        if name in touched:
            fields["scale"] = output["scale"]
            for key in ("mode", "transform"):
                if output[key]:
                    fields[key] = output[key]
            if output["vrr"] is not None:
                fields["vrr"] = output["vrr"]
        wanted[name] = fields
    # Primero se encienden y ajustan las que estaban encendidas; apagar va al final.
    for name, fields in wanted.items():
        if not fields["active"]:
            continue
        values = dict(fields)
        if "scale" in values:
            values["scale"] = scales.get(name, values["scale"])
        words = (["enable"] if name in touched else []) + settings_words(values)
        if name in custom and "mode" in values:
            # Sin --custom, Sway cambiaría el modo por el anunciado más parecido.
            words.insert(words.index("mode") + 1, "--custom")
        if words:
            try:
                command(executor, "output", name, *words)
            except DisplayError:
                pass  # La comprobación final decide si la restauración se completó.
    leaving = [name for name, fields in wanted.items() if not fields["active"]]
    for name in leaving:
        try:
            disable_output(executor, name, leaving)
        except DisplayError:
            pass  # La comprobación final decide si la restauración se completó.
    # El modo de las no tocadas solo se comprueba: ordenarlo les fijaría una configuración
    # que no se pidió.
    for output in before:
        if output["power"] and output["name"] not in touched and output["mode"]:
            wanted[output["name"]]["mode"] = output["mode"]
    try:
        return wait_for(executor, lambda outputs: matches(outputs, wanted))
    except DisplayError:
        return False


@contextmanager
def output_lock():
    """Un cambio de pantallas cada vez: dos apagados simultáneos no dejan todo a oscuras."""
    try:
        # Cerrojo sobre este mismo archivo, abierto solo para lectura: no se crea nada.
        with open(__file__, "rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
    except OSError:
        raise DisplayError(ERROR_SWAYMSG) from None


def lock_expired(signum, frame):
    raise TimeoutError


def stop_requested(signum, frame):
    """Convierte la señal en una salida que deja a `subprocess.run` matar y esperar a su herramienta."""
    # Una segunda señal no debe cortar esa espera.
    for other in STOP_SIGNALS:
        signal.signal(other, signal.SIG_IGN)
    raise SystemExit(128 + signum)


@contextmanager
def brightness_lock():
    """Una lectura o escritura del brillo cada vez: una lectura no cae en medio de otra orden.

    Cerrojo sobre el directorio del módulo, abierto solo para lectura: no se crea nada, y no es el de
    `output_lock`, así que un monitor lento no detiene los cambios de pantallas. La espera es bloqueante
    (respeta mejor el orden de llegada que reintentar) y la corta una alarma. Con el cerrojo tomado, las
    señales de parada no lo sueltan hasta que la herramienta en marcha haya terminado.
    """
    descriptor = None
    try:
        try:
            descriptor = os.open(os.path.dirname(os.path.abspath(__file__)), os.O_RDONLY | os.O_DIRECTORY)
            previous = signal.signal(signal.SIGALRM, lock_expired)
            try:
                signal.setitimer(signal.ITIMER_REAL, BRIGHTNESS_LOCK_SECONDS)
                fcntl.flock(descriptor, fcntl.LOCK_EX)
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
                signal.signal(signal.SIGALRM, previous)
        except OSError:
            raise DisplayError(ERROR_BRIGHTNESS) from None
        previous_handlers = {}
        try:
            for signum in STOP_SIGNALS:
                if signal.getsignal(signum) != signal.SIG_IGN:
                    previous_handlers[signum] = signal.signal(signum, stop_requested)
            yield
        except SystemExit:
            # Si la señal cayó al arrancar una herramienta, `subprocess.run` no llegó a tenerla: se espera.
            with suppress(ChildProcessError):
                while True:
                    os.wait()
            raise
        finally:
            for signum, handler in previous_handlers.items():
                signal.signal(signum, handler)
    finally:
        if descriptor is not None:
            os.close(descriptor)


def same_monitor(entry, output):
    """Indica si `output` es el monitor de `entry`; lo que esta no diga de él no se compara."""
    return all(entry.get(key, output[key]) == output[key] for key in IDENTITY_KEYS)


def plan_layout(entries, before):
    """Contrasta las entradas con las pantallas actuales, sin cambiar nada.

    Devuelve los comandos de ajuste por pantalla, las que se apagan, los valores a comprobar
    y si alguna de las que ya dan imagen sigue encendida.
    """
    known = {output["name"]: output for output in before}
    configure, disable, wanted, lighting = {}, [], {}, set()
    for entry in entries:
        name = entry["name"]
        output = known.get(name)
        if output is None or not same_monitor(entry, output):
            raise DisplayError(ERROR_UNKNOWN_OUTPUT)
        if entry.get("active") is False:
            wanted[name] = {"active": False}
            if output["active"]:
                disable.append(name)
            continue
        # Solo se ajusta una pantalla encendida o que se enciende a la vez.
        if not output["active"] and "active" not in entry:
            raise DisplayError(ERROR_UNKNOWN_OUTPUT)
        if "mode" in entry:
            validate_mode(entry["mode"], output)
        values = {key: value for key, value in entry.items() if key in SETTING_KEYS and key != "active"}
        wanted[name] = {"active": True, **values}
        words = settings_words(values)
        # Una activa sin imagen también se enciende: Sway reintenta su configuración.
        if entry.get("active") is True and not output["power"]:
            lighting.add(name)
            words.insert(0, "enable")
        if words:
            configure[name] = words
    # Una activa sin imagen no cuenta: ajustarla no la enciende.
    lit = {name for name, output in known.items() if output["power"]} - set(disable)
    if disable and not lit and not lighting:
        raise DisplayError(ERROR_LAST_OUTPUT)
    # Si la gráfica no admite la combinación, Sway responde bien aunque cambie el modo de una
    # pantalla o la deje sin imagen, figure o no en la petición: hay que comprobar ambas cosas.
    for name in lit | lighting:
        wanted.setdefault(name, {})["power"] = True
    for name in lit:
        if known[name]["mode"]:
            wanted[name].setdefault("mode", known[name]["mode"])  # Manda el modo pedido.
    return configure, disable, wanted, bool(lit)


def geometry(outputs):
    """{nombre: [x, y, ancho, alto]} de las pantallas encendidas que Sway sitúa."""
    return {
        output["name"]: [output["x"], output["y"], output["width"], output["height"]]
        for output in outputs
        if output["active"] and output["x"] is not None and output["width"] is not None
    }


def shares(first, second, axis):
    """Indica si dos rectángulos [x, y, ancho, alto] coinciden en un tramo de ese eje."""
    return first[axis] < second[axis] + second[axis + 2] and second[axis] < first[axis] + first[axis + 2]


def overlapping(first, second):
    """Indica si dos rectángulos se pisan."""
    return shares(first, second, 0) and shares(first, second, 1)


def touching(first, second):
    """Indica si comparten un tramo de borde."""
    return any(shares(first, second, 1 - axis)
               and (first[axis] + first[axis + 2] == second[axis] or second[axis] + second[axis + 2] == first[axis])
               for axis in (0, 1))


def sides(rect, anchor):
    """Los lados de `anchor`, como (eje, si es el final), en los que `rect` queda por entero."""
    return {(axis, after) for axis in (0, 1) for after in (False, True)
            if (rect[axis] >= anchor[axis] + anchor[axis + 2] if after
                else rect[axis] + rect[axis + 2] <= anchor[axis])}


def compact(rects):
    """Quita los huecos entre pantallas y lleva la disposición a 0 0."""
    for axis in (0, 1):
        ordered = sorted(rects.values(), key=lambda rect: rect[axis])
        end = shift = ordered[0][axis]
        for rect in ordered:
            start = rect[axis]
            shift += max(0, start - end)
            end = max(end, start + rect[axis + 2])
            rect[axis] = start - shift


def attach(rect, parent, old, old_parent):
    """Pega `rect` a `parent` por el lado por el que tocaba a `old_parent`, con el mismo desfase."""
    for axis in (0, 1):
        if not shares(old, old_parent, 1 - axis):
            continue
        if old[axis] == old_parent[axis] + old_parent[axis + 2]:
            rect[axis] = parent[axis] + parent[axis + 2]
        elif old[axis] + old[axis + 2] == old_parent[axis]:
            rect[axis] = parent[axis] - rect[axis + 2]
        else:
            continue
        rect[1 - axis] = parent[1 - axis] + old[1 - axis] - old_parent[1 - axis]
        return


def snug(rect, others):
    """Posiciones que pegan `rect` a una de `others`, moviéndolo lo menos posible."""
    for other in others:
        for axis in (0, 1):
            cross = 1 - axis
            low, high = sorted((other[cross], other[cross] + other[cross + 2] - rect[cross + 2]))
            for edge in (other[axis] - rect[axis + 2], other[axis] + other[axis + 2]):
                spot = list(rect)
                spot[axis] = edge
                if not shares(spot, other, cross):
                    spot[cross] = min(max(spot[cross], low), high)
                yield spot


def stacks(rects, before, root):
    """{nombre: las que se mueven con ella}: superpuestas que, con su desfase, siguen pisándose.

    No entra en un grupo la que, con ese desfase, pisaría a otra de él a la que no pisaba.
    El grupo de `root` se forma primero.
    """
    def kept(name):
        return [*before[name][:2], *rects[name][2:]]

    def stacked(first, second):
        return overlapping(before[first], before[second]) and overlapping(kept(first), kept(second))

    def fits(name, group):
        return all(overlapping(before[name], before[member]) or not overlapping(kept(name), kept(member))
                   for member in group)

    groups = {}
    for name in sorted(rects, key=lambda other: other != root):
        if name in groups:
            continue
        group = [name]
        for member in group:
            for other in rects:
                if other not in groups and other not in group and stacked(member, other) and fits(other, group):
                    group.append(other)
        groups.update(dict.fromkeys(group, group))
    return groups


def settle(rects, before, name, current, group, placed):
    """Si el grupo de `current` pisa a una ya colocada o queda suelto, lo lleva entero al sitio libre más cercano.

    Se prefiere dejar a `current` en el mismo lado de `name`, aquella de la que parte el recorrido.
    """
    def shifted(right, down):
        return {member: [rects[member][0] + right, rects[member][1] + down, *rects[member][2:]]
                for member in group}

    def clashes(spots):
        # Las superpuestas a propósito siguen así.
        return any(overlapping(spot, rects[other]) and not overlapping(before[member], before[other])
                   for member, spot in spots.items() for other in placed)

    if not clashes(shifted(0, 0)) and any(
            touching(rects[member], rects[other]) or overlapping(rects[member], rects[other])
            for member in group for other in placed):
        return
    kept = sides(before[current], before[name])
    anchors = [rects[other] for other in placed]
    candidates = (shifted(spot[0] - rects[member][0], spot[1] - rects[member][1])
                  for member in group for spot in snug(rects[member], anchors))
    # Siempre hay sitio libre: a la derecha de la que más a la derecha llega.
    best = min((spots for spots in candidates if not clashes(spots)),
               key=lambda spots: (not kept <= sides(spots[current], rects[name]),
                                  abs(spots[current][0] - rects[current][0])
                                  + abs(spots[current][1] - rects[current][1])))
    for member, spot in best.items():
        rects[member][:] = spot


def rejoin(rects, before, root):
    """Recoloca las demás a partir de `root`, sin solapes ni pantallas sueltas.

    Cada vecina se vuelve a pegar por el mismo lado a la que tocaba en `before`; las superpuestas
    conservan su desfase, que manda sobre el simple contacto.
    """
    groups = stacks(rects, before, root)
    placed = list(groups[root])
    pending = sorted((other for other in rects if other not in placed), key=lambda other: rects[other][:2])
    while pending:
        current, parent = next(((other, anchor) for other in pending for anchor in placed
                                if touching(before[other], before[anchor])), (pending[0], None))
        if parent is not None:
            attach(rects[current], rects[parent], before[current], before[parent])
        group = groups[current]
        for member in group:
            rects[member][:2] = [rects[current][axis] + before[member][axis] - before[current][axis]
                                 for axis in (0, 1)]
        settle(rects, before, root, current, group, placed)
        placed += group
        pending = [other for other in pending if other not in group]


def resize(rects, name, width, height):
    """Cambia el tamaño de una pantalla y recoloca las demás sin solapes ni pantallas sueltas."""
    before = {other: list(rect) for other, rect in rects.items()}
    rects[name][2:] = width, height
    rejoin(rects, before, name)


def rotated(current, angle):
    """El `transform` de Sway para ese ángulo, conservando el volteo actual."""
    if current.startswith("flipped"):
        return "flipped" if angle == "0" else f"flipped-{angle}"
    return "normal" if angle == "0" else angle


def arrangement(action, name, value, identity):
    """Entradas de `move` o `rotate`, calculadas con las pantallas leídas bajo el cerrojo.

    Con `move`, `value` es (x, y). Ambas dejan la disposición sin huecos y empezando en 0 0:
    así un monitor llevado a la izquierda o arriba de los demás no deja coordenadas negativas.
    Si `move` no cambia la posición de ninguna pantalla, no devuelve entradas.
    """
    def entries(outputs, _data=None):
        rects = geometry(outputs)
        placed = {other: rect[:2] for other, rect in rects.items()}
        shown = next((output for output in outputs if output["name"] == name), None)
        if name not in rects or not same_monitor(identity, shown):
            raise DisplayError(ERROR_UNKNOWN_OUTPUT)
        transform = None
        if action == "move":
            rects[name][:2] = value
        else:
            current = shown["transform"] or "normal"
            transform = rotated(current, value)
            width, height = rects[name][2:]
            if (current in SIDEWAYS) != (transform in SIDEWAYS):
                width, height = height, width
            # También a media vuelta, sin cambiar de tamaño: une lo que solo tocaba por una esquina.
            resize(rects, name, width, height)
        compact(rects)
        if action == "move" and all(rect[:2] == placed[other] for other, rect in rects.items()):
            return []  # Ya está todo donde se pide: no se ordena nada.
        result = [{"name": other, "x": rect[0], "y": rect[1]} for other, rect in rects.items()]
        if transform:
            next(entry for entry in result if entry["name"] == name)["transform"] = transform
        return result
    return entries


def reflow(tracked, executor, before, name, wanted):
    """Si `name` ha cambiado de tamaño, recoloca las pantallas para no dejar solapes ni huecos.

    Se parte del tamaño que Sway informa después del cambio: no se predice su redondeo.
    """
    rects = geometry(before)
    if name not in rects or len(rects) < 2:
        return
    current = geometry(read_outputs(executor)[0])
    if name not in current or current[name][2:] == rects[name][2:]:
        return
    resize(rects, name, *current[name][2:])
    compact(rects)
    fix_positions(tracked, executor, rects, wanted)


def fix_positions(tracked, executor, rects, wanted, only=None):
    """Fija la posición de las pantallas de `rects` (solo las de `only`, si se da) y comprueba el resultado."""
    for name, (x, y, _, _) in rects.items():
        if only is not None and name not in only:
            continue
        command(tracked, "output", name, "position", str(x), str(y))
        wanted.setdefault(name, {}).update(x=x, y=y)
    if not wait_for(executor, lambda outputs: matches(outputs, wanted)):
        raise DisplayError(ERROR_NOT_APPLIED)


def find_places(tracked, executor, before, entries, wanted):
    """Busca sitio a las pantallas ajustadas sin posición.

    Una entrada sin posición es de una pantalla cuyo sitio se desconoce: se aparta de las que pisa
    y se pega a alguna; si ya cumple las dos cosas, no se mueve. Una sin giro puede seguir
    duplicando exactamente a otra, pero no empezar a hacerlo (una que se acaba de encender no
    duplicaba a ninguna, y Sway la pone donde la tuvo por última vez). Una activa sin imagen sí
    estaba en su sitio: si duplicaba a otra, lo conserva. Si otras entradas piden posición,
    solo se mueven las que no la piden. Si solo se han encendido pantallas (también las que
    estaban activas sin imagen, aunque pidan otro modo o escala), solo se mueve la que pisa a
    otra o queda suelta, y las demás conservan su posición, con sus huecos. Si ninguna la pide,
    las vecinas lo siguen siendo, como en `reflow`, y todas acaban unidas entre sí, sin huecos.
    """
    placed_before = geometry(before)
    lit = {output["name"] for output in before if output["power"]}
    # Una activa sin imagen no se veía en ningún sitio: cuenta como recién encendida.
    shown = {name for name in placed_before if name in lit}
    loose = {entry["name"]: "transform" not in entry and entry["name"] in placed_before for entry in entries
             if "x" not in entry and entry.get("active") is not False}
    if not loose:
        return
    current = geometry(read_outputs(executor)[0])
    if len(current) < 2:
        return
    pinned = any("x" in entry for entry in entries)
    only_lit = not any(name in shown for name in loose)
    rects = {name: list(rect) for name, rect in current.items()}
    if not pinned and not only_lit:
        previous = {name: list(placed_before.get(name, rect)) for name, rect in current.items()}
        resized = [name for name in current if previous[name][2:] != current[name][2:]]
        if resized:
            rects = {name: [*previous[name][:2], *current[name][2:]] for name in current}
            rejoin(rects, previous, resized[0])
    # Quién duplica a quién se decide antes de mover ninguna.
    start = {name: list(rect) for name, rect in rects.items()}
    placed = [name for name in rects if name not in loose]
    # El orden no depende del de las entradas; en el mismo sitio, primero la que puede duplicar.
    pending = sorted((name for name in loose if name in rects),
                     key=lambda name: (rects[name][:2], not loose[name], name))

    def twins(name, other):
        """Indica si `name` puede seguir duplicando a `other`."""
        return loose[name] and start[name] == start[other]

    def free(spot):
        return not any(overlapping(spot, rects[other]) for other in placed)

    def settled(name):
        rect = rects[name]
        if not placed or any(twins(name, other) and rects[other] == rect for other in placed):
            return True
        return free(rect) and any(touching(rect, rects[other]) for other in placed)

    while pending:
        # Primero las que no hace falta mover: ninguna otra puede ocupar su sitio.
        name = next((other for other in pending if settled(other)), None)
        if name is None:
            name = pending[0]
            rect = rects[name]
            # Lo más cerca posible; a igual distancia, debajo o a la derecha.
            best = min(filter(free, snug(rect, [rects[other] for other in placed])),
                       key=lambda spot: (abs(spot[0] - rect[0]) + abs(spot[1] - rect[1]), -spot[1], -spot[0]))
            # Las que la duplicaban la siguen.
            for member in [name, *(other for other in pending if twins(other, name))]:
                rects[member][:] = best
        placed.append(name)
        pending.remove(name)
    if only_lit:
        # Solo se han encendido pantallas: buscan sitio y las demás conservan el suyo, sin cerrar huecos.
        moved = {name for name, rect in rects.items() if rect[:2] != current[name][:2]}
        if moved:
            fix_positions(tracked, executor, rects, wanted, only=moved)
        return
    if not pinned:
        # Tocar a una no basta: puede quedar otra suelta, o unida solo por una esquina.
        rejoin(rects, {name: list(rect) for name, rect in rects.items()},
               min(rects, key=lambda other: rects[other][:2]))
        compact(rects)
    # Si todas siguen igual entre sí, no hay nada que mover.
    if len({(rect[0] - current[name][0], rect[1] - current[name][1]) for name, rect in rects.items()}) > 1:
        fix_positions(tracked, executor, rects, wanted)


class VrrNotTaken(DisplayError):
    """La salida sigue sin la sincronización adaptable pedida y todo lo demás está como se pidió."""


def vrr_only_missing(executor, wanted):
    """Indica si lo único que falta de `wanted` es la sincronización adaptable, aún desactivada."""
    outputs = read_outputs(executor)[0]
    found = {output["name"]: output for output in outputs}
    asked = [name for name, fields in wanted.items() if fields.get("vrr") is True]
    rest = {name: {key: value for key, value in fields.items() if key != "vrr"} for name, fields in wanted.items()}
    return bool(asked) and matches(outputs, rest) and all(found[name]["vrr"] is False for name in asked)


def apply_layout(executor, entries, resized=None, unplaced=False):
    """`change_outputs` sin ningún otro cambio de pantallas a la vez."""
    with output_lock():
        return change_outputs(executor, entries, resized, unplaced)


def change_outputs(executor, entries, resized=None, unplaced=False, probing=False):
    """Aplica entradas ya validadas por validate_entry; verifica y restaura si algo falla.

    `entries` puede ser también una función que las calcula a partir de las pantallas actuales y de
    la respuesta de get_outputs de la que salen: una sola lectura, hecha bajo el cerrojo.
    Las pantallas que no figuran no reciben órdenes y deben conservar el encendido, la imagen
    y el modo; Sway puede recolocar las que no tienen posición fija. Con `resized`, si esa
    pantalla cambia de tamaño se fija además la posición de todas. Con `unplaced`, a las entradas
    sin posición se les busca sitio (`find_places`). Con `probing`, si lo único que no se cumple es
    la sincronización adaptable pedida, el fallo es `VrrNotTaken`. Indica si ha ordenado algo.
    """
    data = query(executor, "get_outputs")
    before, scales, custom = describe(data)
    if callable(entries):
        entries = entries(before, data)
    configure, disable, wanted, others_on = plan_layout(entries, before)
    if not configure and not disable:
        return False
    sent = False

    def tracked(argv):
        nonlocal sent
        sent = sent or "--" in argv  # Solo los comandos lo llevan; las lecturas, no.
        return executor(argv)

    try:
        # Apagar antes libera recursos gráficos, pero solo si otra sigue encendida.
        if others_on:
            for name in disable:
                disable_output(tracked, name, disable)
        for name, words in configure.items():
            command(tracked, "output", name, *words)
        if not others_on and disable:
            # Antes de apagar ninguna, las pedidas en su lugar tienen que estar encendidas.
            started = {name: {"active": True} for name in configure}
            if not wait_for(executor, lambda outputs: matches(outputs, started)):
                raise DisplayError(ERROR_NOT_APPLIED)
            for name in disable:
                disable_output(tracked, name, disable)
        if not wait_for(executor, lambda outputs: matches(outputs, wanted)):
            if probing and vrr_only_missing(executor, wanted):
                raise VrrNotTaken(ERROR_NOT_APPLIED)
            raise DisplayError(ERROR_NOT_APPLIED)
        if resized is not None:
            reflow(tracked, executor, before, resized, wanted)
        if unplaced:
            find_places(tracked, executor, before, entries, wanted)
    except DisplayError:
        # Sin ningún comando enviado no hay nada que restaurar.
        if sent and not restore(executor, before, scales, custom, set(configure) | set(disable)):
            raise DisplayError(ERROR_RESTORE) from None
        raise
    return True


def single_entry(action, args):
    """Traduce un subcomando de una sola pantalla a una entrada de disposición."""
    name = validate_name(args[0])
    if action in ("enable", "disable"):
        return {"name": name, "active": action == "enable"}
    if action == "position":
        return {"name": name, "x": validate_coordinate(args[1]), "y": validate_coordinate(args[2])}
    if action == "scale":
        return {"name": name, "scale": float(validate_scale(args[1]))}
    if action == "vrr":
        if args[1] not in ("on", "off"):
            raise DisplayError(ERROR_USAGE)
        return {"name": name, "vrr": args[1] == "on"}
    return validate_entry({"name": name, action: args[1]})


def set_vrr(executor, entry):
    """Cambia la sincronización adaptable; `unsupported` si la salida no la admite.

    Sway no anuncia si una salida la admite: se sabe porque, al pedirla, sigue sin activarse
    mientras todo lo demás (imagen, modo y las otras pantallas) está como se pidió.
    Entonces se repone lo anterior y no es un fallo; cualquier otro fallo (otra pantalla u otro
    campo que no cuadra, o una lectura que no sale) sigue siendo un error. Sin el dato `adaptive_sync_status`, que
    solo existe en una salida encendida, no se manda nada.
    """
    with output_lock():
        for output in read_outputs(executor)[0]:
            if (output["name"] == entry["name"] and same_monitor(entry, output)
                    and output["active"] and output["vrr"] is None):
                return {"ok": True, "unsupported": True}
        try:
            change_outputs(executor, [entry], probing=entry["vrr"])
        except VrrNotTaken:
            # change_outputs ya ha repuesto y comprobado el estado anterior antes de este error.
            return {"ok": True, "unsupported": True}
    return {"ok": True}


def status(executor):
    outputs = parse_outputs(query(executor, "get_outputs"))
    keyboard = parse_keyboard(query(executor, "get_inputs"))
    return {"ok": True, "outputs": outputs, "keyboard": keyboard}


def read_config(executor, path):
    """La configuración que ha cargado Sway, que tiene que incluir `path`.

    Devuelve su texto con los demás archivos incluidos, sin `path`. No se ejecuta nada:
    lo que solo llega por un include dinámico, o no se puede leer, queda sin revisar.
    """
    version = query(executor, "get_version")
    loaded = version.get("loaded_config_file_name") if isinstance(version, dict) else None
    if not isinstance(loaded, str) or not os.path.isabs(loaded) or not os.path.isfile(loaded):
        raise DisplayError(ERROR_CONFIG_UNREADABLE)
    try:
        with open(loaded, "rb") as handle:
            data = handle.read(MAX_REVIEW_BYTES + 1)
        # Leída a medias no se sabe si incluye `path` ni qué líneas tiene.
        if len(data) > MAX_REVIEW_BYTES:
            raise DisplayError(ERROR_CONFIG_TOO_LARGE)
        text = data.decode("utf-8", "replace")
        expanded = expand_config(text, Path(loaded), path, partial=True, limit=MAX_REVIEW_BYTES)
    except (OSError, RuntimeError):
        raise DisplayError(ERROR_CONFIG_UNREADABLE) from None
    # Las dos formas que escribe scripts/sway-autostart.py, según los caracteres de la ruta.
    written = {f"include {shlex.quote(str(path))}", f"include /.'{path}'"}
    included = not written.isdisjoint(map(str.strip, text.splitlines()))
    if not included and not expanded["managed"]:
        raise DisplayError(ERROR_NOT_INCLUDED)
    return expanded["config"]


def layout_values(output, scales):
    """Modo, giro, escala, posición y sincronización adaptable que tiene una pantalla encendida."""
    values = {key: output[key] for key in ("mode", "transform") if output[key]}
    values["scale"] = scales.get(output["name"], output["scale"])
    if output["x"] is not None:
        values.update(x=output["x"], y=output["y"])
    if output["vrr"] is not None:
        values["vrr"] = output["vrr"]
    return values


def output_lines(outputs, scales, custom, keys):
    """Una línea `output` por pantalla conectada con su estado actual."""
    lines = []
    for output in outputs:
        name = output["name"]
        words = ["disable"]
        if output["active"]:
            words = ["enable", *settings_words(layout_values(output, scales))]
            if name in custom:
                words.insert(words.index("mode") + 1, "--custom")
        lines.append(" ".join(["output", f'"{keys[name][0]}"', *words]))
    return lines


def restore_file(path, previous, mode, written):
    """Repone outputs.conf, salvo que alguien lo haya cambiado después de escribirlo."""
    def still_ours():
        if file_version(path.lstat()) != written:
            raise DisplayError(ERROR_RESTORE_FILE)

    try:
        if previous is None:
            still_ours()
            path.unlink()
        else:
            write_file(path, previous, mode, before_replace=still_ours)
    except OSError:
        raise DisplayError(ERROR_RESTORE_FILE) from None


def check_result(result, stopped):
    """Interrumpe si `sway --validate` rechaza el archivo o se ha pedido terminar."""
    if stopped or sway_reload.blocks(result):
        raise DisplayError(ERROR_CONFIG_INVALID if result == "sway.config_invalid" else ERROR_UNCHECKED)


def write_checked(path, previous, mode, content):
    """Comprueba con `sway --validate` la configuración con una copia del contenido y solo entonces escribe.

    outputs.conf no se comprueba suelto: puede usar variables de la configuración que lo incluye.
    Ya escrito se comprueba de nuevo la configuración y, si falla, se repone.
    Devuelve si se ha guardado sin comprobar porque Sway no puede arrancar.
    """
    def unchanged():
        if outputs_config.read(path)[0] != previous:
            raise DisplayError(ERROR_OUTPUTS_FILE)

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sway_reload.deferred_stop() as stopped:
        # Lo rechazado no llega a estar en su sitio, ni aunque se mate el proceso.
        check_result(sway_reload.check_copies(path, content), stopped)
        written = file_version(write_file(path, content, mode, before_replace=unchanged))
        result = sway_reload.check_reload()
        try:
            check_result(result, stopped)
        except DisplayError:
            restore_file(path, previous, mode, written)
            raise
    return result == sway_reload.START_FAILED


def require_image(outputs):
    """Sin imagen en alguna pantalla encendida no se sabe si su modo y su escala sirven."""
    active = [output for output in outputs if output["active"]]
    if not active or not all(output["power"] and output["mode"] for output in active):
        raise DisplayError(ERROR_NO_IMAGE)


def connector_keys(data, outputs):
    """{conector: (clave, identificador)} de las pantallas leídas: marca, modelo y serie mandan."""
    names = {output["name"] for output in outputs}
    return outputs_config.output_keys(
        [item for item in data if isinstance(item, dict) and str(item.get("name")) in names])


def save_layout(executor):
    """Guarda en outputs.conf el estado actual de las pantallas; devuelve los avisos.

    No se ordena nada a Sway ni se recarga: lo guardado es lo que ya se ve.
    """
    data = query(executor, "get_outputs")
    outputs, scales, custom = describe(data)
    require_image(outputs)
    path = xdg_dir("XDG_CONFIG_HOME", ".config") / outputs_config.FILE_NAME
    config = read_config(executor, path)
    keys = connector_keys(data, outputs)
    try:
        previous, metadata = outputs_config.read(path)
        before, _, after = outputs_config.split(previous or b"")
        connected = {text for name, (_, identifier) in keys.items() for text in (name, identifier)}
        content = outputs_config.merge(previous or b"", output_lines(outputs, scales, custom, keys), connected)
        warnings = []
        if content != previous:
            mode = stat.S_IMODE(metadata.st_mode) if metadata else 0o600
            if write_checked(path, previous, mode, content):
                warnings.append(WARN_UNCHECKED)
    except (OSError, ValueError):
        raise DisplayError(ERROR_OUTPUTS_FILE) from None
    # Las variables de la configuración valen también en outputs.conf, que se incluye en ella.
    variables = {}
    own = (config.encode("utf-8", "replace"), before, after)
    # Se recorren todas las partes, sin cortar en la primera: cada una define variables para las siguientes.
    sets_geometry = False
    for part in own:
        if outputs_config.sets_geometry(part, variables):
            sets_geometry = True
    if sets_geometry:
        warnings.append(WARN_USER_OUTPUTS)
    return warnings


def still_present(entries, unmet=None):
    """Lo que aún se puede reponer de `entries`, según las pantallas leídas bajo el cerrojo.

    El panel calcula la reposición al cerrarse, quizá sin haber releído que una pantalla ya no
    está: se omite la ausente, la apagada o aquella en cuyo conector hay ya otro monitor y, de
    la que ya no anuncia su modo, solo el modo. En `unmet` se anotan las pantallas que, por eso,
    se quedan con un modo que no es el pedido.
    """
    def kept(outputs, _data=None):
        known = {output["name"]: output for output in outputs}
        result = []
        for entry in entries:
            output = known.get(entry["name"])
            if (output is None or not same_monitor(entry, output)
                    or (not output["active"] and "active" not in entry)):
                continue
            if "mode" in entry and entry["mode"] not in output["modes"]:
                if unmet is not None and entry["mode"] != output["mode"]:
                    unmet.append(output["name"])
                entry = {key: value for key, value in entry.items() if key != "mode"}
            if SETTING_KEYS.intersection(entry):
                result.append(entry)
        return result
    return kept


def save(executor, entries=None):
    """Guarda la disposición. Con `entries`, antes las repone y solo guarda si se cumplen.

    Si una pantalla presente ya no anuncia el modo pedido, repone lo demás y no guarda: el
    modo que tiene nadie lo ha confirmado.
    """
    with output_lock():
        if entries is not None:
            unmet = []
            change_outputs(executor, still_present(entries, unmet), unplaced=True)
            if unmet:
                raise DisplayError(ERROR_UNREVERTED)
        try:
            with config_lock(sway_reload.LOCK_TIMEOUT):
                warnings = save_layout(executor)
        except ConfigBusy:
            raise DisplayError(ERROR_BUSY) from None
        except OSError:
            raise DisplayError(ERROR_OUTPUTS_FILE) from None
    return {"ok": True, "warnings": warnings} if warnings else {"ok": True}


def scene_visible(character):
    code = ord(character)
    return not any(first <= code <= last for first, last in SCENE_INVISIBLE)


def scene_base_ok(character):
    category = unicodedata.category(character)
    return (category.startswith("L") or category == "Nd") and scene_visible(character)


def scene_name_ok(name):
    """De 1 a 40 caracteres: empieza por letra o dígito y sigue con letras, dígitos, espacios y `. ( ) + -`.

    Letra es la categoría Unicode L* y dígito la Nd (no «½», «①» ni «²»), y siempre visibles: los rellenos
    Hangul y las marcas invisibles (U+034F, selectores de variación…) no valen. Una marca combinante (categoría M)
    solo va detrás de una letra, un dígito u otra marca de esa misma letra; nunca al principio ni detrás
    de un espacio o un signo; son como mucho SCENE_MARKS_MAX seguidas por letra o dígito (las que envuelven,
    categoría Me, cuentan como cualquier otra). U+200C y U+200D (nombres persas, ligaduras índicas como
    «क्‍ष») solo van entre una letra o dígito (con sus marcas) y otra letra o dígito: nunca al principio, al
    final ni dobles. El único espacio es el ASCII (U+0020), nunca dos seguidos ni al final, y los signos son
    solo los de SCENE_SEPARATORS en ASCII. Sin «_», barras ni controles.
    """
    if not 1 <= len(name) <= SCENE_NAME_MAX or name.endswith(" "):
        return False
    anchored = False
    marks = 0
    for index, character in enumerate(name):
        if scene_base_ok(character):
            anchored = True
            marks = 0
        elif unicodedata.category(character).startswith("M") and scene_visible(character) and anchored:
            marks += 1
            if marks > SCENE_MARKS_MAX:
                return False
        elif (character in SCENE_JOINERS and anchored and name[index - 1] not in SCENE_JOINERS
              and index + 1 < len(name) and scene_base_ok(name[index + 1])):
            continue
        elif index > 0 and character in SCENE_SEPARATORS and name[index - 1:index + 1] != "  ":
            anchored = False
        else:
            return False
    return True


def validate_scene_name(name):
    """El nombre, en forma NFC: la misma letra compuesta o descompuesta es la misma escena."""
    if not isinstance(name, str):
        raise DisplayError(ERROR_SCENE_NAME)
    name = unicodedata.normalize("NFC", name)
    if not scene_name_ok(name):
        raise DisplayError(ERROR_SCENE_NAME)
    return name


def scenes_path():
    return xdg_dir("XDG_CONFIG_HOME", ".config") / SCENES_FILE


def valid_scene(entries):
    """Escena del archivo: pantallas completas, con clave y con `active` booleano, de las que alguna se enciende."""
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_OUTPUTS:
        return False
    keys = set()
    for entry in entries:
        key = entry.get("key") if isinstance(entry, dict) else None
        if (not isinstance(key, str) or not key.isprintable() or key in keys
                or not 0 < len(key.encode()) <= outputs_config.MAX_IDENTIFIER
                or not set(IDENTITY_KEYS).issubset(entry) or not isinstance(entry.get("active"), bool)):
            return False
        keys.add(key)
        validate_entry({name: value for name, value in entry.items() if name != "key"})
    return len({entry["name"] for entry in entries}) == len(entries) and any(
        entry["active"] for entry in entries)


def read_scenes(path):
    """{nombre: [pantallas]} del archivo de escenas, estricto y acotado; vacío si no existe."""
    try:
        content, _ = outputs_config.read(path)
        data = {"scenes": {}} if content is None else json.loads(content.decode("utf-8"), object_pairs_hook=unique_keys)
        scenes = data["scenes"] if isinstance(data, dict) and set(data) == {"scenes"} else None
        if (not isinstance(scenes, dict) or len(scenes) > MAX_SCENES
                # Un nombre que no está ya en NFC se rechaza: dos formas del mismo nombre serían dos escenas.
                or not all(valid_scene(entries) and validate_scene_name(name) == name
                           for name, entries in scenes.items())):
            raise ValueError("scenes")
    except (OSError, ValueError, RecursionError, DisplayError):
        raise DisplayError(ERROR_SCENE_FILE) from None
    return scenes


def write_scenes(path, scenes):
    """Escribe el archivo entero y en un solo paso, privado del usuario."""
    content = json.dumps({"scenes": scenes}, ensure_ascii=False, sort_keys=True).encode()
    if len(content) > outputs_config.MAX_FILE_BYTES:
        raise DisplayError(ERROR_SCENE_LIMIT)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_file(path, content, 0o600)
    except OSError:
        raise DisplayError(ERROR_SCENE_FILE) from None


def scene_context(executor):
    data = query(executor, "get_outputs")
    outputs, scales, custom = describe(data)
    return outputs, scales, custom, connector_keys(data, outputs)


def scene_entries(outputs, scales, custom, keys):
    """Las pantallas tal como están, cada una con la clave que la identifica entre conexiones."""
    entries = []
    for output in outputs:
        entry = {"key": keys[output["name"]][0], "active": output["active"],
                 **{key: output[key] for key in ("name", *IDENTITY_KEYS)}}
        if output["active"]:
            entry.update(layout_values(output, scales))
            # Un modo que la pantalla no anuncia no se podría reponer: la escena no lo fija.
            if output["name"] in custom:
                del entry["mode"]
        entries.append(entry)
    return entries


def scene_match(scene, outputs, keys):
    """(pantallas de la escena con su conector de ahora, cuántas de las encendidas faltan).

    El monitor se reconoce por su clave y, si esta ha cambiado (es el conector cuando hay un gemelo
    idéntico conectado, y la marca, modelo y serie cuando no), por su mismo conector o por su marca,
    modelo y serie si solo hay un candidato. Entre candidatos ambiguos no se elige y un monitor nunca
    se asigna a dos entradas. Uno apagado en la escena que no está conectado no importa.
    """
    free = {output["name"]: output for output in outputs}
    chosen = {}

    def take(index, output):
        chosen[index] = output
        del free[output["name"]]

    by_key = {keys[output["name"]][0]: output for output in outputs}
    for index, saved in enumerate(scene):
        output = by_key.get(saved["key"])
        if output is not None and same_monitor(saved, output):
            take(index, output)
    for index, saved in enumerate(scene):
        output = free.get(saved["name"])
        if index not in chosen and output is not None and same_monitor(saved, output):
            take(index, output)
    candidates = {index: [output for output in free.values() if same_monitor(saved, output)]
                  for index, saved in enumerate(scene) if index not in chosen}
    for index, options in candidates.items():
        # Si otra entrada puede ser el mismo monitor, tampoco se sabe cuál es cuál.
        if len(options) == 1 and sum(options[0] in other for other in candidates.values()) == 1:
            take(index, options[0])
    entries, missing = [], 0
    for index, saved in enumerate(scene):
        if index not in chosen:
            missing += saved["active"]
            continue
        entries.append({**{key: value for key, value in saved.items() if key != "key"},
                        "name": chosen[index]["name"]})
    return entries, missing


def scene_changes(entries, outputs):
    """Las pantallas de la escena que no están ya como pide: las que coinciden no reciben órdenes."""
    current = {output["name"]: output for output in outputs}
    changes = []
    for entry in entries:
        if entry.get("active") is False:
            wanted = {"active": False}
        else:
            wanted = {"active": True, "power": True,
                      **{key: value for key, value in entry.items() if key in SETTING_KEYS and key != "active"}}
        if not matches([current[entry["name"]]], {entry["name"]: wanted}):
            changes.append(entry)
    return changes


def list_scenes(executor):
    """Las escenas guardadas, si a cada una le falta algún monitor encendido, cuáles deja encendidos y con
    qué monitores se calculó la lista.

    Los nombres salen del archivo, no de Sway: si no se pueden leer las pantallas, `missing`, `lit` y
    `monitors` son None (se desconocen) y la escena se puede borrar y aplicar igualmente (aplicar vuelve a
    comprobarlo). `lit` son los monitores de la escena que quedan encendidos, con su conector de ahora: el
    panel pregunta por uno de ellos y no por uno que la escena apague. `monitors` son las identidades de
    todas las pantallas con las que se calculó (conector, marca, modelo y serie, saneadas igual que las de
    `status`): el panel compara ese conjunto con el que tiene para saber si lo leído vale para ahora.
    """
    scenes = read_scenes(scenes_path())
    try:
        outputs, _, _, keys = scene_context(executor)
    except DisplayError:
        outputs = None
    listed = []
    for name in sorted(scenes, key=lambda text: (text.casefold(), text)):
        item = {"name": name, "missing": None, "lit": None}
        if outputs is not None:
            found, missing = scene_match(scenes[name], outputs, keys)
            item["missing"] = missing > 0
            item["lit"] = [{key: entry[key] for key in ("name", *IDENTITY_KEYS)} for entry in found if entry["active"]]
        listed.append(item)
    monitors = None if outputs is None else [{key: output[key] for key in ("name", *IDENTITY_KEYS)}
                                             for output in outputs]
    return {"ok": True, "scenes": listed, "monitors": monitors}


def save_scene(executor, name, replace=False):
    """Guarda la disposición actual con ese nombre.

    Si ya existe falla con ERROR_SCENE_EXISTS, salvo que se pida sustituirla: se comprueba en el archivo
    con el cerrojo tomado, no en una lista que quien llama haya leído antes y que pudo quedar desfasada.
    """
    name = validate_scene_name(name)
    with output_lock():
        outputs, scales, custom, keys = scene_context(executor)
        require_image(outputs)
        entries = scene_entries(outputs, scales, custom, keys)
        for entry in entries:
            validate_entry({key: value for key, value in entry.items() if key != "key"})
        scenes = read_scenes(scenes_path())
        if name in scenes and not replace:
            raise DisplayError(ERROR_SCENE_EXISTS)
        if name not in scenes and len(scenes) >= MAX_SCENES:
            raise DisplayError(ERROR_SCENE_LIMIT)
        scenes[name] = entries
        write_scenes(scenes_path(), scenes)
    return {"ok": True}


def delete_scene(name):
    name = validate_scene_name(name)
    with output_lock():
        scenes = read_scenes(scenes_path())
        if scenes.pop(name, None) is None:
            raise DisplayError(ERROR_SCENE_UNKNOWN)
        write_scenes(scenes_path(), scenes)
    return {"ok": True}


def apply_scene(executor, name):
    """Repone la escena como `apply`: con su misma validación, comprobación y vuelta atrás.

    Si falta un monitor encendido de la escena no se ordena nada. La escena es la disposición entera:
    un monitor encendido que no figura en ella se apaga (sin orden, podría quedar encima de otro).
    """
    name = validate_scene_name(name)

    def entries(outputs, data):
        # Se llama con el cerrojo ya tomado: la escena se lee aquí, no antes, para que un scene-save o
        # un scene-delete simultáneo no deje aplicar una versión vieja o ya borrada. Las pantallas son
        # las de la misma lectura con la que se planifica: un monitor conectado entre dos lecturas no
        # se quedaría sin apagar.
        scene = read_scenes(scenes_path()).get(name)
        if scene is None:
            raise DisplayError(ERROR_SCENE_UNKNOWN)
        found, missing = scene_match(scene, outputs, connector_keys(data, outputs))
        if missing:
            raise DisplayError(ERROR_SCENE_MISSING)
        in_scene = {entry["name"] for entry in found}
        changes = scene_changes(found, outputs) + [
            {"name": output["name"], "active": False} for output in outputs
            if output["active"] and output["name"] not in in_scene]
        if not changes:
            return []  # Ya está como la escena: no se ordena nada.
        # Sway recoloca las que no tienen posición fija al cambiar otra: las que ya coinciden reciben
        # también su posición, y así la comprobación final (y la vuelta atrás) la mira en todas.
        ordered = {entry["name"] for entry in changes}
        return changes + [
            {"name": entry["name"], "x": entry["x"], "y": entry["y"]} for entry in found
            if entry["name"] not in ordered and entry.get("active") is not False and "x" in entry]

    if apply_layout(executor, entries, unplaced=True):
        return {"ok": True}
    return {"ok": True, "unchanged": True}


def rescue(executor):
    """Enciende las pantallas conectadas si ninguna está encendida.

    Pasa al cargar la configuración con una pantalla guardada como apagada y sin las demás.
    Las apagadas por inactividad siguen activas y no se tocan.
    """
    with output_lock():
        if wait_for(executor, lambda outputs: not outputs or any(output["active"] for output in outputs)):
            return {"ok": True}
        for output in read_outputs(executor)[0]:
            try:
                command(executor, "output", output["name"], "enable")
            except DisplayError:
                pass  # La comprobación final decide si alguna ha vuelto.
        if not wait_for(executor, lambda outputs: any(output["power"] for output in outputs)):
            raise DisplayError(ERROR_NOT_APPLIED)
    return {"ok": True}


def default_tool(argv, timeout=TIMEOUT_SECONDS, unsupported_ok=False):
    """Ejecuta una herramienta de brillo sin shell y con plazo; su salida, o None si falla.

    Un fallo cuenta como respuesta solo si quien llama pasa `unsupported_ok` (la lectura del brillo,
    `vcp_text`) y es la de un monitor sin control de brillo (`UNSUPPORTED_VCP`): cualquier otra orden
    que salga con error, como `setvcp`, falla.
    """
    try:
        result = subprocess.run(  # noqa: S603 - absolute path, validated argument list, no shell
            argv, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if len(result.stdout) > MAX_OUTPUT_BYTES or len(result.stderr) > MAX_OUTPUT_BYTES:
        return None
    text = result.stdout.decode("utf-8", "replace")
    if result.returncode != 0:
        failure = text + result.stderr.decode("utf-8", "replace")
        return failure if unsupported_ok and UNSUPPORTED_VCP.search(failure) else None
    return text


def installed(path):
    return os.access(path, os.X_OK)


def video_bus(sys_dir, name):
    """Si el bus i2c cuelga de una tarjeta de vídeo (clase PCI 0x03), como pide la regla udev de ddcutil.

    ATTRS de udev vale si coincide cualquier ancestro: se sigue subiendo mientras no coincida el que se mira.
    """
    try:
        path = (sys_dir / name).resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    for folder in [path, *path.parents][:MAX_SYSFS_ANCESTORS]:
        try:
            with (folder / "class").open("r", encoding="ascii", errors="replace") as handle:
                if VIDEO_CLASS.fullmatch(handle.read(16).strip()) is not None:
                    return True
        except OSError:
            continue
    return False


def i2c_state(dev_dir=None, sys_dir=None):
    """Si el usuario puede abrir un bus i2c de una tarjeta de vídeo, el único que da la regla de ddcutil.

    «ok»; «none» si no hay ningún /dev/i2c-*; «no_video» si hay, pero ninguno es de vídeo (solo SMBus u
    otros); «denied» si hay alguno de vídeo y el usuario no puede abrirlo. Solo mira permisos y sysfs: no
    ejecuta nada ni intenta elevar.
    """
    dev_dir = I2C_DEV_DIR if dev_dir is None else Path(dev_dir)
    sys_dir = I2C_SYS_DIR if sys_dir is None else Path(sys_dir)
    names = sorted(bus.name for bus in dev_dir.glob("i2c-[0-9]*"))[:MAX_I2C_BUSES]
    if not names:
        return "none"
    video = [name for name in names if video_bus(sys_dir, name)]
    if not video:
        return "no_video"
    return "ok" if any(os.access(dev_dir / name, os.R_OK | os.W_OK) for name in video) else "denied"


def backlight_connectors(sys_dir=None):
    """Retroiluminación de cada conector, por sysfs: {conector: dispositivo}.

    El núcleo cuelga la retroiluminación de un panel del directorio de su conector (cardN-eDP-1).
    Las que no cuelgan de uno (acpi_video0, por ejemplo) no constan.
    """
    sys_dir = BACKLIGHT_SYS_DIR if sys_dir is None else Path(sys_dir)
    found = {}
    try:
        names = sorted(entry.name for entry in sys_dir.iterdir())[:MAX_BACKLIGHTS]
    except OSError:
        return found
    for name in names:
        try:
            parent = (sys_dir / name).resolve(strict=True).parent.name
        except (OSError, RuntimeError):
            continue
        match = CONNECTOR_DIR.fullmatch(parent)
        if match and valid_device(name):
            found.setdefault(match.group(1), name)
    return found


def backlight_present(sys_dir=None):
    """Si el núcleo ofrece alguna retroiluminación: sin ninguna, brightnessctl sale con error."""
    sys_dir = BACKLIGHT_SYS_DIR if sys_dir is None else Path(sys_dir)
    try:
        return next(sys_dir.iterdir(), None) is not None
    except OSError:
        return False


def valid_device(name):
    return DEVICE_PATTERN.fullmatch(name) is not None and ".." not in name


def parse_backlight(text):
    """Porcentaje de «dispositivo,clase,actual,%,máximo» (brightnessctl --machine-readable), o None."""
    fields = text.strip().split(",") if isinstance(text, str) else []
    if len(fields) != 5 or fields[1] != "backlight" or not valid_device(fields[0]):
        return None
    if not all(fields[index].isascii() and fields[index].isdecimal() for index in (2, 4)):
        return None
    current, maximum = int(fields[2]), int(fields[4])
    if maximum <= 0 or current > maximum:
        return None
    return {"device": fields[0], "percent": round(current / maximum * 100)}


def parse_detect(text, valid=True):
    """Bus i2c de cada conector que `ddcutil detect` da por válido: {conector: bus}.

    Con valid=False da los de las pantallas que `ddcutil` no ha podido usar («Invalid display»).
    """
    buses = {}
    header = r"Display \d{1,3}\s*$" if valid else r"Invalid display\s*$"
    for block in re.split(r"^(?=\S)", text if isinstance(text, str) else "", flags=re.MULTILINE):
        if not re.match(header, block.split("\n", 1)[0]):
            continue
        bus, connector = DETECT_BUS.search(block), DETECT_CONNECTOR.search(block)
        if bus and connector:
            buses.setdefault(connector.group(1), bus.group(1))
    return buses


def bus_openable(bus, dev_dir=None):
    """Si el usuario puede abrir /dev/i2c-<bus> para leer y escribir."""
    dev_dir = I2C_DEV_DIR if dev_dir is None else Path(dev_dir)
    return BUS_PATTERN.fullmatch(bus) is not None and os.access(dev_dir / f"i2c-{bus}", os.R_OK | os.W_OK)


def parse_vcp(text):
    """(actual, máximo) del brillo en la respuesta de `getvcp`, o None si no es una lectura válida."""
    match = BRIGHTNESS_VCP.search(text) if text else None
    if match is None or int(match.group(2)) <= 0 or int(match.group(1)) > int(match.group(2)):
        return None
    return int(match.group(1)), int(match.group(2))


def vcp_text(tool, bus):
    """Respuesta de `ddcutil getvcp` del brillo en un bus, o None si el programa falla o agota el plazo."""
    return tool([DDCUTIL, "--bus", bus, "getvcp", "10"], TIMEOUT_SECONDS, unsupported_ok=True)


def read_vcp(tool, bus):
    """(actual, máximo) del brillo por DDC/CI en un bus, o None si el monitor no responde."""
    return parse_vcp(vcp_text(tool, bus))


def ddc_unavailable():
    """Por qué no se puede usar DDC/CI sin más, o None: «missing», «denied», «no_bus» o «unsupported».

    «unsupported»: hay buses i2c, pero ninguno de una tarjeta de vídeo.
    """
    if not installed(DDCUTIL):
        return "missing"
    return {"none": "no_bus", "denied": "denied", "no_video": "unsupported"}.get(i2c_state())


def read_backlights(internal, tool):
    """Da a cada panel interno su retroiluminación y la lee.

    Cada uno recibe la que el núcleo cuelga de su conector. Con un solo panel y sin ninguna retroiluminación
    ligada a un conector, vale la predeterminada de brightnessctl. Si alguna está ligada (aunque sea a otro
    conector) o hay varios paneles, el que no tiene la suya queda sin control: la predeterminada podría ser
    la de otro panel, y dos paneles no pueden compartir el mismo dispositivo. Si brightnessctl falla o agota
    el plazo, el panel queda en «error»; si responde algo que no es una lectura, en «unsupported». Sin
    ninguna retroiluminación en sysfs no se ejecuta brightnessctl: los paneles quedan en «unsupported».
    """
    if not backlight_present():
        return
    owned = backlight_connectors()
    for entry in internal:
        device = owned.get(entry["name"])
        if device is None and (owned or len(internal) > 1):
            continue
        argv = [BRIGHTNESSCTL, "--machine-readable", "--class=backlight"]
        if device is not None:
            argv += ["--device", device]
        text = tool([*argv, "info"], TIMEOUT_SECONDS)
        reading = parse_backlight(text)
        if reading is not None:
            entry.update(state="ok", percent=reading["percent"], ref=reading["device"])
        elif text is None:
            entry["state"] = "error"


def read_brightness(executor, tool):
    """Brillo de cada pantalla encendida: la interna con brightnessctl y las externas por DDC/CI."""
    entries, external, internal = [], [], []
    for output in parse_outputs(query(executor, "get_outputs")):
        if not output["active"]:
            continue
        entry = {"name": output["name"], "kind": "ddc", "state": "unsupported", "percent": None, "ref": ""}
        entries.append(entry)
        if INTERNAL_PATTERN.fullmatch(output["name"]):
            entry["kind"] = "backlight"
            internal.append(entry)
        else:
            external.append(entry)
    if internal and not installed(BRIGHTNESSCTL):
        for entry in internal:
            entry["state"] = "missing"
    elif internal:
        read_backlights(internal, tool)
    # Sin pantallas externas no se ejecuta ddcutil.
    reason = ddc_unavailable() if external else None
    detected = tool([DDCUTIL, "detect"], DETECT_TIMEOUT_SECONDS) if external and reason is None else None
    buses = parse_detect(detected)
    unusable = parse_detect(detected, valid=False)
    for entry in external:
        if reason is not None:
            entry["state"] = reason
            continue
        # `detect` falla o agota su plazo (un fallo pasajero de DDC/CI): no es que el monitor no tenga control.
        if detected is None:
            entry["state"] = "error"
            continue
        bus = buses.get(entry["name"], unusable.get(entry["name"]))
        # i2c_state solo mira si algún bus de vídeo se abre: el de este monitor puede estar denegado.
        if bus is not None and not video_bus(I2C_SYS_DIR, f"i2c-{bus}"):
            continue
        if bus is not None and not bus_openable(bus):
            entry["state"] = "denied"
        elif entry["name"] in buses:
            text = vcp_text(tool, bus)
            reading = parse_vcp(text)
            if reading is not None:
                entry.update(state="ok", percent=round(reading[0] / reading[1] * 100), ref=bus)
            elif text is None or not UNSUPPORTED_VCP.search(text):
                # Solo «Unsupported feature code» es un monitor sin control: lo demás es un error.
                entry["state"] = "error"
    return {"ok": True, "brightness": entries}


def set_brightness(kind, ref, value, tool):
    """Fija el brillo (1-100) de una retroiluminación o de un bus i2c y devuelve el valor real."""
    if kind not in ("backlight", "ddc") or PERCENT_PATTERN.fullmatch(value) is None or not 1 <= int(value) <= 100:
        raise DisplayError(ERROR_USAGE)
    percent = int(value)
    if kind == "backlight":
        if not valid_device(ref):
            raise DisplayError(ERROR_USAGE)
        if not installed(BRIGHTNESSCTL):
            raise DisplayError(ERROR_BRIGHTNESS_MISSING)
        reading = parse_backlight(tool([BRIGHTNESSCTL, "--machine-readable", "--class=backlight", "--device", ref,
                                        "--min-value=1", "set", f"{percent}%"], TIMEOUT_SECONDS))
        if reading is None:
            raise DisplayError(ERROR_BRIGHTNESS)
        return {"ok": True, "percent": reading["percent"]}
    if BUS_PATTERN.fullmatch(ref) is None:
        raise DisplayError(ERROR_USAGE)
    reason = ddc_unavailable()
    if reason is not None:
        raise DisplayError({"missing": ERROR_BRIGHTNESS_MISSING, "denied": ERROR_BRIGHTNESS_DENIED}
                           .get(reason, ERROR_BRIGHTNESS))
    # Solo un bus de la tarjeta de vídeo: con acceso a todos los /dev/i2c-*, ddcutil escribiría en cualquier
    # bus SMBus.
    if not video_bus(I2C_SYS_DIR, f"i2c-{ref}"):
        raise DisplayError(ERROR_BRIGHTNESS)
    if not bus_openable(ref):
        raise DisplayError(ERROR_BRIGHTNESS_DENIED)
    reading = read_vcp(tool, ref)
    if reading is None:
        raise DisplayError(ERROR_BRIGHTNESS)
    # Nunca 0: en un monitor con un máximo pequeño 1 % redondea a 0 y apagaría la luz (el mínimo es 1).
    wanted = max(1, round(percent * reading[1] / 100))
    if tool([DDCUTIL, "--bus", ref, "setvcp", "10", str(wanted)], TIMEOUT_SECONDS) is None:
        raise DisplayError(ERROR_BRIGHTNESS)
    return {"ok": True, "percent": round(wanted / reading[1] * 100)}


# Subcomandos de una sola pantalla y su número de argumentos.
ARGUMENTS = {"mode": 2, "scale": 2, "position": 3, "transform": 2, "enable": 1, "disable": 1, "vrr": 2}
# Las del panel: admiten además, al final, el monitor que se mostraba.
IDENTIFIED = frozenset(("mode", "scale", "position", "move", "rotate", "enable", "disable", "vrr"))
# Las que recolocan todas las pantallas encendidas, y su número de argumentos.
ARRANGEMENTS = {"move": 3, "rotate": 2}


def run(argv, executor=default_executor, tool=default_tool):
    """Despacha un subcomando y devuelve el objeto JSON de respuesta."""
    if os.geteuid() == 0:
        raise DisplayError(ERROR_ROOT)
    action, args = (argv[0], argv[1:]) if argv else ("", [])
    if action == "status" and not args:
        return status(executor)
    if action == "layout-next" and not args:
        command(executor, "input", "type:keyboard", "xkb_switch_layout", "next")
        return {"ok": True}
    if action == "brightness" and not args:
        with brightness_lock():
            return read_brightness(executor, tool)
    if action == "brightness-set" and len(args) == 3:
        with brightness_lock():
            return set_brightness(*args, tool)
    identity = {}
    if action in IDENTIFIED and len(args) == {**ARGUMENTS, **ARRANGEMENTS}[action] + 1:
        identity, args = parse_identity(args[-1]), args[:-1]
    if ARGUMENTS.get(action) == len(args):
        entry = {**single_entry(action, args), **identity}
        if action == "vrr":
            return set_vrr(executor, entry)
        # Al encender, Sway puede volver a la posición que guardó, que ahora puede pisar a otra.
        apply_layout(executor, [entry], resized=entry["name"] if action in ("mode", "scale") else None,
                     unplaced=action == "enable")
        return {"ok": True}
    if ARRANGEMENTS.get(action) == len(args):
        name = validate_name(args[0])
        if action == "rotate":
            if args[1] not in ANGLES:
                raise DisplayError(ERROR_TRANSFORM)
            value = args[1]
        else:
            value = (validate_coordinate(args[1]), validate_coordinate(args[2]))
        changed = apply_layout(executor, arrangement(action, name, value, identity))
        return {"ok": True} if changed else {"ok": True, "unchanged": True}
    if action == "apply" and len(args) == 1:
        apply_layout(executor, parse_layout(args[0]), unplaced=True)
        return {"ok": True}
    if action == "restore" and len(args) == 1:
        apply_layout(executor, still_present(parse_layout(args[0])), unplaced=True)
        return {"ok": True}
    if action == "save" and not args:
        return save(executor)
    if action == "apply-save" and len(args) == 1:
        return save(executor, parse_layout(args[0]))
    if action == "rescue" and not args:
        return rescue(executor)
    if action == "scenes" and not args:
        return list_scenes(executor)
    if action == "scene-save" and len(args) == 1:
        return save_scene(executor, args[0])
    if action == "scene-save" and len(args) == 2 and args[1] == "replace":
        return save_scene(executor, args[0], replace=True)
    if action == "scene-delete" and len(args) == 1:
        return delete_scene(args[0])
    if action == "scene-apply" and len(args) == 1:
        return apply_scene(executor, args[0])
    raise DisplayError(ERROR_USAGE)


def main(argv=None, executor=default_executor, stdout=None, tool=default_tool):
    stdout = stdout or sys.stdout
    try:
        result, code = run(sys.argv[1:] if argv is None else argv, executor, tool), 0
    except DisplayError as error:
        result, code = {"ok": False, "error": error.key}, 1
    stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
