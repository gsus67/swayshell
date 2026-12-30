"""Ventana propia (GTK4 y WebKitGTK 6.0) con la pantalla de la máquina virtual de Windows.

Carga el visor web local y responde a su petición de contraseña con el secreto de
Podman, para no tener que teclearlo. La contraseña no pasa por ningún argv ni
archivo, y solo se entrega a 127.0.0.1 mientras nuestro contenedor está en marcha.
"""

import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows_vm
from swayshell.config import configured_language
from swayshell.i18n import t, using_language

# Mientras Windows arranca, el visor tarda en responder: unos cinco minutos.
LOAD_RETRIES = 150
LOAD_RETRY_SECONDS = 2
# Tras tantas contraseñas rechazadas o sin poder leerlas no se recarga más: repetiría sin fin.
AUTH_FAILURES = 3


def allowed(uri):
    """Solo se navega por el visor local."""
    if uri == "about:blank":
        return True
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    return (parts.scheme, parts.netloc) == ("http", f"127.0.0.1:{windows_vm.WEB_PORT}")


def password(runner):
    """La contraseña, o "" si en el puerto no puede estar escuchando nuestro visor."""
    if windows_vm.owned(runner=runner) is not True:
        return ""
    try:
        result = runner(windows_vm.running_argv(), capture_output=True, text=True, timeout=30, check=False)
        if result.returncode or result.stdout.strip() != "true":
            return ""
        return windows_vm._password(runner)[1]
    except (OSError, subprocess.TimeoutExpired):
        return ""


def authenticate(request, credential, runner=subprocess.run, refused=lambda: None):
    """Responde a la petición de contraseña. Siempre True: WebKit no muestra la suya."""
    secret = ""
    local = (request.get_host(), request.get_port()) == ("127.0.0.1", windows_vm.WEB_PORT)
    # Un reintento significa que la contraseña no valió: repetirla haría un bucle.
    if local and not request.is_for_proxy() and not request.is_retry():
        secret = password(runner)
    if secret:
        request.authenticate(credential(windows_vm.USERNAME, secret))
    else:
        request.cancel()
        refused()
    return True


def watch_rdp(client):
    """Mantiene la sesión de escritorio remoto; si el usuario la cierra, apaga la máquina.

    El cliente hereda la entrada estándar: sus opciones y la contraseña no pasan
    por este proceso. Devuelve su código de salida.
    """
    if client not in windows_vm.RDP_CLIENTS:
        return 2
    with windows_vm.open_window():
        code = subprocess.run(  # noqa: S603 - allowlisted absolute client, constant argument, no shell
            [client, "/args-from:stdin"], check=False).returncode
    if code in windows_vm.RDP_CLOSED_CODES:
        with using_language(configured_language()):
            windows_vm.stop_on_close()
    return code if code >= 0 else 128 - code


def main(arguments=()):
    if arguments:
        return watch_rdp(arguments[1]) if len(arguments) == 2 and arguments[0] == "rdp" else 2
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("WebKit", "6.0")
    from gi.repository import GLib, Gtk, WebKit

    def credential(username, secret):
        return WebKit.Credential.new(username, secret, WebKit.CredentialPersistence.FOR_SESSION)

    def decide_policy(_view, decision, kind):
        if kind not in (WebKit.PolicyDecisionType.NAVIGATION_ACTION,
                        WebKit.PolicyDecisionType.NEW_WINDOW_ACTION):
            return False
        if allowed(decision.get_navigation_action().get_request().get_uri()):
            return False
        decision.ignore()
        return True

    retries = iter(range(LOAD_RETRIES))
    refusals = []

    def answer(_view, request):
        return authenticate(request, credential, refused=lambda: refusals.append(True))

    def load_failed(view, _event, uri, _error):
        if allowed(uri) and len(refusals) < AUTH_FAILURES and next(retries, None) is not None:
            GLib.timeout_add_seconds(LOAD_RETRY_SECONDS,
                                     lambda: view.load_uri(windows_vm.VIEWER_URL) or False)
        return False

    closed = []

    def close_request(_window):
        closed.append(True)
        return False  # La ventana se cierra igualmente.

    def activate(app):
        if window := app.get_active_window():
            window.present()
            return
        view = WebKit.WebView(network_session=WebKit.NetworkSession.new_ephemeral())
        view.connect("authenticate", answer)
        view.connect("decide-policy", decide_policy)
        view.connect("load-failed", load_failed)
        window = Gtk.ApplicationWindow(application=app, title=t("startmenu.windows_vm"),
                                       default_width=1280, default_height=800)
        window.set_child(view)
        window.connect("close-request", close_request)
        view.load_uri(windows_vm.VIEWER_URL)
        window.present()

    with using_language(configured_language()):
        app = Gtk.Application(application_id="org.swayshell.WindowsVm")
        app.connect("activate", activate)
        with windows_vm.open_window():
            code = app.run(None)
        # Solo si la cerró el usuario: un lanzamiento fallido no detiene nada.
        if closed:
            windows_vm.stop_on_close()
        return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
