import QtQuick
import Quickshell
import Quickshell.Io

Scope {
    id: runner

    property list<string> arguments: []
    property int timeoutMs: 3000
    property int maxOutputBytes: 16384
    readonly property bool busy: deadline.running || process.running
    signal finished(int exitCode, string stdout, string stderr, string error)

    property string _stdout: ""
    property string _stderr: ""
    property string _error: ""
    property int _remaining: 0

    function start(): bool {
        if (busy)
            return false;
        // Add reviewed local executables here as their modules are introduced.
        if (runner.arguments.length === 0 || runner.arguments[0] !== "/usr/bin/uptime")
            return false;

        _stdout = "";
        _stderr = "";
        _error = "";
        _remaining = Math.max(1, Math.min(maxOutputBytes, 262144));
        deadline.restart();
        process.command = runner.arguments.slice();
        process.running = true;
        return true;
    }

    function abort(reason: string): void {
        _error = reason;
        _stdout = "";
        _stderr = "";
        if (process.running)
            process.signal(9); // SIGKILL, including commands that ignore SIGTERM.
        else
            complete(-1);
    }

    function collect(chunk: string, stderr: bool): void {
        if (_error !== "")
            return;
        // SplitParser decodes UTF-8. Charge four bytes per UTF-16 unit as an upper bound.
        _remaining -= 4 * chunk.length;
        if (_remaining < 0) {
            abort(I18n.t("command.output_limit"));
        } else if (stderr) {
            _stderr += chunk;
        } else {
            _stdout += chunk;
        }
    }

    function complete(code: int): void {
        deadline.stop();
        finished(code, _stdout, _stderr, _error);
    }

    Timer {
        id: deadline
        interval: Math.max(1, Math.min(runner.timeoutMs, 60000))
        onTriggered: runner.abort(I18n.t("command.timeout"))
    }

    Process {
        id: process

        stdout: SplitParser {
            splitMarker: ""
            onRead: data => runner.collect(data, false)
        }
        stderr: SplitParser {
            splitMarker: ""
            onRead: data => runner.collect(data, true)
        }

        onExited: (exitCode, exitStatus) => runner.complete(exitStatus === 0 ? exitCode : -1)
    }
}
