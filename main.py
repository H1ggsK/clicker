"""Dog Clicker GUI

Play `click.mp3` at random intervals between a user-set min and max.

Requires: PyQt6

Run: python main.py
"""
import os
import random
import sys
from PyQt6.QtCore import Qt, QTimer, QUrl, QSettings, pyqtSignal
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSlider,
    QPushButton,
    QMessageBox,
    QSystemTrayIcon,
    QMenu,
    QStyle,
    QSpinBox,
    QDialog,
    QDialogButtonBox,
    QCheckBox,
    QTextEdit,
    QFormLayout,
)
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput


def format_secs_mmss(s: int) -> str:
    """Format seconds as MM:SS (caps at 30:00 externally)."""
    s = int(max(0, s))
    if s >= 60 * 60:
        # not expected here, but fallback
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        return f"{h:d}:{m:02d}:{sec:02d}"
    m, sec = divmod(s, 60)
    return f"{m:02d}:{sec:02d}"


class TimeSpin(QWidget):
    """
    A small composite widget that shows two spinboxes (minutes and seconds)
    and exposes a seconds() getter/setter.

    Accepts minutes 0..30 and seconds 0..59. The total is clamped to 0..1800.
    Emits valueChanged (no args) when either changes.
    """

    valueChanged = pyqtSignal()

    def __init__(self, parent=None, seconds: int = 1):
        super().__init__(parent)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        self.min_spin = QSpinBox()
        self.min_spin.setRange(0, 30)
        self.min_spin.setSuffix(" m")
        self.sec_spin = QSpinBox()
        self.sec_spin.setRange(0, 59)
        self.sec_spin.setSuffix(" s")
        layout.addWidget(self.min_spin)
        layout.addWidget(self.sec_spin)
        self.setLayout(layout)
        self.min_spin.valueChanged.connect(self._on_change)
        self.sec_spin.valueChanged.connect(self._on_change)
        self.set_seconds(seconds)

    def _on_change(self, _=None):
        # clamp to 30 minutes
        s = self.value_seconds()
        s = max(0, min(30 * 60, s))
        # ensure seconds part < 60 and minutes within 0..30
        if s != self.value_seconds():
            self.set_seconds(s)
            return
        self.valueChanged.emit()

    def value_seconds(self) -> int:
        return self.min_spin.value() * 60 + self.sec_spin.value()

    def set_seconds(self, s: int):
        s = max(0, min(30 * 60, int(s)))
        m, sec = divmod(s, 60)
        # avoid triggering too many signals
        self.min_spin.blockSignals(True)
        self.sec_spin.blockSignals(True)
        self.min_spin.setValue(m)
        self.sec_spin.setValue(sec)
        self.min_spin.blockSignals(False)
        self.sec_spin.blockSignals(False)
        self.valueChanged.emit()


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(320)
        self.settings = QSettings("DogClicker", "RandomClicks")

        self.minimize_to_tray_chk = QCheckBox("Minimize to tray on close (keep running)")
        saved = self.settings.value("minimize_to_tray", True, type=bool)
        self.minimize_to_tray_chk.setChecked(saved)

        form = QFormLayout()
        form.addRow(self.minimize_to_tray_chk)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.setLayout(layout)

    def accept(self) -> None:
        self.settings.setValue("minimize_to_tray", self.minimize_to_tray_chk.isChecked())
        super().accept()


class CreditsDialog(QDialog):
    """Simple read-only credits dialog (no editing)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Credits")
        self.setMinimumSize(360, 200)
        self.settings = QSettings("DogClicker", "RandomClicks")

        # Default credits (the ones you provided)
        default_credit = (
            "Click sound from https://www.myinstants.com/en/instant/dog-clicker-7758/.\n"
            "app.ico — icon file from https://www.flaticon.com/free-icon/dog-paw_12638/."
        )
        saved = self.settings.value("credits_text", default_credit, type=str)

        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlainText(saved)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(close_btn)

        layout = QVBoxLayout()
        layout.addWidget(QLabel("<b>Credits for click.mp3</b>"))
        layout.addWidget(self.text)
        layout.addLayout(btn_row)
        self.setLayout(layout)


class DogClicker(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Random Clicks")
        self.setMinimumSize(460, 260)

        self.settings = QSettings("DogClicker", "RandomClicks")
        if self.settings.contains("credits_text"):
            self.settings.remove("credits_text")
            self.settings.sync()

        base_path = getattr(sys, "_MEIPASS", os.path.dirname(__file__))
        self.sound_path = os.path.join(base_path, "click.mp3")

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)

        self._build_ui()

        self.running = False
        self.play_timer = None
        self.tray = None
        self.tray_available = QSystemTrayIcon.isSystemTrayAvailable()

        if not os.path.exists(self.sound_path):
            QMessageBox.warning(
                self,
                "Missing file",
                "Could not find 'click.mp3' in the same folder as main.py.\nPlease add it to enable sound.",
            )
            self.start_btn.setEnabled(False)

        # create system tray icon and menu (only if available)
        if self.tray_available:
            self._setup_tray()
        else:
            # Optionally inform the user (only once) that system tray isn't available.
            # We'll show a non-modal message box to avoid blocking.
            mb = QMessageBox(self)
            mb.setIcon(QMessageBox.Icon.Warning)
            mb.setWindowTitle("Tray not available")
            mb.setText("System tray is not available on this system. Tray features disabled.")
            mb.setStandardButtons(QMessageBox.StandardButton.Ok)
            mb.show()

    def _build_ui(self):
        layout = QVBoxLayout()

        header = QLabel("Play a clicker sound at random intervals")
        header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(header)

        # Min control (TimeSpin)
        row_min = QHBoxLayout()
        row_min.addWidget(QLabel("Min interval:"))
        self.min_time = TimeSpin(seconds=1)
        self.min_time.valueChanged.connect(self._on_min_changed)
        row_min.addWidget(self.min_time)
        layout.addLayout(row_min)

        # Max control (TimeSpin)
        row_max = QHBoxLayout()
        row_max.addWidget(QLabel("Max interval:"))
        self.max_time = TimeSpin(seconds=30)
        self.max_time.valueChanged.connect(self._on_max_changed)
        row_max.addWidget(self.max_time)
        layout.addLayout(row_max)

        # Show current min/max nicely
        self.range_label = QLabel(self._range_text())
        self.range_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.range_label)

        # Volume
        vol_row = QHBoxLayout()
        vol_row.addWidget(QLabel("Volume:"))
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(80)
        self.audio_output.setVolume(0.8)
        self.vol_slider.valueChanged.connect(self._on_volume_changed)
        vol_row.addWidget(self.vol_slider)
        layout.addLayout(vol_row)

        # Controls
        ctrl_row = QHBoxLayout()
        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self._toggle)
        ctrl_row.addWidget(self.start_btn)

        stop_btn = QPushButton("Stop")
        stop_btn.clicked.connect(self._stop)
        ctrl_row.addWidget(stop_btn)

        layout.addLayout(ctrl_row)

        # Settings & Credits buttons
        bottom_row = QHBoxLayout()
        settings_btn = QPushButton("Settings")
        settings_btn.clicked.connect(self._open_settings)
        credits_btn = QPushButton("Credits")
        credits_btn.clicked.connect(self._open_credits)
        bottom_row.addStretch()
        bottom_row.addWidget(settings_btn)
        bottom_row.addWidget(credits_btn)
        layout.addLayout(bottom_row)

        layout.addStretch()
        self.setLayout(layout)

    def _on_min_changed(self):
        # keep min <= max and at least 1s
        min_s = max(1, self.min_time.value_seconds())
        max_s = self.max_time.value_seconds()
        if min_s > max_s:
            self.max_time.set_seconds(min_s)
        # clamp to 30m
        if min_s > 30 * 60:
            self.min_time.set_seconds(30 * 60)
        self.range_label.setText(self._range_text())

    def _on_max_changed(self):
        # keep max >= min
        min_s = self.min_time.value_seconds()
        max_s = max(1, self.max_time.value_seconds())
        if max_s < min_s:
            self.min_time.set_seconds(max_s)
        # clamp to 30m
        if max_s > 30 * 60:
            self.max_time.set_seconds(30 * 60)
        self.range_label.setText(self._range_text())

    def _on_volume_changed(self, v: int):
        self.audio_output.setVolume(max(0.0, min(1.0, v / 100.0)))

    def _range_text(self) -> str:
        lo = self.min_time.value_seconds()
        hi = self.max_time.value_seconds()
        return f"Interval range: {format_secs_mmss(lo)} — {format_secs_mmss(hi)} (max 30:00)"

    def _toggle(self):
        if self.running:
            self._stop()
        else:
            self._start()

    def _start(self):
        if not os.path.exists(self.sound_path):
            QMessageBox.critical(self, "Error", "click.mp3 not found — cannot start")
            return
        self.running = True
        self.start_btn.setText("Running…")
        self._update_tray_actions()
        self._schedule_next()

    def _stop(self):
        self.running = False
        self.start_btn.setText("Start")
        self._update_tray_actions()
        if self.play_timer is not None:
            self.play_timer.stop()
            self.play_timer = None

    def _schedule_next(self):
        if not self.running:
            return
        lo = self.min_time.value_seconds()
        hi = self.max_time.value_seconds()
        if hi < lo:
            hi = lo
        delay = random.uniform(lo, hi)
        # setup single-shot timer for playing
        if self.play_timer is not None:
            self.play_timer.stop()
        self.play_timer = QTimer(self)
        self.play_timer.setSingleShot(True)
        self.play_timer.timeout.connect(self._on_play_timer)
        self.play_timer.start(int(delay * 1000))

    def _on_play_timer(self):
        # play and schedule the next one
        self._play_sound()
        QTimer.singleShot(200, self._schedule_next)

    def _play_sound(self):
        if not os.path.exists(self.sound_path):
            return
        url = QUrl.fromLocalFile(self.sound_path)
        self.player.setSource(url)
        self.player.play()

    def _setup_tray(self):
        """Create tray icon and menu, with robust icon loading."""
        style = QApplication.style()
        base_path = getattr(sys, "_MEIPASS", os.path.dirname(__file__))
        icon_path = os.path.join(base_path, "app.ico")  # prefer app.ico

        # choose icon (custom if present, otherwise Qt standard icon)
        if os.path.exists(icon_path):
            try:
                icon = QIcon(icon_path)
                # set window icon (safe-guarded)
                try:
                    self.setWindowIcon(icon)
                except Exception:
                    pass
            except Exception:
                icon = style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay)
        else:
            icon = style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay)

        # create tray BEFORE first use
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Clicker")

        menu = QMenu(self)

        # Settings
        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self._open_settings)
        menu.addAction(settings_action)

        # Credits (read-only)
        credits_action = QAction("Credits", self)
        credits_action.triggered.connect(self._open_credits)
        menu.addAction(credits_action)

        menu.addSeparator()

        # Toggle (Start/Stop)
        self.tray_action_toggle = menu.addAction("Start")
        self.tray_action_toggle.triggered.connect(self._toggle)

        # Show
        show_action = menu.addAction("Show")
        show_action.triggered.connect(self._show_window)

        menu.addSeparator()

        # Quit
        quit_action = menu.addAction("Quit")
        quit_action.triggered.connect(self._quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

        # sync tray text/state with current settings
        self._update_tray_actions()

    def _update_tray_actions(self):
        # keep the tray action text and enabled state in sync
        if not self.tray:
            return
        enabled = os.path.exists(self.sound_path)
        # disable tray toggle if sound missing
        self.tray_action_toggle.setEnabled(enabled)
        self.tray_action_toggle.setText("Stop" if self.running else "Start")
        # update tooltip with current range and credits
        default_credit = (
            "Click sound from https://www.myinstants.com/en/instant/dog-clicker-7758/.\n"
            "app.ico — icon file from https://www.flaticon.com/free-icon/dog-paw_12638/."
        )
        credits = self.settings.value("credits_text", default_credit, type=str)
        tooltip = f"Clicker — {format_secs_mmss(self.min_time.value_seconds())} — {format_secs_mmss(self.max_time.value_seconds())}\n{credits}"
        self.tray.setToolTip(tooltip)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason):
        # double-click shows the window
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_window()

    def _show_window(self):
        self.show()
        self.showNormal()
        try:
            self.activateWindow()
            self.raise_()
        except Exception:
            pass

    def _open_settings(self):
        dlg = SettingsDialog(self)
        if dlg.exec():
            self._update_tray_actions()

    def _open_credits(self):
        dlg = CreditsDialog(self)
        dlg.exec()
        self._update_tray_actions()

    def _quit(self):
        # stop timers and quit
        self._stop()
        QApplication.quit()

    def closeEvent(self, event):
        # read user's preference
        minimize_to_tray = self.settings.value("minimize_to_tray", True, type=bool)
        if minimize_to_tray and self.tray and self.tray.isVisible():
            event.ignore()
            self.hide()
            # show a brief message the first time
            self.tray.showMessage(
                "Clicker",
                "Application minimized to tray. Right-click the tray icon for options.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )
        else:
            # not minimizing: stop timers and allow close
            self._stop()
            return super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("Random Clicks")
    w = DogClicker()
    w.show()
    sys.exit(app.exec())
