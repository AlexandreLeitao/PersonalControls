import QtQuick
import QtQuick.Controls
import org.kde.kirigami as Kirigami

// As wide as its text needs. The style alone makes every button at least 80 px wide.
Button {
    // What the button acts on. A refresh can change it between the press and the release; the press counts.
    property var subject
    property var pressedSubject: null

    signal clickedFor(var subject)

    implicitWidth: Math.max(62, Math.ceil(metrics.advanceWidth(text)) + 20)
    implicitHeight: 26

    onPressed: pressedSubject = subject
    onCanceled: pressedSubject = null
    onClicked: {
        const target = pressedSubject || subject;
        pressedSubject = null;  // a later click without a press is for what is there then
        clickedFor(target);
    }

    FontMetrics {
        id: metrics
        font: Kirigami.Theme.defaultFont  // the style draws the text with it, whatever the button's own font is
    }
}
