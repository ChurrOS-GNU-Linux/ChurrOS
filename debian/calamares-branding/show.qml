/* === ChurrOS 2.0 (Debian) Calamares slideshow ===
 *
 * Variante de installer/calamares/branding/churros/show.qml para la base
 * Debian, compartida por debian/niri y debian/xfce: cada stage-into-cubic.sh
 * cambia la marca de edición por Niri o XFCE. Sin las apps Rust, que esta
 * base no lleva todavía.
 *
 * slideshowAPI 2: onActivate / onLeave on the root object.
 * Only QtQuick + calamares.slideshow — no Controls/Layouts.
 * Presentation is a bare Item (no fill). Rectangle is not a Slide
 * (no isSlide), so it stays behind as the dark background.
 */

import QtQuick 2.0;
import calamares.slideshow 1.0;

Presentation
{
    id: presentation

    titleColor: "#F5F5F5"
    textColor: "#A8A8A8"
    fontFamily: "Noto Sans"

    function nextSlide() {
        presentation.goToNextSlide();
    }

    Rectangle {
        anchors.fill: parent
        color: "#0F0F10"
        z: -1
    }

    Timer {
        id: advanceTimer
        interval: 5500
        running: presentation.activatedInCalamares
        repeat: true
        onTriggered: nextSlide()
    }

    Slide {
        Image {
            id: logo
            source: "logo.svg"
            width: 112
            height: 112
            fillMode: Image.PreserveAspectFit
            anchors.centerIn: parent
            anchors.verticalCenterOffset: -48
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: logo.bottom
            anchors.topMargin: 18
            text: "ChurrOS"
            color: "#F5F5F5"
            font.family: "Noto Sans"
            font.pixelSize: 36
            font.bold: true
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: logo.bottom
            anchors.topMargin: 62
            text: qsTr("2.0 \"Dulce de Leche\". Debian 13. @EDITION@.")
            color: "#A8A8A8"
            font.family: "Noto Sans"
            font.pixelSize: 15
        }
        Rectangle {
            width: 40
            height: 3
            radius: 2
            color: "#F97316"
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 40
        }
    }

    Slide {
        title: qsTr("Base Debian")
        centeredText: qsTr("Debian 13 \"trixie\": estable,\ncon años de actualizaciones de seguridad.")
    }

    Slide {
        title: qsTr("Escritorio @EDITION@")
        centeredText: qsTr("Ligero y rápido, con la identidad\nnaranja de ChurrOS.")
    }

    Slide {
        title: qsTr("Naranja ChurrOS")
        centeredText: qsTr("La misma paleta en el instalador,\nla barra y el escritorio.")
    }

    Slide {
        title: qsTr("Audio con PipeWire")
        centeredText: qsTr("Baja latencia y enrutamiento flexible\nlisto desde el live.")
    }

    Slide {
        title: qsTr("Listo para usar")
        centeredText: qsTr("Navegador, archivos, editor y reproductor\nya instalados.")
    }

    function onActivate() {
        presentation.currentSlide = 0;
    }

    function onLeave() {
    }
}
