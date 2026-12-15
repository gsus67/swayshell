pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Services.Polkit
import qs.core

// Polkit agent hosted by the separate authentication service.
// Authenticates one request at a time and shows the themed password prompt of PolkitPromptWindow. The registration is
// best effort: when the session already has an agent, that agent is left alone
// and a single log line reports registration failure. Service privileges stay intact.
Scope {
    id: service

    property string focusedOutput: ""
    property bool blocked: false
    property var activeFlow: null
    property var dismissedFlow: null
    property bool registrationReported: false

    function syncFlow(): void {
        const candidate = agent.flow && (!agent.flow.isCompleted
            || (agent.flow.isSuccessful === false && agent.flow.isCancelled === false))
            && agent.flow !== dismissedFlow
            ? agent.flow : null;
        if (candidate === activeFlow)
            return;
        activeFlow = candidate;
        if (blocked)
            dismiss();
    }

    function dismiss(): void {
        const current = activeFlow;
        dismissedFlow = current;
        activeFlow = null;
        if (current && !current.isCompleted)
            current.cancelAuthenticationRequest();
    }

    onBlockedChanged: if (blocked) dismiss()

    function reportRegistration(): void {
        if (agent.isRegistered || registrationReported)
            return;
        registrationReported = true;
        console.log(I18n.t("polkit.agent_already_registered"));
    }

    PolkitAgent {
        id: agent

        path: "/org/quickshell/PolkitAgent"
        onFlowChanged: service.syncFlow()
        onAuthenticationRequestStarted: service.syncFlow()
    }

    Connections {
        target: service.activeFlow
        ignoreUnknownSignals: true

        function onIsCompletedChanged(): void {
            service.syncFlow();
        }
    }

    // Check registration once after startup without retrying or replacing
    // an existing agent. The native API does not expose the failure reason.
    Timer {
        id: registrationProbe
        interval: 3000
        repeat: false
        running: true
        onTriggered: service.reportRegistration()
    }

    PolkitPromptWindow {
        id: promptWindow

        flow: service.activeFlow
        focusedOutput: service.focusedOutput
        onCancelled: service.dismiss()
    }
}
