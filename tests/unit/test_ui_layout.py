"""
Offscreen tests for the main window layout and settings defaults.
"""

import os

import pytest

pytest.importorskip("PyQt6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def window(qapp):
    from tetraear.ui.modern import ModernTetraGUI

    win = ModernTetraGUI()
    yield win
    win.close()


@pytest.mark.unit
class TestMainWindowLayout:
    """The window must stay usable on screens below 1920x1080."""

    def test_ui_fits_1366x768(self, window, qapp):
        window.resize(1366, 768)
        qapp.processEvents()
        window._apply_initial_splitter_sizes()
        qapp.processEvents()

        assert window.minimumWidth() <= 1366
        assert window.minimumHeight() <= 768

        sizes = window._main_splitter.sizes()
        assert len(sizes) == 3
        assert all(size > 0 for size in sizes)
        assert sum(sizes) <= window.height()

    def test_initial_geometry_is_bounded_by_screen(self, window, qapp):
        screen = qapp.primaryScreen().availableGeometry()
        assert window.width() <= max(screen.width(), 640)
        assert window.height() <= max(screen.height(), 480)
        assert window.minimumWidth() <= window.width()
        assert window.minimumHeight() <= window.height()


@pytest.mark.unit
class TestBiasTeeSetting:
    def test_bias_tee_default_off(self):
        from tetraear.ui.modern import SettingsManager

        assert SettingsManager.DEFAULT_SETTINGS["bias_tee"] is False

    def test_bias_tee_checkbox_follows_settings(self, window, qapp):
        assert window.bias_tee_cb.isChecked() == bool(window.settings_manager.get("bias_tee", False))


@pytest.mark.unit
class TestWaterfallRendering:
    def test_spectrum_update_and_paint(self, qapp):
        from tetraear.ui.modern import WaterfallWidget

        widget = WaterfallWidget()
        widget.resize(800, 300)
        freqs = np.linspace(389.5e6, 392.5e6, 2048)
        powers = -90 + 20 * np.random.rand(2048)
        powers[1024] = -40

        for offset in range(3):
            widget.update_spectrum(freqs, powers + offset)
        qapp.processEvents()
        widget.grab()

        assert widget.current_fft is not None
        assert widget.current_freqs is not None
        assert len(widget.waterfall_data) == 3
        widget.deleteLater()
