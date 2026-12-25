"""Offscreen contract and layout checks for the Qt dashboard."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from desktop.ui import Dashboard
from desktop.synthetic import SCENARIOS, fixture_devices, populate


APP = QApplication.instance() or QApplication([])


def device(index=0, **overrides):
    base = {
        "id": f"test-{index}", "name": f"Sample Phone {index + 1}", "emoji": "📱",
        "link": "USB", "state": "ready", "paused": False, "keyboard": "sdk",
        "ratio": .46, "android": "Android 15", "status": "Connected",
    }
    return base | overrides


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.window = Dashboard()
        self.window.resize(1280, 800)
        self.actions = []
        self.window.action.connect(lambda *args: self.actions.append(args))

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()

    def test_scenarios_are_fictional_and_well_formed(self):
        self.assertEqual(set(SCENARIOS), {"idle", "single", "grid", "mixed", "zoom", "paused", "panes", "wireless"})
        self.assertEqual(fixture_devices("idle"), [])
        self.assertEqual(len(fixture_devices("grid")), 6)
        self.assertGreater(fixture_devices("mixed")[1]["ratio"], 1)
        self.assertEqual(fixture_devices("paused")[2]["paused"], True)
        self.assertEqual(fixture_devices("wireless")[1]["link"], "Wi-Fi")
        self.assertEqual(fixture_devices("wireless")[1]["state"], "waiting")
        self.assertEqual([d["name"] for d in fixture_devices("grid")[:4]],
                         ["Pixel 3a", "Galaxy S21", "Moto g 5G", "Redmi Note 9 Pro"])
        self.assertEqual([d["emoji"] for d in fixture_devices("grid")[:4]], ["🌻", "🪐", "🎈", "🐬"])

    def test_one_to_six_tiles_fit_inside_work_area_without_overlap(self):
        for count in range(1, 7):
            with self.subTest(count=count):
                self.window.set_devices([device(i) for i in range(count)])
                self.window.show()
                APP.processEvents()
                self.assertEqual(len(self.window.tiles), count)
                visible = [tile for tile in self.window.tiles.values() if tile.isVisible()]
                self.assertEqual(len(visible), count)
                view = self.window.scroll.viewport().rect()
                for tile in visible:
                    self.assertGreater(tile.width(), 220)
                    self.assertGreater(tile.height(), 200)
                    self.assertTrue(view.contains(tile.geometry()))
                for i, first in enumerate(visible):
                    for second in visible[i + 1:]:
                        self.assertFalse(first.geometry().intersects(second.geometry()))

    def test_updates_preserve_tile_and_terminal_state_by_id(self):
        self.window.set_devices([device(0), device(1)])
        tile = self.window.tiles["test-0"]
        tile._selected_panes = {"SSH", "Logcat"}
        tile._render_panes()
        self.window.set_devices([device(1, name="Changed label"), device(0, link="Wi-Fi")])
        self.assertIs(self.window.tiles["test-0"], tile)
        self.assertEqual(tile._selected_panes, {"SSH", "Logcat"})
        self.assertEqual(tile.device["link"], "Wi-Fi")
        self.assertEqual(list(self.window.tiles), ["test-0", "test-1"])

    def test_grid_gives_available_width_back_when_devices_leave(self):
        self.window.set_devices([device(i) for i in range(6)])
        self.window.show()
        APP.processEvents()
        self.window.set_devices([device(0)])
        APP.processEvents()
        tile = self.window.tiles["test-0"]
        self.assertGreater(tile.width(), self.window.scroll.viewport().width() * .7)

    def test_touch_only_maps_inside_aspect_fitted_video(self):
        self.window.set_devices([device()])
        tile = self.window.tiles["test-0"]
        tile.screen.resize(300, 400)
        rect = tile.screen.content_rect()
        self.assertLess(rect.width(), 300)
        self.assertEqual(tile.screen._coords(rect.center()), (.5, .5))
        self.assertIsNone(tile.screen._coords(rect.topLeft() - QPointF(3, 0)))
        self.assertEqual(tile.screen._coords(rect.topLeft() - QPointF(3, 0), clamp=True), (0.0, 0.0))

    def test_controls_emit_backend_contract_actions(self):
        self.window.set_devices([device()])
        tile = self.window.tiles["test-0"]
        tile.pause_btn.click()
        tile.restart_btn.click()
        tile.keyboard_btn.click()
        tile.rotate_btn.click()
        self.assertIn(("test-0", "pause", True), self.actions)
        self.assertIn(("test-0", "restart", None), self.actions)
        self.assertIn(("test-0", "keyboard", "uhid"), self.actions)
        self.assertIn(("test-0", "rotate", None), self.actions)
        tile._send_system_key(Qt.Key.Key_Home)
        tile._send_system_key(Qt.Key.Key_Back)
        self.assertEqual(self.actions[-4:], [
            ("test-0", "key", (int(Qt.Key.Key_Home.value), "", True, 0)),
            ("test-0", "key", (int(Qt.Key.Key_Home.value), "", False, 0)),
            ("test-0", "key", (int(Qt.Key.Key_Back.value), "", True, 0)),
            ("test-0", "key", (int(Qt.Key.Key_Back.value), "", False, 0)),
        ])

    def test_focus_loss_releases_remote_input(self):
        self.window.set_devices([device()])
        self.window.tiles["test-0"].screen.input_released.emit()
        self.assertEqual(self.actions[-1], ("test-0", "release", None))

    def test_screen_key_data_includes_press_release_and_modifiers(self):
        self.window.set_devices([device()])
        tile = self.window.tiles["test-0"]
        key = int(Qt.Key.Key_A.value)
        mods = int(Qt.KeyboardModifier.ShiftModifier.value)
        tile.screen.key_event.emit(key, "a", True, mods)
        tile.screen.key_event.emit(key, "a", False, mods)
        self.assertEqual(self.actions[-2:], [
            ("test-0", "key", (key, "a", True, mods)),
            ("test-0", "key", (key, "a", False, mods)),
        ])

    def test_zoom_and_visibility_actions(self):
        self.window.set_devices([device(0), device(1)])
        self.window.show()
        APP.processEvents()
        self.window.tiles["test-0"].zoom_btn.click()
        self.assertEqual(self.window._zoom_id, "test-0")
        self.assertTrue(self.window.tiles["test-0"].isVisible())
        self.assertFalse(self.window.tiles["test-1"].isVisible())
        self.assertIn(("test-0", "visible", True), self.actions)
        self.window._set_zoom(None)
        self.assertIn(("test-0", "visible", False), self.actions)

    def test_zoom_view_can_show_screen_or_terminal_alone(self):
        self.window.set_devices([device()])
        self.window.show()
        APP.processEvents()
        tile = self.window.tiles["test-0"]
        self.window._set_zoom("test-0")
        tile.mode_picker.setCurrentIndex(tile.mode_picker.findData("screen"))
        self.assertFalse(tile.pane_host.isVisible())
        tile.mode_picker.setCurrentIndex(tile.mode_picker.findData("terminal"))
        self.assertFalse(tile.screen.isVisible())
        self.assertTrue(tile.pane_host.isVisible())

    def test_pane_preferences_round_trip(self):
        self.window.set_devices([device()])
        self.window.set_preferences({"devices": {"test-0": {"panes": ["SSH", "Logcat"], "focused": "Logcat"}}})
        self.assertEqual(self.window.preferences()["devices"]["test-0"], {
            "panes": ["SSH", "Logcat"], "focused": "Logcat", "view_mode": "both", "keyboard": "sdk"})
        self.assertTrue(self.window.tiles["test-0"].pane_buttons["SSH"].isChecked())
        self.assertTrue(self.window.tiles["test-0"].pane_buttons["Logcat"].isChecked())

    def test_wide_tiles_show_three_panes_and_narrow_tiles_keep_one_readable(self):
        self.window.set_devices([device()])
        tile = self.window.tiles["test-0"]
        self.assertEqual(tile._selected_panes, {"SSH", "System", "Logcat"})
        tile.resize(480, 360)
        APP.processEvents()
        self.assertEqual(sum(1 for pane in tile._pane_widgets.values() if not pane.isHidden()), 1)

    def test_frame_and_synthetic_populate(self):
        image = QImage(80, 170, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.green)
        self.window.set_devices([device()])
        self.window.set_frame("test-0", image)
        self.assertIs(self.window.tiles["test-0"].screen.image, image)
        populate(self.window, "panes")
        self.assertEqual(len(self.window.tiles), 4)
        self.assertGreater(len(self.window.tiles["demo-01"]._selected_panes), 1)
        self.assertFalse(self.window.synthetic_badge.isHidden())

    def test_multi_select_button_has_accessible_name(self):
        self.window.set_devices([device()])
        button = self.window.tiles["test-0"].multi_btn
        self.assertIn("more than one pane", button.accessibleDescription())
        self.assertTrue(self.window.tiles["test-0"].screen.accessibleName())

    def test_visibility_signal_tracks_show_hide_and_close(self):
        states = []
        self.window.visibility_changed.connect(states.append)
        self.window.show()
        APP.processEvents()
        self.window.hide()
        APP.processEvents()
        self.window.close()
        self.assertIn(True, states)
        self.assertEqual(states[-1], False)


if __name__ == "__main__":
    unittest.main()
