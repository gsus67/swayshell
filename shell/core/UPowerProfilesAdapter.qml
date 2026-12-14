import QtQuick
import Quickshell.Services.UPower
import "HardwareModel.js" as Model

QtObject {
    id: adapter

    readonly property bool available: PowerProfiles !== null && PowerProfiles !== undefined
        && PowerProfiles.profile !== undefined
    readonly property string activeProfile: available
        ? Model.upowerProfileName(PowerProfiles.profile, PowerProfile) : ""
    readonly property bool hasPerformance: available && Boolean(PowerProfiles.hasPerformanceProfile)

    function setProfile(name: string): bool {
        if (!available || (name === "performance" && !hasPerformance))
            return false;
        const target = Model.upowerProfileValue(name, PowerProfile);
        if (target === null)
            return false;
        PowerProfiles.profile = target;
        return true;
    }
}
