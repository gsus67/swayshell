import Quickshell.Io

// A `systemd-run --wait`: tells when its unit has started and when it has ended.
Process {
    id: unit

    property bool started: false
    signal launched(bool success)
    signal ended()

    stderr: SplitParser {
        onRead: line => {
            if (!unit.started && line.startsWith("Running as unit: ")) {
                unit.started = true;
                unit.launched(true);
            }
        }
    }
    onExited: (code, status) => {
        // A unit that started and then failed has been launched all the same.
        const success = started || (code === 0 && status === 0);
        if (!started)
            launched(success);
        if (success)
            ended();
        destroy();
    }
}
