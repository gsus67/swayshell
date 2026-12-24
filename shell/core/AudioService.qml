import QtQuick
import Quickshell
import Quickshell.Services.Pipewire
import "AudioLevels.js" as Levels

Scope {
    id: audio

    readonly property real streamMaxVolume: 1.5
    readonly property var sink: Pipewire.defaultAudioSink
    readonly property var source: Pipewire.defaultAudioSource
    // Loading this service establishes module availability. Server sync/defaults
    // describe device state, and must never hide the widget during startup/hotplug.
    readonly property bool available: true
    // PipeWire's dummy device "auto_null" stands in when there is no real one: it is no audio, so it is
    // never ready, never offered as a choice and no gesture acts on it.
    readonly property bool sinkReady: !!(sink && sink.ready && sink.audio && !isDummy(sink))
    readonly property bool sourceReady: !!(source && source.ready && source.audio && !isDummy(source))
    // Every audio node, the dummy one included, so that all of them are tracked.
    readonly property var audioNodes: Pipewire.nodes.values.filter(node => (node.type & PwNodeType.Audio) && !node.isStream)
    readonly property var outputs: audioNodes.filter(node => node.isSink && !isDummy(node))
    readonly property var inputs: audioNodes.filter(node => !node.isSink && !isDummy(node))
    readonly property var streams: Pipewire.nodes.values.filter(node => node.isStream
        && (node.type & PwNodeType.AudioOutStream) === PwNodeType.AudioOutStream)
    readonly property int percentage: sinkReady ? Levels.percent(sink.audio.volume) : 0
    readonly property int inputPercentage: sourceReady ? Levels.percent(source.audio.volume) : 0
    readonly property string icon: Icons.glyph(sinkReady ? Levels.icon(sink.audio.volume, sink.audio.muted)
                                                       : "audio-unavailable")
    readonly property string inputIcon: Icons.glyph(sourceReady && !source.audio.muted ? "microphone" : "microphone-muted")

    // Bind all audio devices and playback streams, including non-default nodes whose audio is still null.
    PwObjectTracker {
        objects: audio.audioNodes.concat(audio.streams)
    }

    function isDummy(node: var): bool {
        return !!node && node.name === "auto_null";
    }

    function setVolume(node: var, value: real): void {
        if (node && node.ready && node.audio && !isDummy(node))
            node.audio.volume = Levels.clamp(value, node.isStream ? streamMaxVolume : 1);
    }

    function toggleMute(node: var): void {
        if (node && node.ready && node.audio && !isDummy(node))
            node.audio.muted = !node.audio.muted;
    }

    function adjust(direction: real): void {
        if (sinkReady && direction !== 0)
            setVolume(sink, Levels.step(sink.audio.volume, direction));
    }

    function select(node: var, input: bool): void {
        const candidates = input ? inputs : outputs;
        if (candidates.indexOf(node) < 0)
            return;
        const direction = input ? "input" : "output";
        // A port or profile of this direction that still waits is older than this click: the last one wins.
        portQueue = portQueue.filter(item => item[1] !== direction);
        stopAwaiting(direction);
        portError = "";
        prefer(node.name, input);
        // A profile switch makes its new device the default and can remove others: the choice is
        // applied again, and checked, when it ends.
        if (switchingProfile())
            runPorts(["select", direction, node.name]);
    }

    // False when the device is gone.
    function prefer(name: string, input: bool): bool {
        const node = (input ? inputs : outputs).find(candidate => candidate.name === name);
        if (!node)
            return false;
        if (input)
            Pipewire.preferredDefaultAudioSource = node;
        else
            Pipewire.preferredDefaultAudioSink = node;
        return true;
    }

    // Ports come from pactl: PipeWire's QML API does not expose them. They are read
    // when a panel opens and after a change, never at startup or on a timer.
    property var ports: ({outputs: [], inputs: []})
    // Requests made while pactl runs wait here: one per direction, the last click wins (devices too).
    property var portQueue: []
    // Translation key of the last failure, shown by the audio panels until the next request.
    property string portError: ""

    function refreshPorts(): void {
        runPorts(["list"]);
    }

    // Without the card listing the ports behind other profiles are unknown: the known ones stay.
    function withKnownProfiles(listing: var): var {
        const merged = key => listing[key].concat(ports[key].filter(known => !!known.profile
            && !listing[key].some(entry => entry.card === known.card && entry.port === known.port)));
        return {outputs: merged("outputs"), inputs: merged("inputs")};
    }

    function runPorts(command: var): void {
        portError = "";
        // Every change ends with a listing, so a listing only waits when no change does:
        // "select" runs no helper and lists nothing.
        if (command[0] !== "list" || portQueue.every(item => item[0] === "select")) {
            const queue = portQueue.filter(item => item[0] !== "list" && item[1] !== command[1]).concat([command]);
            // Reapplied choices go last: they are checked once every switch is over.
            portQueue = queue.filter(item => item[0] !== "select").concat(queue.filter(item => item[0] === "select"));
        }
        nextPorts();
    }

    // "select" only reapplies a device choice; the other requests run the helper, one at a time.
    function nextPorts(): void {
        while (!portReader.running && portQueue.length > 0) {
            let command = portQueue[0];
            portQueue = portQueue.slice(1);
            if (command[0] === "select") {
                if (!prefer(command[2], command[1] === "input"))
                    awaitDevice(command[1], command[2]);
                continue;
            }
            // pactl can list a node before it is known here: the helper then makes it the default.
            if (command[0] === "port" && !prefer(command[2], command[1] === "input"))
                command = ["default-port"].concat(command.slice(1));
            portReader.arguments = command;
            portReader.running = true;
            return;
        }
    }

    // Of either direction: a profile changes the whole card. A port that carries its card changes
    // it too when its device is gone by the time the request runs. "default-port" sets the default
    // by itself, so a later device choice is also applied again after it.
    function switchingProfile(): bool {
        const switches = command => command[0] === "profile" || command[0] === "default-port" || command.length > 4;
        return portReader.running && switches(portReader.arguments) || portQueue.some(switches);
    }

    // A reapplied choice whose device is not back yet, by direction. A profile switch creates the
    // devices again one by one: the helper waits for those of both directions only within the
    // deadline of its request, and PipeWire may announce them here after it has ended.
    property var awaited: ({})
    onOutputsChanged: applyAwaited("output")
    onInputsChanged: applyAwaited("input")

    // Single shot, running only while a chosen device is awaited.
    Timer {
        id: awaitTimer
        interval: 5000
        onTriggered: audio.giveUpAwaited()
    }

    function awaitDevice(direction: string, name: string): void {
        const next = Object.assign({}, awaited);
        next[direction] = name;
        awaited = next;
        awaitTimer.restart();
    }

    function stopAwaiting(direction: string): void {
        const next = Object.assign({}, awaited);
        delete next[direction];
        awaited = next;
        if (Object.keys(next).length === 0)
            awaitTimer.stop();
    }

    function applyAwaited(direction: string): void {
        const name = awaited[direction];
        if (name !== undefined && prefer(name, direction === "input"))
            stopAwaiting(direction);
    }

    // A profile switch still in progress may yet bring the device back.
    function giveUpAwaited(): void {
        if (Object.keys(awaited).length === 0)
            return;
        if (switchingProfile()) {
            awaitTimer.restart();
            return;
        }
        awaited = {};
        portError = "audio.device_gone";
    }

    // Ports of one device; a single port offers no choice.
    function portsFor(node: var, input: bool): var {
        const entries = (input ? ports.inputs : ports.outputs).filter(entry => !entry.profile
            && !!node && entry.node === node.name);
        return entries.length > 1 ? entries : [];
    }

    // Ports that need another card profile before they have a device.
    function otherPorts(input: bool): var {
        return (input ? ports.inputs : ports.outputs).filter(entry => !!entry.profile);
    }

    function selectPort(entry: var, input: bool): void {
        if (!entry)
            return;
        const direction = input ? "input" : "output";
        stopAwaiting(direction);
        // No profile travels: the helper chooses it when the request runs, which may be later.
        // A port of a device also takes its card: its device may be gone when the request runs.
        runPorts(entry.profile ? ["profile", direction, entry.card, entry.port]
                               : ["port", direction, entry.node, entry.port].concat(entry.card || []));
    }

    ScriptProcess {
        id: portReader
        script: "../lib/swayshell/audio_ports.py"
        onExited: code => {
            let done = false, stale = false;
            if (code === 0) {
                try {
                    const result = JSON.parse(portReader.text);
                    if (Array.isArray(result.outputs) && Array.isArray(result.inputs)) {
                        // A change that failed still lists what is there. An unread listing, whole or
                        // in part, does not erase what was known.
                        stale = result.listed === false || result.partial === true;
                        if (result.listed !== false)
                            audio.ports = result.partial === true ? audio.withKnownProfiles(result) : result;
                        done = result.ok === true;
                    }
                } catch (error) {}
            }
            // A failure is not announced when a waiting request replaces it and reports its own
            // result: one of the same direction, or any change after a failed listing. A waiting
            // "select" reports nothing, so it does not replace a listing. An outdated list is not
            // announced either while a request that reads it again waits.
            const command = portReader.arguments;
            if (!done && !audio.portQueue.some(next => command[0] === "list" ? next[0] !== "select"
                                                                             : next[1] === command[1]))
                audio.portError = "audio.ports_failed";
            else if (done && stale && !audio.portError && !audio.portQueue.some(next => next[0] !== "select"))
                audio.portError = "audio.ports_stale";
            // Deferred: the process has fully finished by then and can start again.
            portsLater.start();
        }
    }

    Timer {
        id: portsLater
        interval: 0
        onTriggered: audio.nextPorts()
    }

    function nodeLabel(node: var): string {
        return Levels.deviceLabel(node);
    }

    function streamLabel(node: var): string {
        return Levels.streamLabel(node);
    }

    function streamIcon(node: var): string {
        return PackagedIcons.resolve([Levels.streamIconName(node)]);
    }
}
