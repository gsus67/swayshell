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
    readonly property bool sinkReady: !!(sink && sink.ready && sink.audio)
    readonly property bool sourceReady: !!(source && source.ready && source.audio)
    readonly property var audioNodes: Pipewire.nodes.values.filter(node => (node.type & PwNodeType.Audio) && !node.isStream)
    readonly property var outputs: audioNodes.filter(node => node.isSink)
    readonly property var inputs: audioNodes.filter(node => !node.isSink)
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

    function setVolume(node: var, value: real): void {
        if (node && node.ready && node.audio)
            node.audio.volume = Levels.clamp(value, node.isStream ? streamMaxVolume : 1);
    }

    function toggleMute(node: var): void {
        if (node && node.ready && node.audio)
            node.audio.muted = !node.audio.muted;
    }

    function adjust(direction: real): void {
        if (sink && sink.ready && sink.audio && direction !== 0)
            setVolume(sink, Levels.step(sink.audio.volume, direction));
    }

    function select(node: var, input: bool): void {
        const candidates = input ? inputs : outputs;
        if (candidates.indexOf(node) < 0)
            return;
        if (input)
            Pipewire.preferredDefaultAudioSource = node;
        else
            Pipewire.preferredDefaultAudioSink = node;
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
