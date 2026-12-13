import QtQuick
import qs.core as Core
import "HardwareModel.js" as Model

Item {
    id: service

    property bool nativeEnabled: true
    property var snapshot: null
    property string stage: ""
    property double nextAttempt: 0
    property int retryDelay: 30000
    property string messageKey: ""
    readonly property string message: Core.I18n.t(messageKey)
    readonly property bool busy: runner.busy || stage !== ""
    readonly property bool usingNative: nativeEnabled && upowerLoader.status === Loader.Ready
        && upowerLoader.item !== null && upowerLoader.item.available
    readonly property var effectiveSnapshot: {
        if (snapshot === null)
            return null;
        if (usingNative && upowerLoader.item.activeProfile !== "") {
            const offered = snapshot.profiles;
            return {
                active: upowerLoader.item.activeProfile,
                profiles: offered,
                hasPerformance: upowerLoader.item.hasPerformance && offered.includes("performance")
            };
        }
        return snapshot;
    }
    readonly property var profileState: Model.powerProfileState(effectiveSnapshot)
    readonly property bool available: profileState.available
    readonly property string activeProfile: profileState.active
    readonly property bool hasPerformance: profileState.hasPerformance
    readonly property var profiles: profileState.items

    function failPoll(): void {
        if (snapshot !== null)
            snapshot = null;
        stage = "";
        nextAttempt = Date.now() + retryDelay;
        retryDelay = Math.min(300000, retryDelay * 2);
    }

    function refresh(force = false): void {
        if (!runner.exists || busy)
            return;
        if (!force && Date.now() < nextAttempt)
            return;
        stage = "list";
        if (!runner.run(["list"])) {
            stage = "";
            failPoll();
        }
    }

    function setProfile(profile: string): bool {
        if (!available || busy)
            return false;
        const offered = effectiveSnapshot ? effectiveSnapshot.profiles : [];
        const args = Model.powerProfileArgs(profile, offered);
        if (args === null)
            return false;
        if (profile === activeProfile)
            return true;
        messageKey = "";
        if (usingNative && upowerLoader.item.setProfile(profile))
            return true;
        stage = "set";
        if (runner.run(args))
            return true;
        stage = "";
        messageKey = "battery.profile_failed";
        return false;
    }

    Loader {
        id: upowerLoader
        active: service.nativeEnabled && service.snapshot !== null
        source: Qt.resolvedUrl("UPowerProfilesAdapter.qml")
    }

    LocalRunner {
        id: runner
        executable: "/usr/bin/powerprofilesctl"
        onCheckedChanged: if (checked && exists) service.refresh(true)
        onFinished: (code, data) => {
            if (service.stage === "set") {
                service.stage = "";
                if (code !== 0) {
                    service.messageKey = "battery.profile_failed";
                    return;
                }
                service.messageKey = "";
                service.refresh(true);
                return;
            }
            service.stage = "";
            if (code !== 0) {
                service.failPoll();
                return;
            }
            const parsed = Model.parsePowerProfiles(data);
            if (parsed === null) {
                service.failPoll();
                return;
            }
            if (JSON.stringify(service.snapshot) !== JSON.stringify(parsed))
                service.snapshot = parsed;
            service.retryDelay = 30000;
            service.nextAttempt = 0;
        }
    }
}
