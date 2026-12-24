import QtQuick
import Quickshell.Io
import qs.core as Core
import "HardwareModel.js" as Model

Item {
    id: service

    // Open panels showing the mode; changes are only listened for while there is one.
    property int watchers: 0
    property bool stale: false      // a change was announced while a command was running
    property bool announced: false  // the reading in progress answers such an announcement
    property var snapshot: null
    // The mode of the last reading that answered; "" is none of the three, null nothing read. A
    // failed reading keeps it, to notice a change made while the service was not answering.
    property var lastActive: null
    property bool answered: false   // a reading has ended, with or without an answer
    property string stage: ""       // "set", "list" or "confirm" (the reading after a set)
    property string requested: ""   // the mode asked for, until a reading answers
    property bool wanted: false
    property int retryDelay: 30000
    property string messageKey: ""
    readonly property string message: Core.I18n.t(messageKey)
    readonly property bool busy: cliLoader.item?.busy === true || busLoader.item?.busy === true || stage !== ""
    // Without the command, the D-Bus service is read and written with busctl.
    readonly property bool commandMissing: cliLoader.item?.checked === true && !cliLoader.item.exists
    readonly property var profileState: Model.powerProfileState(snapshot)
    readonly property bool available: profileState.available
    // Not merely unread: a reading ended without an answer, or there is nothing to read with.
    readonly property bool unavailable: !available && (answered
        || (busLoader.item?.checked === true && !busLoader.item.exists))
    readonly property string activeProfile: profileState.active
    readonly property bool hasPerformance: profileState.hasPerformance
    readonly property var profiles: profileState.items

    function source(): var {
        return commandMissing ? busLoader.item : cliLoader.item;
    }

    function failPoll(): void {
        if (snapshot !== null)
            snapshot = null;
        // A change that cannot be read back is not reported as applied. A later reading settles it.
        if (requested !== "")
            messageKey = "battery.profile_failed";
        stage = "";
        answered = true;
        retryWait.interval = retryDelay;
        retryWait.restart();
        retryDelay = Math.min(300000, retryDelay * 2);
    }

    // A reading asked for from outside (the panel opening) drops the old notice, and the change it
    // was about, with the mode read before, unless that change is still running.
    function refresh(force = false): void {
        messageKey = "";
        if (stage !== "set" && stage !== "confirm") {
            requested = "";
            lastActive = null;
        }
        read(force);
    }

    function read(force: bool, confirming = false): void {
        wanted = true;
        const command = source();
        if (command === null || busy)
            return;
        if (!command.exists) {
            // A check that decided nothing (too slow) leaves the tool unchecked: ask again now that a
            // panel wants the reading; onCheckedChanged reads once it answers.
            if (!command.checked)
                command.check();
            return;
        }
        if (!force && retryWait.running)
            return;
        stage = confirming ? "confirm" : "list";
        stale = false;
        const args = commandMissing
            ? Model.powerProfileBusArgs("get-property", ["ActiveProfile", "Profiles"]) : ["list"];
        if (!command.run(args))
            failPoll();
    }

    function setProfile(profile: string): bool {
        if (!available || busy)
            return false;
        let args = Model.powerProfileArgs(profile, snapshot.profiles);
        if (args === null)
            return false;
        messageKey = "";
        if (profile === activeProfile)
            return true;
        if (commandMissing)
            args = Model.powerProfileBusArgs("set-property", ["ActiveProfile", "s", profile]);
        requested = profile;
        stage = "set";
        const command = source();
        if (command !== null && command.run(args))
            return true;
        requested = "";
        stage = "";
        messageKey = "battery.profile_failed";
        return false;
    }

    function finished(code: int, data: string): void {
        if (stage === "set") {
            stage = "";
            if (code !== 0)
                messageKey = "battery.profile_failed";
            // Accepted or not, show what the service really has.
            read(true, true);
            return;
        }
        stage = "";
        const parsed = code !== 0 ? null
            : commandMissing ? Model.parsePowerProfilesBus(data) : Model.parsePowerProfiles(data);
        if (parsed === null) {
            failPoll();
        } else {
            // A change made elsewhere drops the notice about an earlier one.
            if (announced && lastActive !== null && lastActive !== parsed.active)
                messageKey = "";
            lastActive = parsed.active;
            // The real value decides whether the change asked for failed. The change is kept until
            // a reading answers, so the reading that follows a rejection still reports it, whatever
            // was announced before or during that reading, unless it finds the mode applied.
            if (requested !== "")
                messageKey = parsed.active === requested ? "" : "battery.profile_failed";
            requested = "";
            if (JSON.stringify(snapshot) !== JSON.stringify(parsed))
                snapshot = parsed;
            answered = true;
            retryDelay = 30000;
            retryWait.stop();
        }
        // What was just read may be older than the last announcement.
        if (stale && watchers > 0)
            read(true);
        else
            announced = false;
    }

    // The service said something changed: read the real value again.
    function changed(): void {
        announced = true;
        if (busy)
            stale = true;
        else
            read(true);
    }

    function watch(): void {
        watchers += 1;
    }

    function unwatch(): void {
        watchers = Math.max(0, watchers - 1);
    }

    // Quickshell's UPower support rejects a mode outside the three without announcing it, so the
    // D-Bus signals themselves are followed. Each line only triggers a reading; none is parsed.
    Loader {
        active: service.watchers > 0
        sourceComponent: Item {
            Process {
                id: monitor
                command: ["/usr/bin/gdbus", "monitor", "--system",
                    "--dest", "org.freedesktop.UPower.PowerProfiles",
                    "--object-path", "/org/freedesktop/UPower/PowerProfiles"]
                stdinEnabled: false
                running: true
                environment: ({LC_ALL: "C", LANG: "C"})
                stdout: SplitParser {
                    onRead: line => {
                        // gdbus monitor prints the name line first and subscribes right after. The
                        // reading that line asks for has to start a process and connect to the
                        // bus, so it normally comes after the subscription. That head start is the
                        // whole margin: nothing orders the two.
                        if (line.startsWith("The name ") || line.includes(".PropertiesChanged "))
                            service.changed();
                    }
                }
            }
            Component.onDestruction: {
                if (monitor.running && Number(monitor.processId) > 0) monitor.signal(9);
            }
        }
    }

    // Counts elapsed time, so a clock set back cannot stretch the wait after a failed reading.
    Timer { id: retryWait }

    // Created when a refresh is first asked for (the panel opening), so neither the existence
    // check nor a reading runs at startup.
    Loader {
        id: cliLoader
        active: service.wanted
        sourceComponent: LocalRunner {
            executable: "/usr/bin/powerprofilesctl"
            Component.onCompleted: check()
            onCheckedChanged: if (checked && exists) service.refresh(true)
            // A check that decided nothing (too slow) is an ended reading: the panel says so.
            onProbeEnded: service.failPoll()
            onFinished: (code, data) => service.finished(code, data)
        }
    }

    // Created once the command is known to be missing.
    Loader {
        id: busLoader
        active: service.commandMissing
        sourceComponent: LocalRunner {
            executable: "/usr/bin/busctl"
            Component.onCompleted: check()
            onCheckedChanged: if (checked && exists) service.refresh(true)
            onProbeEnded: service.failPoll()
            onFinished: (code, data) => service.finished(code, data)
        }
    }
}
