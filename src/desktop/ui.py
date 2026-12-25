"""Native Qt dashboard for Android Workspace."""

from __future__ import annotations

from math import ceil

from PySide6.QtCore import Qt, Signal, QRectF, QEvent, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QShortcut, QKeySequence, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow,
    QBoxLayout, QComboBox, QFormLayout, QLineEdit, QMenu, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .appearance import app_stylesheet
from .diagnostic_view import write as write_diagnostics


def _enum_int(value) -> int:
    """Convert both PySide enum and QFlags wrappers across Qt 6 releases."""
    raw = getattr(value, "value", value)
    return int(raw() if callable(raw) else raw)


def _button(text: str, hint: str, *, checkable: bool = False, object_name: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setCheckable(checkable)
    b.setAccessibleName(hint)
    b.setToolTip(hint)
    if object_name:
        b.setObjectName(object_name)
    b.setMinimumHeight(34)
    return b


class ScreenView(QFrame):
    """Aspect-correct image surface with touch coordinates mapped to content."""

    touched = Signal(str, float, float)
    key_event = Signal(int, str, bool, int)
    input_released = Signal()

    def __init__(self, device_id: str, parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self.setObjectName("screen")
        self.setMinimumSize(120, 130)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Android screen")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.image: QImage | None = None
        self.ratio = 0.46
        self.paused = False
        self.offline = False
        self.waiting = False
        self._down = False

    def set_frame(self, image: QImage | None):
        self.image = image
        self.update()

    def content_rect(self) -> QRectF:
        bounds = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        if bounds.height() <= 0 or bounds.width() <= 0:
            return bounds
        ratio = self.image.width() / self.image.height() if self.image and self.image.height() else self.ratio
        if bounds.width() / bounds.height() > ratio:
            w = bounds.height() * ratio
            return QRectF(bounds.center().x() - w / 2, bounds.top(), w, bounds.height())
        h = bounds.width() / ratio
        return QRectF(bounds.left(), bounds.center().y() - h / 2, bounds.width(), h)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#101923"))
        target = self.content_rect()
        p.setPen(QPen(QColor("#34495a"), 1))
        p.setBrush(QColor("#15212c"))
        p.drawRoundedRect(target, 8, 8)
        if self.image and not self.image.isNull():
            p.save()
            p.setClipRect(target.adjusted(1, 1, -1, -1))
            p.drawImage(target, self.image)
            p.restore()
        else:
            p.setPen(QColor("#b7c8d7"))
            p.drawText(target, Qt.AlignmentFlag.AlignCenter, "◌\nWaiting for screen")
        if self.paused or self.offline or self.waiting:
            p.fillRect(target, QColor(8, 13, 18, 135))
            p.setPen(QColor("#f0c47c" if self.waiting else "#d2dce5"))
            message = "Reconnect window" if self.waiting else "Screen paused" if self.paused else "Device offline"
            p.drawText(target, Qt.AlignmentFlag.AlignCenter, message)
        p.end()

    def _coords(self, point, *, clamp=False):
        r = self.content_rect()
        if not r.contains(point):
            if not clamp:
                return None
            x = max(r.left(), min(r.right(), point.x()))
            y = max(r.top(), min(r.bottom(), point.y()))
            return max(0.0, min(1.0, (x - r.left()) / r.width())), max(0.0, min(1.0, (y - r.top()) / r.height()))
        return max(0.0, min(1.0, (point.x() - r.left()) / r.width())), max(0.0, min(1.0, (point.y() - r.top()) / r.height()))

    def mousePressEvent(self, event):
        coords = self._coords(event.position())
        if coords and event.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.touched.emit("down", *coords)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._down and event.buttons() & Qt.MouseButton.LeftButton:
            coords = self._coords(event.position())
            if coords:
                self.touched.emit("move", *coords)

    def mouseReleaseEvent(self, event):
        if self._down:
            coords = self._coords(event.position(), clamp=True)
            if coords:
                self.touched.emit("up", *coords)
            self._down = False

    def mouseDoubleClickEvent(self, event):
        # Continue forwarding the phone's native second tap to Android.
        if event.button() == Qt.MouseButton.LeftButton:
            coords = self._coords(event.position())
            if coords:
                self._down = True
                self.touched.emit("down", *coords)
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        self.key_event.emit(_enum_int(event.key()), event.text(), True, _enum_int(event.modifiers()))
        event.accept()

    def keyReleaseEvent(self, event):
        self.key_event.emit(_enum_int(event.key()), event.text(), False, _enum_int(event.modifiers()))
        event.accept()

    def focusOutEvent(self, event):
        self.input_released.emit()
        self._down = False
        super().focusOutEvent(event)


class DeviceHeader(QFrame):
    double_tapped = Signal()

    def mouseDoubleClickEvent(self, event):
        self.double_tapped.emit()
        super().mouseDoubleClickEvent(event)


class RenameDialog(QDialog):
    """Collect the local friendly name and symbol for one handset."""

    def __init__(self, name: str, emoji: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Private device label")
        self.setAccessibleName("Edit private device label")
        layout = QVBoxLayout(self)
        note = QLabel("This label is used in your local workspace.")
        note.setObjectName("subtle")
        layout.addWidget(note)
        form = QFormLayout()
        self.name_edit = QLineEdit(name)
        self.name_edit.setMaxLength(48)
        self.name_edit.setAccessibleName("Private display name")
        self.emoji_edit = QLineEdit(emoji)
        self.emoji_edit.setMaxLength(16)
        self.emoji_edit.setAccessibleName("Device symbol")
        form.addRow("Display name", self.name_edit)
        form.addRow("Symbol", self.emoji_edit)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self.name_edit.text().strip(), self.emoji_edit.text().strip()


class DeviceTile(QFrame):
    action = Signal(str, str, object)
    zoom_requested = Signal(str)
    pane_focus = Signal(str, str)
    rename_requested = Signal(str)
    move_requested = Signal(str, int)

    def __init__(self, device: dict, terminal_factory=None, parent=None):
        super().__init__(parent)
        self.device = dict(device)
        self.device_id = device["id"]
        self.setObjectName("tile")
        self.setProperty("selected", False)
        self.setProperty("offline", False)
        self.setProperty("zoomed", False)
        self._pane_names = ("SSH", "System", "Logcat")
        self._selected_panes = set(self._pane_names)
        self._focused_pane = "SSH"
        self._multi = False
        self._pane_widgets: dict[str, QWidget] = {}
        self._last_narrow = None
        self._compact = False
        self._build(terminal_factory)
        self.update_device(device)

    def _build(self, terminal_factory):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 7, 10, 8)
        outer.setSpacing(5)
        self.header = DeviceHeader()
        self.header.setAccessibleName("Device header; double-click to zoom")
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(9)
        self.emoji = QLabel("📱")
        self.emoji.setAccessibleName("Device icon")
        self.emoji.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.emoji.setStyleSheet("font-size:22px")
        header.addWidget(self.emoji)
        namebox = QVBoxLayout()
        namebox.setSpacing(0)
        self.name_label = QLabel("Android phone")
        self.name_label.setObjectName("device_name")
        self.identity_label = QLabel("Android · USB")
        self.identity_label.setObjectName("subtle")
        self.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.identity_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        namebox.addWidget(self.name_label)
        namebox.addWidget(self.identity_label)
        header.addLayout(namebox, 1)
        self.status_label = QLabel("Ready")
        self.status_label.setObjectName("status_pill")
        header.addWidget(self.status_label)
        self.zoom_btn = _button("↗", "Zoom this phone", object_name="quiet")
        self.zoom_btn.setFixedWidth(38)
        self.zoom_btn.clicked.connect(lambda: self.zoom_requested.emit(self.device_id))
        header.addWidget(self.zoom_btn)
        self.view_mode = "both"
        self.mode_picker = QComboBox()
        self.mode_picker.addItem("Both", "both")
        self.mode_picker.addItem("Screen", "screen")
        self.mode_picker.addItem("Terminal", "terminal")
        self.mode_picker.setAccessibleName("Zoom layout: both, screen only, or terminal only")
        self.mode_picker.setToolTip("Choose what to show in zoom view")
        self.mode_picker.setMinimumHeight(32)
        self.mode_picker.currentIndexChanged.connect(self._view_mode_changed)
        self.mode_picker.hide()
        header.addWidget(self.mode_picker)
        self.menu_btn = _button("...", "Device options: edit label or move tile", object_name="quiet")
        self.menu_btn.setFixedWidth(48)
        self.menu_btn.setStyleSheet("padding: 3px 4px;")
        self.tile_menu = QMenu(self)
        self.rename_action = self.tile_menu.addAction("Edit private name and symbol")
        self.rename_action.triggered.connect(lambda: self.rename_requested.emit(self.device_id))
        self.tile_menu.addSeparator()
        self.move_earlier_action = self.tile_menu.addAction("Move earlier")
        self.move_earlier_action.triggered.connect(lambda: self.move_requested.emit(self.device_id, -1))
        self.move_later_action = self.tile_menu.addAction("Move later")
        self.move_later_action.triggered.connect(lambda: self.move_requested.emit(self.device_id, 1))
        self.menu_btn.setMenu(self.tile_menu)
        header.addWidget(self.menu_btn)
        self.header.double_tapped.connect(lambda: self.zoom_requested.emit(self.device_id))
        outer.addWidget(self.header)

        self.body = QWidget()
        self.body_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(5)
        self.screen = ScreenView(self.device_id)
        self.screen.setMinimumHeight(90)
        self.screen.touched.connect(lambda phase, x, y: self.action.emit(self.device_id, "touch", (phase, x, y)))
        self.screen.key_event.connect(lambda key, text, down, mods: self.action.emit(
            self.device_id, "key", (key, text, down, mods)))
        self.screen.input_released.connect(lambda: self.action.emit(self.device_id, "release", None))
        self.body_layout.addWidget(self.screen, 4)

        self.side = QWidget()
        self.side_layout = QVBoxLayout(self.side)
        self.side_layout.setContentsMargins(0, 0, 0, 0)
        self.side_layout.setSpacing(5)
        controls = QVBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(5)
        pane_bar = QHBoxLayout()
        pane_bar.setContentsMargins(0, 0, 0, 0)
        pane_bar.setSpacing(5)
        self.multi_btn = _button("Select panes", "Toggle touch-friendly multi-pane selection", checkable=True)
        self.multi_btn.setAccessibleDescription("When enabled, tap pane buttons to show more than one pane.")
        self.multi_btn.toggled.connect(self._set_multi)
        pane_bar.addWidget(self.multi_btn)
        self.pane_buttons = {}
        for pane in self._pane_names:
            button = _button(pane, f"Show {pane} pane; hold Shift to add or remove it", checkable=True)
            button.setChecked(True)
            button.clicked.connect(lambda checked=False, p=pane: self._choose_pane(p, checked))
            self.pane_buttons[pane] = button
            pane_bar.addWidget(button)
        pane_bar.addStretch(1)
        controls.addLayout(pane_bar)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(5)
        self.keyboard_btn = _button("⌨", "Switch Android keyboard input mode")
        self.keyboard_btn.setFixedWidth(40)
        self.keyboard_btn.clicked.connect(self._toggle_keyboard)
        actions.addWidget(self.keyboard_btn)
        self.home_btn = _button("⌂ Home", "Send Android Home key")
        self.home_btn.clicked.connect(lambda: self._send_system_key(Qt.Key.Key_Home, ""))
        actions.addWidget(self.home_btn)
        self.back_btn = _button("‹ Back", "Send Android Back key")
        self.back_btn.clicked.connect(lambda: self._send_system_key(Qt.Key.Key_Back, ""))
        actions.addWidget(self.back_btn)
        self.rotate_btn = _button("⟳", "Rotate the Android screen orientation")
        self.rotate_btn.setFixedWidth(40)
        self.rotate_btn.clicked.connect(lambda: self.action.emit(self.device_id, "rotate", None))
        actions.addWidget(self.rotate_btn)
        self.pause_btn = _button("Ⅱ", "Pause screen mirror", checkable=True)
        self.pause_btn.setFixedWidth(40)
        self.pause_btn.toggled.connect(lambda checked: self.action.emit(self.device_id, "pause", checked))
        actions.addWidget(self.pause_btn)
        self.restart_btn = _button("↻", "Restart screen mirror")
        self.restart_btn.setFixedWidth(40)
        self.restart_btn.clicked.connect(lambda: self.action.emit(self.device_id, "restart", None))
        actions.addWidget(self.restart_btn)
        actions.addStretch(1)
        controls.addLayout(actions)
        self.side_layout.addLayout(controls)

        self.pane_host = QFrame()
        self.pane_host.setObjectName("pane_shell")
        self.pane_layout = QHBoxLayout(self.pane_host)
        self.pane_layout.setContentsMargins(7, 6, 7, 6)
        self.pane_layout.setSpacing(6)
        for pane in self._pane_names:
            if pane == "SSH" and terminal_factory:
                widget = terminal_factory(self.device_id)
                widget.input_bytes.connect(lambda data, i=self.device_id: self.action.emit(i, "input", data))
                widget.resized.connect(lambda cols, rows, i=self.device_id: self.action.emit(i, "resize", (cols, rows)))
            else:
                widget = QPlainTextEdit()
                widget.setReadOnly(pane != "SSH")
                widget.setMaximumBlockCount(1200 if pane == "Logcat" else 200)
                widget.setPlainText("Awaiting workspace stream…")
            widget.setAccessibleName(f"{pane} pane for {self.device.get('name', 'Android phone')}")
            widget.setProperty("workspace_pane", pane)
            widget.installEventFilter(self)
            self._pane_widgets[pane] = widget
        self._render_panes()
        self.side_layout.addWidget(self.pane_host, 2)
        self.body_layout.addWidget(self.side, 3)
        outer.addWidget(self.body, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 520
        if narrow != self._last_narrow:
            self._last_narrow = narrow
            self.screen.setMinimumHeight(88 if self._compact else (96 if narrow else 145))
        QTimer.singleShot(0, self._render_panes)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.FocusIn:
            pane = watched.property("workspace_pane")
            if pane:
                self._focused_pane = pane
                self.pane_focus.emit(self.device_id, pane)
        return super().eventFilter(watched, event)

    def set_compact(self, compact):
        if self._compact == compact:
            return
        self._compact = compact
        layout = self.layout()
        layout.setContentsMargins(10, 7, 10, 8) if compact else layout.setContentsMargins(12, 11, 12, 12)
        layout.setSpacing(5 if compact else 9)
        self.body_layout.setDirection(
            QBoxLayout.Direction.LeftToRight if compact else QBoxLayout.Direction.TopToBottom
        )
        self.body_layout.setStretch(0, 2 if compact else 4)
        self.body_layout.setStretch(1, 5 if compact else 3)
        self.multi_btn.setText("Multi" if compact and self._multi else "Select" if compact else
                               "Multi-select on" if self._multi else "Select panes")
        self.multi_btn.setFixedWidth(48 if compact else self.multi_btn.sizeHint().width())
        self.multi_btn.setStyleSheet("padding: 3px 4px;" if compact else "")
        for button, text in ((self.keyboard_btn, "⌨"), (self.home_btn, "⌂"), (self.back_btn, "‹"),
                             (self.rotate_btn, "⟳"), (self.pause_btn, "▶" if self.device.get("paused") else "Ⅱ"),
                             (self.restart_btn, "↻")):
            if compact:
                button.setFixedWidth(32)
                button.setText(text)
            else:
                button.setMinimumWidth(0)
                button.setMaximumWidth(16777215)
                button.setMinimumWidth(40)
                button.setText(text if button in (self.rotate_btn, self.pause_btn, self.restart_btn, self.keyboard_btn)
                                else "⌂ Home" if button is self.home_btn else "‹ Back")
        for pane, button in self.pane_buttons.items():
            if compact:
                button.setFixedWidth({"SSH": 42, "System": 55, "Logcat": 55}[pane])
                button.setStyleSheet("padding: 3px 4px;")
            else:
                button.setMinimumWidth(0)
                button.setMaximumWidth(16777215)
                button.setStyleSheet("")
        for button in (self.keyboard_btn, self.home_btn, self.back_btn, self.rotate_btn,
                       self.pause_btn, self.restart_btn):
            button.setStyleSheet("padding: 3px 4px;" if compact else "")
        self.screen.setMinimumHeight(88 if compact else (96 if self.width() < 520 else 145))
        if compact:
            self.screen.setMinimumWidth(120)
            self.side.setMinimumWidth(228)
        else:
            self.side.setMinimumWidth(0)
        self._update_pause_button()
        self._render_panes()

    def _set_multi(self, enabled):
        self._multi = enabled
        self.multi_btn.setText(("Multi" if enabled else "Select") if self._compact else
                               "Multi-select on" if enabled else "Select panes")

    def _choose_pane(self, pane, checked):
        shift = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        multi = self._multi or shift
        if multi:
            if pane in self._selected_panes and len(self._selected_panes) > 1:
                self._selected_panes.remove(pane)
            else:
                self._selected_panes.add(pane)
        elif len(self._selected_panes) == 1 and pane in self._selected_panes:
            self._selected_panes = set(self._pane_names)
        else:
            self._selected_panes = {pane}
        for name, button in self.pane_buttons.items():
            button.setChecked(name in self._selected_panes)
        self._focused_pane = pane
        self._render_panes()
        self.pane_focus.emit(self.device_id, pane)

    def _render_panes(self):
        while self.pane_layout.count():
            item = self.pane_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
        chosen = [p for p in self._pane_names if p in self._selected_panes]
        # Small tiles keep one readable pane in view while retaining the other
        # pane widgets and their live state. A wide tile shows the full split.
        if chosen and (self.width() < 520 or (self._compact and self.side.width() < 340)):
            chosen = [self._focused_pane if self._focused_pane in chosen else chosen[0]]
        elif self._compact and len(chosen) > 2:
            secondary = next((pane for pane in chosen if pane != self._focused_pane), chosen[0])
            chosen = [self._focused_pane, secondary]
        # SSH remains the principal work surface; diagnostics share the row.
        for pane in chosen:
            widget = self._pane_widgets[pane]
            widget.setMinimumHeight(48 if self._compact else (54 if self.width() < 520 else 86))
            widget.show()
            self.pane_layout.addWidget(widget, 2 if pane == "SSH" else 1)

    def _toggle_keyboard(self):
        mode = "sdk" if self.device.get("keyboard") == "uhid" else "uhid"
        self.action.emit(self.device_id, "keyboard", mode)

    def _send_system_key(self, key, text=""):
        value = _enum_int(key)
        modifiers = 0
        self.action.emit(self.device_id, "key", (value, text, True, modifiers))
        self.action.emit(self.device_id, "key", (value, text, False, modifiers))

    def update_device(self, device):
        self.device = dict(device)
        self.name_label.setText(device.get("name") or "Android phone")
        self.emoji.setText(device.get("emoji") or "📱")
        self.identity_label.setText(" · ".join(filter(None, [device.get("android"), device.get("link")])))
        state = device.get("state", "ready")
        status = device.get("status")
        if status is None:
            status = {"ready": "Connected", "waiting": "Reconnecting", "offline": "Offline"}.get(state, "Connected")
        status = str(status).strip()
        self.status_label.setText(status)
        self.status_label.setVisible(bool(status))
        self.status_label.setProperty("warning", state == "waiting")
        self.status_label.setProperty("offline", state == "offline")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.setProperty("offline", state == "offline")
        self.pause_btn.blockSignals(True)
        self.pause_btn.setChecked(bool(device.get("paused")))
        self.pause_btn.blockSignals(False)
        self._update_pause_button()
        mode = device.get("keyboard", "sdk")
        self.keyboard_btn.setText("⌨" if self._compact else "⌨ HID" if mode == "uhid" else "⌨")
        self.keyboard_btn.setAccessibleName("Use Android key events" if mode == "uhid" else "Use virtual HID keyboard")
        self.screen.ratio = max(.3, min(3.5, float(device.get("ratio", .46))))
        self.screen.paused = bool(device.get("paused"))
        self.screen.offline = state == "offline"
        self.screen.waiting = state == "waiting"
        self.screen.update()
        self.setAccessibleName(f"{device.get('name', 'Android phone')}, {status}, {device.get('link', 'connection unknown')}")
        self.screen.setAccessibleName(f"Android screen for {device.get('name', 'Android phone')}; {status}")
        self.setToolTip(self.accessibleName())
        self.update()

    def set_selected(self, selected):
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_zoomed(self, zoomed):
        self.setProperty("zoomed", zoomed)
        self.zoom_btn.setText("↙" if zoomed else "↗")
        self.zoom_btn.setAccessibleName("Return to phone grid" if zoomed else "Zoom this phone")
        self.mode_picker.setVisible(zoomed)
        self._update_pause_button()
        self._apply_view_mode()
        self.style().unpolish(self)
        self.style().polish(self)

    def set_position(self, index: int, count: int):
        self.move_earlier_action.setEnabled(index > 0)
        self.move_later_action.setEnabled(index + 1 < count)

    def _update_pause_button(self):
        paused = bool(self.device.get("paused"))
        if self.property("zoomed"):
            label = ("Resume" if paused else "Pause") if self._compact else ("Resume screen" if paused else "Pause screen")
            self.pause_btn.setText(label)
            self.pause_btn.setMinimumWidth(0)
            self.pause_btn.setMaximumWidth(16777215)
            self.pause_btn.setMinimumWidth(76 if self._compact else 122)
        else:
            self.pause_btn.setText("▶" if paused else "Ⅱ")
            self.pause_btn.setFixedWidth(32 if self._compact else 40)
        self.pause_btn.setAccessibleName("Resume screen mirror" if paused else "Pause screen mirror")

    def _view_mode_changed(self, index):
        self.view_mode = self.mode_picker.itemData(index)
        self._apply_view_mode()

    def _apply_view_mode(self):
        if self.property("zoomed"):
            self.screen.setVisible(self.view_mode != "terminal")
            self.pane_host.setVisible(self.view_mode != "screen")
        else:
            self.screen.show()
            self.pane_host.show()

    def set_frame(self, image):
        self.screen.set_frame(image)

    def feed_terminal(self, data: bytes):
        terminal = self._pane_widgets["SSH"]
        if hasattr(terminal, "feed"):
            terminal.feed(data)
        elif isinstance(terminal, QPlainTextEdit):
            if terminal.toPlainText() == "Awaiting workspace stream…":
                terminal.clear()
            terminal.insertPlainText(data.decode("utf-8", "replace"))

    def set_system(self, text):
        write_diagnostics(self._pane_widgets["System"], text, append=False)

    def append_log(self, text):
        write_diagnostics(self._pane_widgets["Logcat"], text, append=True)


class Dashboard(QMainWindow):
    """One adaptive desktop dashboard; device actions are delegated to a backend."""

    action = Signal(str, str, object)
    visibility_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Android Workspace")
        self.setMinimumSize(650, 480)
        self.resize(1440, 900)
        self.setAccessibleName("Android Workspace dashboard")
        self.setStyleSheet(app_stylesheet())
        self.devices: dict[str, dict] = {}
        self.tiles: dict[str, DeviceTile] = {}
        self._terminal_factory = None
        self._zoom_id: str | None = None
        self._selection: set[str] = set()
        self.confirm_close = None
        self._ime_saved = False
        self._ime_previous_zoom: str | None = None
        self._build()
        try:
            QGuiApplication.inputMethod().visibleChanged.connect(self._input_method_visibility_changed)
        except (AttributeError, RuntimeError):
            pass

    def _build(self):
        root = QWidget()
        root.setObjectName("root")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("topbar")
        barlayout = QHBoxLayout(bar)
        barlayout.setContentsMargins(22, 13, 22, 13)
        brand = QVBoxLayout()
        eyebrow = QLabel("DEVICE STUDIO")
        eyebrow.setObjectName("eyebrow")
        title = QLabel("Android Workspace")
        title.setObjectName("title")
        brand.addWidget(eyebrow)
        brand.addWidget(title)
        barlayout.addLayout(brand)
        barlayout.addSpacing(18)
        self.summary = QLabel("No phones connected")
        self.summary.setObjectName("subtle")
        self.summary.setAccessibleName("Connected device summary")
        barlayout.addWidget(self.summary, 1)
        self.synthetic_badge = QLabel("SYNTHETIC PREVIEW")
        self.synthetic_badge.setObjectName("status_pill")
        self.synthetic_badge.setAccessibleName("Synthetic preview; no connected-device data")
        self.synthetic_badge.hide()
        barlayout.addWidget(self.synthetic_badge)
        self.options_button = _button("Options", "Workspace options")
        self.options_button.setAccessibleName("Workspace options")
        self.options_menu = QMenu(self)
        self.autostart_action = self.options_menu.addAction("Start Android Workspace at sign-in")
        self.autostart_action.setCheckable(True)
        self.autostart_action.triggered.connect(
            lambda enabled: self.action.emit("", "autostart", bool(enabled))
        )
        self.options_button.setMenu(self.options_menu)
        self.options_button.hide()
        barlayout.addWidget(self.options_button)
        self.global_pause = _button("Pause visible", "Pause or resume visible screen mirrors", object_name="quiet")
        self.global_pause.clicked.connect(self._toggle_all)
        barlayout.addWidget(self.global_pause)
        self.retry = _button("Reconnect", "Retry device discovery")
        self.retry.clicked.connect(lambda: self.action.emit("", "retry", None))
        barlayout.addWidget(self.retry)
        layout.addWidget(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(18, 18, 18, 18)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(14)
        self.scroll.setWidget(self.grid_host)
        layout.addWidget(self.scroll, 1)
        self.setCentralWidget(root)
        self.footer = QLabel("Ready when your Android devices are.")
        self.footer.setObjectName("tiny")
        self.footer.setContentsMargins(20, 7, 20, 9)
        layout.addWidget(self.footer)
        self._shortcuts()

    def _shortcuts(self):
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.activated.connect(lambda: self._set_zoom(None))
        self._pause_shortcut = QShortcut(QKeySequence("Ctrl+Shift+P"), self)
        self._pause_shortcut.activated.connect(self._toggle_all)
        self._zoom_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self._zoom_shortcut.activated.connect(lambda: self._set_zoom(next(iter(self._selection), self._zoom_id)))
        self._escape.setEnabled(False)

    def set_devices(self, devices: list[dict]):
        incoming = {str(d["id"]): dict(d) for d in devices}
        for key in list(self.tiles):
            if key not in incoming:
                tile = self.tiles.pop(key)
                self.grid.removeWidget(tile)
                tile.deleteLater()
                self._selection.discard(key)
                if key == self._zoom_id:
                    self._zoom_id = None
        self.devices = incoming
        order = [str(d["id"]) for d in devices]
        for device_id in order:
            if device_id not in self.tiles:
                tile = DeviceTile(incoming[device_id], self._terminal_factory, self.grid_host)
                tile.action.connect(self.action)
                tile.zoom_requested.connect(self._set_zoom)
                tile.pane_focus.connect(self._pane_focused)
                tile.rename_requested.connect(self._edit_device)
                tile.move_requested.connect(lambda key, step: self.action.emit(key, "move", step))
                self.tiles[device_id] = tile
            else:
                self.tiles[device_id].update_device(incoming[device_id])
        self._rebuild_grid(order)
        for index, device_id in enumerate(order):
            self.tiles[device_id].set_position(index, len(order))
        count = len(incoming)
        ready = sum(d.get("state", "ready") == "ready" for d in incoming.values())
        self.summary.setText(f"{count} device{'s' if count != 1 else ''}  ·  {ready} ready") if count else self.summary.setText("No phones connected")
        paused = [d.get("paused", False) for d in incoming.values() if d.get("state", "ready") == "ready"]
        self.global_pause.setText("Resume visible" if paused and all(paused) else "Pause visible")
        self.global_pause.setAccessibleName(self.global_pause.text() + " screen mirrors")
        self.footer.setText("Select a tile · Ctrl+Enter to zoom · Esc to return to grid" if count else "Connect a phone by USB or use an already paired wireless device.")

    def set_preferences(self, preferences: dict):
        """Restore UI-only pane and zoom choices supplied by the app shell."""
        for device_id, state in preferences.get("devices", {}).items():
            tile = self.tiles.get(device_id)
            if not tile:
                continue
            panes = [p for p in state.get("panes", []) if p in tile._pane_names]
            tile._selected_panes = set(panes) or {"SSH"}
            focused = state.get("focused", "SSH")
            tile._focused_pane = focused if focused in tile._selected_panes else next(iter(tile._selected_panes))
            mode = state.get("view_mode", "both")
            if mode in {"both", "screen", "terminal"}:
                tile.view_mode = mode
                tile.mode_picker.setCurrentIndex(tile.mode_picker.findData(mode))
            keyboard = state.get("keyboard")
            if keyboard in {"sdk", "uhid"}:
                tile.device["keyboard"] = keyboard
                tile.update_device(tile.device)
            for pane, button in tile.pane_buttons.items():
                button.setChecked(pane in tile._selected_panes)
            tile._render_panes()
        zoom_id = preferences.get("zoom_id")
        self._zoom_id = zoom_id if zoom_id in self.tiles else None
        self._escape.setEnabled(self._zoom_id is not None)
        self._rebuild_grid()

    def preferences(self) -> dict:
        """Return restorable pane and zoom state; does not persist it."""
        return {
            "zoom_id": self._zoom_id,
            "devices": {
                device_id: {"panes": [p for p in tile._pane_names if p in tile._selected_panes],
                            "focused": tile._focused_pane,
                            "view_mode": tile.view_mode,
                            "keyboard": tile.device.get("keyboard", "sdk")}
                for device_id, tile in self.tiles.items()
            },
        }

    def set_terminal_factory(self, factory):
        """Install terminal creation before devices are added."""
        if self.tiles:
            raise RuntimeError("Set the terminal factory before set_devices().")
        self._terminal_factory = factory

    def set_autostart(self, enabled: bool | None):
        """Show/update the optional sign-in preference menu item."""
        visible = enabled is not None
        self.autostart_action.setVisible(visible)
        self.options_button.setVisible(visible)
        if visible:
            self.autostart_action.setChecked(bool(enabled))

    def rename_device(self, device_id: str, name: str, emoji: str):
        device = self.devices.get(device_id)
        if not device:
            return
        clean_name = name.strip() or device.get("name", "Android phone")
        clean_emoji = emoji.strip() or device.get("emoji", "📱")
        self.action.emit(device_id, "rename", {"name": clean_name, "emoji": clean_emoji})

    def _edit_device(self, device_id: str):
        device = self.devices.get(device_id)
        if not device:
            return
        dialog = RenameDialog(device.get("name", "Android phone"), device.get("emoji", "📱"), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.rename_device(device_id, *dialog.values())

    def _input_method_visibility_changed(self, visible: bool):
        if visible:
            if not self._ime_saved:
                self._ime_previous_zoom = self._zoom_id
                self._ime_saved = True
            focused = QApplication.focusWidget()
            tile = next((candidate for candidate in self.tiles.values()
                         if focused is candidate or (focused and candidate.isAncestorOf(focused))), None)
            if tile is None and QApplication.activeModalWidget() is None:
                selected_id = self._zoom_id or next(iter(self._selection), None)
                tile = self.tiles.get(selected_id)
            if tile:
                self._selection = {tile.device_id}
                if self._zoom_id != tile.device_id:
                    self._set_zoom(tile.device_id)
                self.scroll.ensureWidgetVisible(tile)
                QTimer.singleShot(0, lambda target=tile: self.scroll.ensureWidgetVisible(target))
        elif self._ime_saved:
            previous = self._ime_previous_zoom
            self._ime_saved = False
            self._ime_previous_zoom = None
            if previous != self._zoom_id:
                self._set_zoom(previous)

    def _rebuild_grid(self, order=None):
        ids = list(order if order is not None else self.devices)
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().hide()
        if self._zoom_id in self.tiles:
            ids = [self._zoom_id]
        else:
            self._zoom_id = None
        cols = self._columns(len(ids), self.scroll.viewport().width(), self.scroll.viewport().height())
        for col in range(max(6, self.grid.columnCount())):
            self.grid.setColumnStretch(col, 0)
        for row in range(max(6, self.grid.rowCount())):
            self.grid.setRowStretch(row, 0)
        rows = ceil(len(ids) / max(1, cols)) if ids else 1
        compact = (self.scroll.viewport().height() - 36 - 14 * (rows - 1)) / rows < 380
        for i, device_id in enumerate(ids):
            tile = self.tiles[device_id]
            tile.set_compact(compact)
            row, col = divmod(i, cols)
            self.grid.addWidget(tile, row, col)
            tile.show()
            tile.set_zoomed(device_id == self._zoom_id)
            tile.set_selected(device_id in self._selection)
        for col in range(max(1, cols)):
            self.grid.setColumnStretch(col, 1)
        for row in range(ceil(len(ids) / max(1, cols))):
            self.grid.setRowStretch(row, 1)
        if self._zoom_id:
            self.action.emit(self._zoom_id, "visible", True)

    @staticmethod
    def _columns(count, width, height):
        if count <= 1:
            return 1
        # Tile targets adapt to portrait work areas and preserve comfortable hit targets.
        target = 520 if height > width * 1.1 else 540
        cols = max(1, min(count, width // target))
        if count >= 4 and width >= 1150:
            if count == 4:
                cols = 2
            elif count == 5:
                cols = 3
            elif count == 6:
                cols = 4 if width > 2500 else 3
            else:
                cols = max(cols, min(3, count))
        return max(1, min(count, cols))

    def _set_zoom(self, device_id):
        if device_id and self._zoom_id == device_id:
            device_id = None
        old = self._zoom_id
        self._zoom_id = device_id if device_id in self.tiles else None
        self._escape.setEnabled(self._zoom_id is not None)
        if old and old != self._zoom_id:
            self.action.emit(old, "visible", False)
        if self._zoom_id:
            self._selection = {self._zoom_id}
        self._rebuild_grid()

    def _pane_focused(self, device_id, pane):
        self._selection = {device_id}
        for key, tile in self.tiles.items():
            tile.set_selected(key == device_id)
        self.action.emit(device_id, "pane", pane)

    def _toggle_all(self):
        ready = [i for i, d in self.devices.items() if d.get("state", "ready") == "ready"
                 and (self._zoom_id is None or i == self._zoom_id)]
        pause = not ready or not all(self.devices[i].get("paused", False) for i in ready)
        for i in ready:
            self.action.emit(i, "pause", pause)

    def set_frame(self, device_id: str, image: QImage):
        if device_id in self.tiles:
            self.tiles[device_id].set_frame(image)

    def feed_terminal(self, device_id: str, data: bytes):
        if device_id in self.tiles:
            self.tiles[device_id].feed_terminal(data)

    def set_system(self, device_id: str, text: str):
        if device_id in self.tiles:
            self.tiles[device_id].set_system(text)

    def append_log(self, device_id: str, text: str):
        if device_id in self.tiles:
            self.tiles[device_id].append_log(text)

    def set_status(self, text: str):
        self.footer.setText(text)

    def set_synthetic_mode(self, enabled: bool):
        self.synthetic_badge.setVisible(bool(enabled))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._rebuild_grid)

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.visibility_changed.emit(not self.isMinimized())

    def closeEvent(self, event):
        if callable(self.confirm_close) and not self.confirm_close():
            event.ignore()
            return
        self.visibility_changed.emit(False)
        super().closeEvent(event)
