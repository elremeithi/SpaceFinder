"""Headless checks for the dashboard and zoom layout."""
import unittest
from unittest.mock import Mock, patch

from spacefinder import gui


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.page = Mock()
        self.page.drive_box.winfo_children.return_value = []

    @patch.object(gui, "drives", return_value=["C:", "D:", "E:"])
    @patch.object(gui, "disk_usage", side_effect=[(100, 90, 10), OSError(), (100, 40, 60)])
    @patch.object(gui.ttk, "Label")
    @patch.object(gui.ttk, "Progressbar")
    def test_low_space_and_unreadable_drive(self, bar, label, usage, drives):
        gui.DashboardTab.refresh(self.page)
        self.assertEqual([c.kwargs["value"] for c in bar.call_args_list], [90, 40])
        texts = [c.kwargs["text"] for c in label.call_args_list]
        self.assertIn("90% used • Low space", texts)
        self.assertIn("40% used", texts)
        self.assertNotIn("D:", texts)

    @patch.object(gui, "drives", return_value=["E:"])
    @patch.object(gui, "disk_usage", return_value=(0, 0, 0))
    @patch.object(gui.ttk, "Label")
    def test_no_media_replaces_old_reading(self, label, usage, drives):
        previous = Mock()
        self.page.drive_box.winfo_children.return_value = [previous]
        gui.DashboardTab.refresh(self.page)
        previous.destroy.assert_called_once()
        self.assertIn("No readable drives", label.call_args.kwargs["text"])


class ViewportTests(unittest.TestCase):
    @patch.object(gui, "UI_SCALE", 2)
    def test_horizontal_scrollbar_can_require_vertical_scroll(self):
        view = Mock()
        view.page = Mock(spec=gui.DashboardTab)
        view.page.winfo_reqheight.return_value = 700
        view.winfo_width.return_value = 1280
        view.winfo_height.return_value = 710
        view.horizontal.winfo_reqheight.return_value = 16
        view.vertical.winfo_reqwidth.return_value = 16
        gui.TabViewport.layout(view)
        view.horizontal.grid.assert_called_once()
        view.vertical.grid.assert_called_once()
        view.canvas.configure.assert_called_with(scrollregion=(0, 0, 1760, 700))

        view.winfo_width.return_value = 1920
        gui.TabViewport.layout(view)
        view.horizontal.grid_remove.assert_called_once()
        view.vertical.grid_remove.assert_called_once()
        view.canvas.configure.assert_called_with(scrollregion=(0, 0, 1920, 710))


@unittest.skipUnless(gui.IS_WINDOWS, "Windows desktop smoke test")
class WindowsStartupTests(unittest.TestCase):
    @patch.object(gui, "load_settings", return_value=dict(gui.DEFAULT_SETTINGS))
    @patch.object(gui, "drives", return_value=[])
    def test_open_each_tab(self, drives, settings):
        app = gui.App()
        self.addCleanup(app.destroy)
        errors = []
        app.report_callback_exception = lambda kind, error, trace: errors.append(error)
        self.assertEqual(len(app.tabs), 6)
        for index, page in enumerate(app.tabs):
            app.goto(index)
            app.update()
            self.assertTrue(page.winfo_ismapped(), type(page).__name__)
        self.assertEqual(errors, [])
