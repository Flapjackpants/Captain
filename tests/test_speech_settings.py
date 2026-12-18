"""Black-box UI and MainWindow tests for configurable speech detection."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from captain import config
from captain.api import ClipInfo
from captain.gui import main_window as mw
from captain.gui.settings_dialog import SettingsDialog
from captain.transcript import Transcript, Word


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_clip(clip_id: str, name: str, start: int = 0, end: int = 300) -> ClipInfo:
    return ClipInfo(
        clip_id=clip_id,
        name=name,
        track_type="audio",
        track_index=1,
        timeline_start_frame=start,
        timeline_end_frame=end,
        source_start_frame=0,
        source_end_frame=end - start,
        file_path=f"/synthetic/{name.lower().replace(' ', '_')}.m4a",
        fps=30.0,
    )


class FakeResolve:
    def __init__(self, clips: list[ClipInfo] | None = None):
        self._clips = clips or [
            _make_clip("a:1:0:0", "Alpha Audio", start=0, end=300),
            _make_clip("a:1:300:0", "Beta Audio", start=300, end=600),
        ]
        self.connected = True
        self.mode = "direct"

    def connect(self) -> None:
        self.connected = True

    def list_clips(self) -> list[ClipInfo]:
        return list(self._clips)

    def timeline_name(self) -> str:
        return "Synthetic Timeline"

    def clip_under_playhead(self) -> ClipInfo:
        return self._clips[0]


class _CapturingClipWorker(QThread):
    progress = Signal(float, str)
    finished_ok = Signal(object)
    failed = Signal(str)

    captured: list[tuple[object, str]] = []

    def __init__(
        self,
        clip: ClipInfo,
        transcriber,
        language,
        resolve,
        parent=None,
        *,
        initial_prompt: str | None = None,
    ):
        super().__init__(parent)
        self.clip = clip
        self.transcriber = transcriber
        self.language = language
        self.resolve = resolve
        self.initial_prompt = initial_prompt
        self._done = threading.Event()

    def run(self) -> None:
        type(self).captured.append((self.transcriber, self.transcriber.speech_detection))
        self.finished_ok.emit(
            Transcript(
                words=[Word(index=0, text="ok", start=0.0, end=0.5, segment_id=0)],
                duration=1.0,
                source_path=self.clip.file_path,
            )
        )
        self._done.set()


class _CapturingTimelineWorker(QThread):
    progress = Signal(float, str)
    finished_ok = Signal(object)
    failed = Signal(str)

    captured: list[tuple[object, str]] = []

    def __init__(
        self,
        clips: list[ClipInfo],
        transcriber,
        language: str,
        resolve,
        timeline_start_frame: int,
        fps: float,
        timeline_name: str,
        parent=None,
        *,
        initial_prompt: str | None = None,
    ):
        super().__init__(parent)
        self.clips = clips
        self.transcriber = transcriber
        self.language = language
        self.resolve = resolve
        self.timeline_start_frame = timeline_start_frame
        self.fps = fps
        self.timeline_name = timeline_name
        self.initial_prompt = initial_prompt
        self._done = threading.Event()

    def run(self) -> None:
        type(self).captured.append((self.transcriber, self.transcriber.speech_detection))
        self.finished_ok.emit(
            Transcript(
                words=[Word(index=0, text="ok", start=0.0, end=0.5, segment_id=0)],
                duration=2.0,
                source_path=f"timeline:{self.timeline_name}",
            )
        )
        self._done.set()


def _wait_until(app: QApplication, predicate, *, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    app.processEvents()
    return bool(predicate())


def _save_dialog_screenshot(dlg: QDialog, app: QApplication, filename: str) -> Path:
    dlg.adjustSize()
    app.processEvents()
    path = Path(".pytest_cache/captain-ui") / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    ok = dlg.grab().save(str(path))
    assert ok and path.exists() and path.stat().st_size > 0
    return path


def _assert_dialog_layout_sane(dlg: SettingsDialog) -> None:
    box = dlg.findChild(QDialogButtonBox)
    assert box is not None
    ok_btn = box.button(QDialogButtonBox.StandardButton.Ok)
    cancel_btn = box.button(QDialogButtonBox.StandardButton.Cancel)
    assert ok_btn is not None and cancel_btn is not None
    assert ok_btn.isVisible() and cancel_btn.isVisible()
    assert ok_btn.width() > 20 and cancel_btn.width() > 20
    assert dlg.speech_detection_combo.isVisible()
    assert dlg.speech_detection_combo.height() > 10
    assert dlg.speech_detection_combo.width() > 40
    assert dlg.model_combo.isVisible()


def _drive_settings_dialog(
    app: QApplication,
    window: mw.MainWindow,
    *,
    select_speech: str | None = None,
    select_model: str | None = None,
    accept: bool = True,
    screenshot: str | None = None,
    screenshot_after: bool = False,
) -> dict[str, str]:
    seen: dict[str, str] = {}
    timer = QTimer()
    timer.setInterval(5)

    def on_tick() -> None:
        dlg = app.activeModalWidget()
        if not isinstance(dlg, SettingsDialog):
            return
        timer.stop()
        seen["initial_speech"] = dlg.speech_detection_combo.currentData()
        seen["initial_text"] = dlg.speech_detection_combo.currentText()
        seen["tooltip"] = dlg.speech_detection_combo.toolTip()
        _assert_dialog_layout_sane(dlg)

        if screenshot is not None and not screenshot_after:
            _save_dialog_screenshot(dlg, app, screenshot)

        if select_speech is not None:
            idx = dlg.speech_detection_combo.findData(select_speech)
            assert idx >= 0
            dlg.speech_detection_combo.setCurrentIndex(idx)
            app.processEvents()

        if select_model is not None:
            dlg.model_combo.setCurrentText(select_model)
            app.processEvents()

        if screenshot is not None and screenshot_after:
            _save_dialog_screenshot(dlg, app, screenshot)

        box = dlg.findChild(QDialogButtonBox)
        btn = box.button(
            QDialogButtonBox.StandardButton.Ok
            if accept
            else QDialogButtonBox.StandardButton.Cancel
        )
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)

    timer.timeout.connect(on_tick)
    timer.start()
    try:
        window._open_settings()
    finally:
        timer.stop()
    assert "initial_speech" in seen
    return seen


@pytest.fixture
def isolated_window(qapp, tmp_path, monkeypatch):
    _CapturingClipWorker.captured.clear()
    _CapturingTimelineWorker.captured.clear()

    config_path = tmp_path / "config.json"
    sessions = tmp_path / "sessions"
    models = tmp_path / "models"

    def sessions_dir() -> Path:
        sessions.mkdir(parents=True, exist_ok=True)
        return sessions

    def models_dir() -> Path:
        models.mkdir(parents=True, exist_ok=True)
        return models

    monkeypatch.setattr(config, "_config_path", lambda: config_path)
    monkeypatch.setattr(config, "sessions_dir", sessions_dir)
    monkeypatch.setattr(config, "models_dir", models_dir)
    monkeypatch.setattr(mw, "TranscribeWorker", _CapturingClipWorker)
    monkeypatch.setattr(mw, "TimelineTranscribeWorker", _CapturingTimelineWorker)

    created: list[mw.MainWindow] = []

    def make_window(initial_cfg: dict | None = None) -> tuple[mw.MainWindow, Path]:
        if initial_cfg is not None:
            config_path.write_text(json.dumps(initial_cfg))
        resolve = FakeResolve()
        monkeypatch.setattr(mw, "create_resolve_handler", lambda: resolve)
        window = mw.MainWindow()
        window.show()
        qapp.processEvents()
        if window.clips:
            window._select_clip_in_combo(window.clips[0])
            qapp.processEvents()
        created.append(window)
        return window, config_path

    yield make_window

    for window in created:
        if window.worker is not None and window.worker.isRunning():
            window.worker.wait(3000)
        if window.isVisible():
            window.close()
        window.deleteLater()
    qapp.processEvents()
    _CapturingClipWorker.captured.clear()
    _CapturingTimelineWorker.captured.clear()


def test_settings_roundtrip_accept_cancel_and_screenshots(qapp, isolated_window):
    window, config_path = isolated_window()
    assert window.cfg["speech_detection"] == "standard"
    assert window.transcriber.speech_detection == "standard"

    # 1. Open with default "standard", capture screenshot, change to "sensitive" and accept.
    seen1 = _drive_settings_dialog(
        qapp,
        window,
        select_speech="sensitive",
        accept=True,
        screenshot="speech-standard.png",
    )
    assert seen1["initial_speech"] == "standard"
    assert seen1["initial_text"] == "Standard"
    assert "quieter" in seen1["tooltip"].lower()
    assert "slower" in seen1["tooltip"].lower()
    assert window.cfg["speech_detection"] == "sensitive"
    assert window.cfg["whisper_model_chosen"] is False
    saved = json.loads(config_path.read_text())
    assert saved["speech_detection"] == "sensitive"
    assert saved["whisper_model_chosen"] is False

    # 2. Reopen (shows "Sensitive"), capture screenshot, change to "off" and cancel.
    seen2 = _drive_settings_dialog(
        qapp,
        window,
        select_speech="off",
        accept=False,
        screenshot="speech-sensitive.png",
    )
    assert seen2["initial_speech"] == "sensitive"
    assert seen2["initial_text"] == "Sensitive"
    assert window.cfg["speech_detection"] == "sensitive"
    assert json.loads(config_path.read_text())["speech_detection"] == "sensitive"

    # 3. Reopen again (still "Sensitive"), switch to "off" and capture screenshot before accepting.
    seen3 = _drive_settings_dialog(
        qapp,
        window,
        select_speech="off",
        accept=True,
        screenshot="speech-off.png",
        screenshot_after=True,
    )
    assert seen3["initial_speech"] == "sensitive"
    assert window.cfg["speech_detection"] == "off"
    assert json.loads(config_path.read_text())["speech_detection"] == "off"


def test_legacy_and_corrupt_config_fall_back_to_standard(qapp, isolated_window):
    window, _ = isolated_window({"whisper_model": "medium", "speech_detection": "broken"})
    assert window.cfg["speech_detection"] == "standard"
    assert window.transcriber.speech_detection == "standard"


def test_same_model_updates_transcriber_in_place_and_model_change_replaces(
    qapp, isolated_window
):
    window, _ = isolated_window()
    initial_transcriber = window.transcriber
    sentinel_model = object()
    initial_transcriber._model = sentinel_model

    # Changing only speech_detection keeps the same Transcriber and loaded model.
    _drive_settings_dialog(qapp, window, select_speech="sensitive", accept=True)
    assert window.transcriber is initial_transcriber
    assert window.transcriber._model is sentinel_model
    assert window.transcriber.speech_detection == "sensitive"

    # Changing the model replaces Transcriber and carries over the speech_detection.
    _drive_settings_dialog(
        qapp, window, select_speech="off", select_model="medium", accept=True
    )
    assert window.transcriber is not initial_transcriber
    assert window.transcriber.model_name == "medium"
    assert window.transcriber._model is None
    assert window.transcriber.speech_detection == "off"
    assert window.cfg["whisper_model_chosen"] is True


def test_speech_detection_flows_to_single_and_timeline_jobs(qapp, isolated_window):
    window, _ = isolated_window()
    _drive_settings_dialog(qapp, window, select_speech="off", accept=True)

    window._transcribe()
    assert _wait_until(
        qapp,
        lambda: len(_CapturingClipWorker.captured) == 1 and not window._is_busy(),
    )
    assert _CapturingClipWorker.captured[0] == (window.transcriber, "off")

    seen: list[str] = []
    timer = QTimer()
    timer.setInterval(5)

    def accept_timeline_dialog() -> None:
        dlg = qapp.activeModalWidget()
        if isinstance(dlg, QDialog) and dlg.windowTitle() == "Transcribe Open Timeline":
            seen.append(dlg.windowTitle())
            timer.stop()
            dlg.accept()

    timer.timeout.connect(accept_timeline_dialog)
    timer.start()
    try:
        window._transcribe_timeline()
    finally:
        timer.stop()
    assert seen == ["Transcribe Open Timeline"]
    assert _wait_until(
        qapp,
        lambda: len(_CapturingTimelineWorker.captured) == 1 and not window._is_busy(),
    )
    assert _CapturingTimelineWorker.captured[0] == (window.transcriber, "off")
