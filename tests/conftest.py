"""Shared pytest teardown for Qt test widgets.

Several test modules create a ``QApplication`` and leave top-level widgets
(dialogs, main windows) alive.  If those widgets are still around when the
interpreter shuts down, PySide destroys them after Qt has already torn the
application down, which aborts the process with a segmentation fault even
though every test passed.  Dispose them deterministically while Qt and the
Python wrappers are still valid.
"""

from __future__ import annotations

import gc
import sys

import pytest


@pytest.fixture(scope="session", autouse=True)
def _dispose_qt_widgets_before_shutdown():
    """Delete leftover Qt widgets while the application is still alive."""

    yield

    # Only clean up when a GUI test actually loaded Qt; do not import or
    # initialize Qt for sessions that never touched widgets.
    qt_widgets = sys.modules.get("PySide6.QtWidgets")
    qt_core = sys.modules.get("PySide6.QtCore")
    if qt_widgets is None or qt_core is None:
        return

    app = qt_widgets.QApplication.instance()
    if app is None or not isinstance(app, qt_widgets.QApplication):
        return

    # Collect unreachable wrappers first, then delete every remaining
    # top-level widget (children go with their parent) and flush the deferred
    # deletions before the application is destroyed.
    gc.collect()
    for widget in app.topLevelWidgets():
        widget.deleteLater()
    qt_core.QCoreApplication.sendPostedEvents(None, qt_core.QEvent.Type.DeferredDelete)
    app.processEvents()
    gc.collect()
