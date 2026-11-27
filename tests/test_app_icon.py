"""Window icon: workaround for QTBUG-152458 (Wayland window icons with mishandled alpha)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QSize  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402

from hydradl.ui.app import app_icon, needs_icon_alpha_workaround  # noqa: E402

PANEL = QColor("#2d617e")  # highlighted entry in the Plasma dock (Breeze Dark)


@pytest.fixture(scope="module")
def gui_app():
    app = QCoreApplication.instance()
    if app is None:
        app = QGuiApplication([])
    if not isinstance(app, QGuiApplication):
        pytest.skip("A QCoreApplication without GUI is already running")
    return app


def test_workaround_only_for_wayland_before_qt_6_12():
    assert needs_icon_alpha_workaround("wayland", (6, 10, 2))
    assert needs_icon_alpha_workaround("wayland-egl", (6, 11, 0))
    assert not needs_icon_alpha_workaround("wayland", (6, 12, 0))
    assert not needs_icon_alpha_workaround("xcb", (6, 10, 2))
    assert not needs_icon_alpha_workaround("offscreen", (6, 10, 2))


def _correct(size: int) -> QImage:
    """Icon correctly blended over the background."""
    canvas = QImage(size, size, QImage.Format.Format_ARGB32)
    canvas.fill(PANEL)
    painter = QPainter(canvas)
    painter.drawPixmap(0, 0, app_icon().pixmap(size, size))
    painter.end()
    return canvas


def _via_buggy_qt(icon, size: int) -> QImage:
    """As Qt 6.10 sends and KWin displays it: draw in ARGB32, read the bytes as premultiplied."""
    buffer = QImage(size, size, QImage.Format.Format_ARGB32)
    buffer.fill(0)
    painter = QPainter(buffer)
    painter.drawPixmap(0, 0, icon.pixmap(QSize(size, size), 1.0))
    painter.end()
    buffer.reinterpretAsFormat(QImage.Format.Format_ARGB32_Premultiplied)
    canvas = QImage(size, size, QImage.Format.Format_ARGB32)
    canvas.fill(PANEL)
    painter = QPainter(canvas)
    painter.drawImage(0, 0, buffer)
    painter.end()
    return canvas


def _max_diff(a: QImage, b: QImage) -> int:
    worst = 0
    for y in range(a.height()):
        for x in range(a.width()):
            p, q = a.pixelColor(x, y), b.pixelColor(x, y)
            worst = max(worst, abs(p.red() - q.red()), abs(p.green() - q.green()), abs(p.blue() - q.blue()))
    return worst


@pytest.mark.parametrize("size", [16, 22, 32, 48, 64, 128])
def test_compensated_icon_shows_correct_edges(gui_app, size):
    correct = _correct(size)
    # without compensation: edges about 100 steps too light
    assert _max_diff(_via_buggy_qt(app_icon(), size), correct) > 60
    # with the workaround: only rounding on nearly transparent pixels (measured at most 7 of 255)
    assert _max_diff(_via_buggy_qt(app_icon(compensate_alpha=True), size), correct) <= 8
