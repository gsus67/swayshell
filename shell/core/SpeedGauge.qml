pragma ComponentBehavior: Bound
import QtQuick
import qs.core as Core
import "SpeedModel.js" as SpeedModel

Rectangle {
    id: gauge

    required property string title
    property var valueMbps: null
    property int scaleMax: 100
    property bool active: false
    property string modeLabel: ""

    readonly property bool hasValue: typeof valueMbps === "number" && Number.isFinite(valueMbps) && valueMbps >= 0
    readonly property real fraction: SpeedModel.dialFraction(valueMbps, scaleMax)

    function rgba(tone, alpha) {
        const a = alpha === undefined ? tone.a : alpha;
        return "rgba(" + Math.round(tone.r * 255) + "," + Math.round(tone.g * 255)
            + "," + Math.round(tone.b * 255) + "," + a + ")";
    }

    implicitWidth: 280
    implicitHeight: layout.implicitHeight + 2 * Core.Theme.spacing
    radius: Core.Theme.controlRadius
    color: Core.Theme.surfaceGlass
    border.width: Core.Theme.borderWidth
    border.color: active ? Core.Theme.accent : Core.Theme.muted

    onValueMbpsChanged: dial.requestPaint()
    onScaleMaxChanged: dial.requestPaint()
    onActiveChanged: dial.requestPaint()

    Connections {
        target: Core.Theme
        function onAccentChanged() { dial.requestPaint(); }
        function onTextChanged() { dial.requestPaint(); }
        function onMutedChanged() { dial.requestPaint(); }
        function onFontFamilyChanged() { dial.requestPaint(); }
        function onLabelFontSizeChanged() { dial.requestPaint(); }
    }

    Column {
        id: layout
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Core.Theme.spacing
        spacing: Core.Theme.menuRowSpacing

        Item {
            width: parent.width
            height: Math.max(titleText.implicitHeight, modeText.implicitHeight)

            Text {
                id: titleText
                anchors.left: parent.left
                anchors.right: modeText.left
                anchors.rightMargin: Core.Theme.menuRowSpacing
                anchors.verticalCenter: parent.verticalCenter
                text: Core.Theme.plainText(gauge.title, 48)
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: gauge.active ? Core.Theme.accent : Core.Theme.muted
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.labelFontSize
                font.bold: true
                font.capitalization: Font.AllUppercase
            }

            Text {
                id: modeText
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                text: Core.Theme.plainText(gauge.modeLabel, 24)
                textFormat: Text.PlainText
                visible: text !== ""
                color: gauge.active ? Core.Theme.accent : Core.Theme.muted
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.labelFontSize
            }
        }

        Canvas {
            id: dial
            width: parent.width
            height: 146
            renderStrategy: Canvas.Cooperative

            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d");
                if (!ctx)
                    return;
                ctx.reset();
                ctx.clearRect(0, 0, width, height);

                const cx = width / 2;
                const cy = height - 18;
                const radius = Math.max(24, Math.min(cx - 38, cy - 26));
                const trackWidth = 10;

                // Track arc (180 deg -> 360 deg).
                ctx.beginPath();
                ctx.arc(cx, cy, radius, Math.PI, 2 * Math.PI, false);
                ctx.lineWidth = trackWidth;
                ctx.lineCap = "round";
                ctx.strokeStyle = gauge.rgba(Core.Theme.muted, 0.25);
                ctx.stroke();

                // Value arc.
                const frac = gauge.fraction;
                if (gauge.hasValue && frac > 0) {
                    ctx.beginPath();
                    ctx.arc(cx, cy, radius, Math.PI, Math.PI + frac * Math.PI, false);
                    ctx.lineWidth = trackWidth;
                    ctx.lineCap = "round";
                    ctx.strokeStyle = gauge.rgba(Core.Theme.accent);
                    ctx.stroke();
                }

                // Scale ticks and labels.
                const ticks = SpeedModel.dialTicks(gauge.scaleMax);
                // The generic family covers a theme font that is not installed.
                ctx.font = Core.Theme.labelFontSize + "px " + JSON.stringify(Core.Theme.fontFamily) + ", sans-serif";
                ctx.fillStyle = gauge.rgba(Core.Theme.muted, 1);
                ctx.strokeStyle = gauge.rgba(Core.Theme.muted, 0.6);
                ctx.lineWidth = 1.5;
                ctx.textAlign = "center";
                ctx.textBaseline = "middle";

                for (let i = 0; i < ticks.length; ++i) {
                    const ratio = i / (ticks.length - 1);
                    const angle = Math.PI + ratio * Math.PI;
                    const cos = Math.cos(angle);
                    const sin = Math.sin(angle);

                    ctx.beginPath();
                    ctx.moveTo(cx + cos * (radius - 11), cy + sin * (radius - 11));
                    ctx.lineTo(cx + cos * (radius - 5), cy + sin * (radius - 5));
                    ctx.stroke();

                    const labelRadius = radius + 19;
                    ctx.fillText(SpeedModel.formatTick(ticks[i]),
                                 cx + cos * labelRadius,
                                 cy + sin * labelRadius);
                }

                // Needle.
                const needleAngle = Math.PI + frac * Math.PI;
                const needleLength = Math.max(12, radius - 14);
                ctx.beginPath();
                ctx.moveTo(cx, cy);
                ctx.lineTo(cx + Math.cos(needleAngle) * needleLength,
                           cy + Math.sin(needleAngle) * needleLength);
                ctx.lineWidth = 2.5;
                ctx.lineCap = "round";
                ctx.strokeStyle = gauge.hasValue
                    ? gauge.rgba(gauge.active ? Core.Theme.accent : Core.Theme.text, 1)
                    : gauge.rgba(Core.Theme.muted, 0.55);
                ctx.stroke();

                // Center pivot.
                ctx.beginPath();
                ctx.arc(cx, cy, 4.5, 0, 2 * Math.PI, false);
                ctx.fillStyle = gauge.hasValue
                    ? gauge.rgba(gauge.active ? Core.Theme.accent : Core.Theme.text)
                    : gauge.rgba(Core.Theme.muted, 0.55);
                ctx.fill();
            }
        }

        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: Core.Theme.menuRowSpacing

            Text {
                anchors.baseline: unitLabel.baseline
                text: gauge.hasValue ? SpeedModel.formatMbpsValue(gauge.valueMbps) : "—"
                textFormat: Text.PlainText
                color: gauge.hasValue ? Core.Theme.text : Core.Theme.muted
                opacity: gauge.hasValue ? 1 : Core.Theme.disabledControlOpacity
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.bodyFontSize * 2 + 4
                font.bold: true
            }

            Text {
                id: unitLabel
                text: "Mbps"
                textFormat: Text.PlainText
                color: Core.Theme.muted
                opacity: gauge.hasValue ? 1 : Core.Theme.disabledControlOpacity
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.bodyFontSize
            }
        }
    }
}
