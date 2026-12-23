import os
import sys

os.environ["QT_LOGGING_RULES"] = "qt.qpa.window=false;qt.text.font.db=false;default.warning=false"

from PyQt5.QtCore import Qt, qInstallMessageHandler
from PyQt5.QtWidgets import QApplication


def suppress_qt_warnings(mode, context, message):
    suppressed = (
        "OpenType support missing",
        "QColor",
        "Unable to set geometry",
        "Resulting geometry",
        "QWindowsWindow::setGeometry",
    )
    if any(s in message for s in suppressed):
        return


qInstallMessageHandler(suppress_qt_warnings)
QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    from core.ui.Popup.PopupUI import TypingPopup
except ImportError:
    from PopupUI import TypingPopup

if __name__ == "__main__":
    app = QApplication(sys.argv)
    popup = TypingPopup(embedded=False)
    sys.exit(app.exec_())
