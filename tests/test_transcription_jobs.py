"""Lifecycle and serialization checks for clip and timeline transcription."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from captain import config
from captain.api import ClipInfo
from captain.gui import main_window as mw
from captain.transcript import Transcript, Word


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def synthetic_transcript(text: str, *, duration: float = 1.5) -> Transcript:
    words = []
    tokens = text.split()
    step = duration / max(1, len(tokens))
    for i, token in enumerate(tokens):
        words.append(
            Word(index=i, text=token, start=i * step, end=(i + 1) * step, segment_id=0)
        )
    return Transcript(words=words, duration=duration)


def make_clip(
    clip_id: str,
    name: str,
    *,
    track_type: str = "video",
    track_index: int = 1,
    start: int = 0,
    end: int = 300,
    source_start: int = 0,
    fps: float = 30.0,
    file_path: str | None = None,
) -> ClipInfo:
    return ClipInfo(
        clip_id=clip_id,
        name=name,
        track_type=track_type,
        track_index=track_index,
        timeline_start_frame=start,
        timeline_end_frame=end,
        source_start_frame=source_start,
        source_end_frame=source_start + (end - start),
        file_path=f"/synthetic/{name.lower().replace(' ', '_')}.mov"
        if file_path is None
        else file_path,
        fps=fps,
    )


class FakeResolve:
    def __init__(self, clips: list[ClipInfo] | None = None):
        self._clips = clips or [
            make_clip("v:1:0:0", "Alpha Clip", start=0, end=300),
            make_clip("v:1:300:0", "Beta Clip", start=300, end=600),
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


class WorkerScript:
    def __init__(
        self,
        *,
        transcript: Transcript | None = None,
        error: str | None = None,
        auto_result: bool = True,
    ):
        self.transcript = transcript
        self.error = error
        self.result_gate = threading.Event()
        if auto_result:
            self.result_gate.set()
        self.finish_gate = threading.Event()
        self.run_started = threading.Event()
        self.result_emitted = threading.Event()


class _ControlledWorker(QThread):
    progress = Signal(float, str)
    finished_ok = Signal(object)
    failed = Signal(str)

    scripts: list[WorkerScript] = []
    instances: list["_ControlledWorker"] = []
    fail_starts = 0

    def _init_control(self) -> None:
        cls = type(self)
        if cls.scripts:
            self.script = cls.scripts.pop(0)
        else:
            self.script = WorkerScript(
                transcript=synthetic_transcript("unexpected result")
            )
        cls.instances.append(self)

    def start(self, priority=QThread.Priority.InheritPriority):
        cls = type(self)
        if cls.fail_starts > 0:
            cls.fail_starts -= 1
            raise RuntimeError("Synthetic start failure")
        super().start(priority)

    def run(self) -> None:
        self.script.run_started.set()
        self.progress.emit(0.25, "Synthetic progress")
        self.script.result_gate.wait(10.0)
        if self.script.error is not None:
            self.failed.emit(self.script.error)
        else:
            self.finished_ok.emit(
                self.script.transcript or synthetic_transcript("default result")
            )
        self.script.result_emitted.set()
        self.script.finish_gate.wait(10.0)


class ControlledClipWorker(_ControlledWorker):
    scripts: list[WorkerScript] = []
    instances: list["ControlledClipWorker"] = []
    fail_starts = 0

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
        self._init_control()


class ControlledTimelineWorker(_ControlledWorker):
    scripts: list[WorkerScript] = []
    instances: list["ControlledTimelineWorker"] = []
    fail_starts = 0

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
        self._init_control()


def reset_workers() -> None:
    for cls in (ControlledClipWorker, ControlledTimelineWorker):
        cls.scripts.clear()
        cls.instances.clear()
        cls.fail_starts = 0


def wait_until(app: QApplication, predicate, *, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    app.processEvents()
    return bool(predicate())


def run_with_dialog_action(
    app: QApplication, action, mode: str, seen: list[str]
) -> None:
    """Run action while accepting or rejecting the first modal QDialog."""
    timer = QTimer()
    timer.setInterval(5)

    def check_dialog() -> None:
        dlg = app.activeModalWidget()
        if isinstance(dlg, QDialog):
            seen.append(dlg.windowTitle())
            timer.stop()
            if mode == "accept":
                dlg.accept()
            else:
                dlg.reject()

    timer.timeout.connect(check_dialog)
    timer.start()
    try:
        action()
    finally:
        timer.stop()


def save_screenshot(window: mw.MainWindow, app: QApplication, name: str) -> Path:
    app.processEvents()
    path = Path(".pytest_cache/captain-ui") / name
    path.parent.mkdir(parents=True, exist_ok=True)
    ok = window.grab().save(str(path))
    assert ok and path.exists() and path.stat().st_size > 0
    return path


@pytest.fixture
def window_factory(qapp, tmp_path, monkeypatch):
    reset_workers()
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
    monkeypatch.setattr(mw, "TranscribeWorker", ControlledClipWorker)
    monkeypatch.setattr(mw, "TimelineTranscribeWorker", ControlledTimelineWorker)

    created: list[mw.MainWindow] = []

    def make_window(clips: list[ClipInfo] | None = None):
        resolve = FakeResolve(clips)
        monkeypatch.setattr(mw, "create_resolve_handler", lambda: resolve)
        window = mw.MainWindow()
        window.show()
        qapp.processEvents()
        if window.clips:
            window._select_clip_in_combo(window.clips[0])
            qapp.processEvents()
        created.append(window)
        return window, resolve

    yield make_window

    for cls in (ControlledClipWorker, ControlledTimelineWorker):
        for instance in cls.instances:
            instance.script.result_gate.set()
            instance.script.finish_gate.set()
    for cls in (ControlledClipWorker, ControlledTimelineWorker):
        for instance in cls.instances:
            if instance.isRunning():
                instance.wait(3000)
    qapp.processEvents()
    for window in created:
        if window.isVisible():
            window.close()
        window.deleteLater()
    qapp.processEvents()
    reset_workers()


def _disable_dialogs(monkeypatch, *, question_ret=QMessageBox.StandardButton.Yes):
    calls = {"question": [], "critical": [], "information": [], "warning": []}

    def question(*args, **kwargs):
        calls["question"].append(args)
        return question_ret

    def critical(*args, **kwargs):
        calls["critical"].append(args)
        return QMessageBox.StandardButton.Ok

    def information(*args, **kwargs):
        calls["information"].append(args)
        return QMessageBox.StandardButton.Ok

    def warning(*args, **kwargs):
        calls["warning"].append(args)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "critical", critical)
    monkeypatch.setattr(QMessageBox, "information", information)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    return calls


def test_clip_job_serializes_reentry_and_binds_result_to_starting_target(
    qapp, window_factory, monkeypatch
):
    calls = _disable_dialogs(monkeypatch)
    window, resolve = window_factory()
    target = resolve._clips[0]
    other = resolve._clips[1]
    script = WorkerScript(
        transcript=synthetic_transcript("alpha beta gamma"), auto_result=False
    )
    ControlledClipWorker.scripts.append(script)

    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    assert wait_until(qapp, lambda: script.run_started.is_set())
    assert len(ControlledClipWorker.instances) == 1
    worker = ControlledClipWorker.instances[0]

    for widget in (
        window.transcribe_btn,
        window.transcribe_timeline_btn,
        window.playhead_btn,
        window.refresh_btn,
        window.clip_combo,
        window.import_script_btn,
        window.import_state_btn,
        window.settings_btn,
        window.export_state_btn,
    ):
        assert not widget.isEnabled()
    assert window.view.isEnabled() is False
    assert window.current_clip.clip_id == target.clip_id
    assert window._timeline_batch_mode is False

    dialogs: list[str] = []
    run_with_dialog_action(
        qapp, lambda: window._transcribe_timeline(), "reject", dialogs
    )
    run_with_dialog_action(qapp, lambda: window._transcribe(), "reject", dialogs)
    QTest.mouseClick(window.transcribe_timeline_btn, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert dialogs == []
    assert len(ControlledClipWorker.instances) == 1
    assert len(ControlledTimelineWorker.instances) == 0
    assert window.current_clip.clip_id == target.clip_id

    save_screenshot(window, qapp, "clip-busy.png")

    # Even if current_clip changes externally, the result belongs to the
    # clip captured when the job started.
    window.current_clip = other
    script.result_gate.set()
    assert wait_until(
        qapp,
        lambda: window.view.transcript is not None
        and window.view.transcript.words[0].text == "alpha",
    )
    assert worker.isRunning()
    assert window.current_clip.clip_id == target.clip_id
    target_session = window._session_path(target)
    other_session = window._session_path(other)
    assert target_session.exists()
    assert not other_session.exists()
    loaded = Transcript.load(target_session, clean=False)
    assert [word.text for word in loaded.words] == ["alpha", "beta", "gamma"]

    # Result arrived before thread finished: controls remain protected.
    assert not window.transcribe_btn.isEnabled()
    assert not window.transcribe_timeline_btn.isEnabled()
    assert not window.clip_combo.isEnabled()
    assert not window.view.isEnabled()

    script.finish_gate.set()
    assert wait_until(qapp, lambda: not worker.isRunning() and window.worker is None)
    qapp.processEvents()
    assert window.transcribe_btn.isEnabled()
    assert window.transcribe_timeline_btn.isEnabled()
    assert window.playhead_btn.isEnabled()
    assert window.refresh_btn.isEnabled()
    assert window.clip_combo.isEnabled()
    assert window.import_script_btn.isEnabled()
    assert window.import_state_btn.isEnabled()
    assert window.settings_btn.isEnabled()
    assert window.view.isEnabled()
    assert window.apply_btn.isEnabled()
    assert [word.text for word in window.view.transcript.words] == [
        "alpha",
        "beta",
        "gamma",
    ]
    assert calls["critical"] == []

    save_screenshot(window, qapp, "clip-ready.png")


def test_timeline_job_blocks_clip_reentry_and_keeps_merged_apply_disabled(
    qapp, window_factory, monkeypatch
):
    calls = _disable_dialogs(monkeypatch)
    window, resolve = window_factory()
    merged = synthetic_transcript("merged result", duration=2.0)
    script = WorkerScript(transcript=merged, auto_result=False)
    ControlledTimelineWorker.scripts.append(script)
    dialogs: list[str] = []

    run_with_dialog_action(
        qapp,
        lambda: QTest.mouseClick(
            window.transcribe_timeline_btn, Qt.MouseButton.LeftButton
        ),
        "accept",
        dialogs,
    )
    assert wait_until(qapp, lambda: script.run_started.is_set())
    assert len(ControlledTimelineWorker.instances) == 1
    assert len(ControlledClipWorker.instances) == 0
    worker = ControlledTimelineWorker.instances[0]
    assert dialogs
    assert window._timeline_batch_mode is True
    assert window.current_clip.clip_id.startswith("timeline:")

    for widget in (
        window.transcribe_btn,
        window.transcribe_timeline_btn,
        window.playhead_btn,
        window.refresh_btn,
        window.clip_combo,
        window.import_script_btn,
        window.import_state_btn,
        window.settings_btn,
        window.export_state_btn,
    ):
        assert not widget.isEnabled()
    assert not window.view.isEnabled()

    dialogs_while_busy: list[str] = []
    run_with_dialog_action(
        qapp, lambda: window._transcribe(), "reject", dialogs_while_busy
    )
    run_with_dialog_action(
        qapp, lambda: window._transcribe_timeline(), "reject", dialogs_while_busy
    )
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert dialogs_while_busy == []
    assert len(ControlledClipWorker.instances) == 0
    assert len(ControlledTimelineWorker.instances) == 1
    assert window._timeline_batch_mode is True
    assert window.current_clip.clip_id.startswith("timeline:")

    save_screenshot(window, qapp, "timeline-busy.png")

    script.result_gate.set()
    assert wait_until(
        qapp,
        lambda: window.view.transcript is not None
        and window.view.transcript.words[0].text == "merged",
    )
    assert worker.isRunning()
    for clip in resolve._clips:
        assert not window._session_path(clip).exists()
    session_files = list(config.sessions_dir().glob("*.json"))
    assert len(session_files) == 1
    saved = Transcript.load(session_files[0], clean=False)
    assert [word.text for word in saved.words] == ["merged", "result"]

    script.finish_gate.set()
    assert wait_until(qapp, lambda: not worker.isRunning() and window.worker is None)
    qapp.processEvents()
    assert window.transcribe_btn.isEnabled()
    assert window.transcribe_timeline_btn.isEnabled()
    assert window.clip_combo.isEnabled()
    assert window.view.isEnabled()
    assert window._timeline_batch_mode is True
    assert not window.apply_btn.isEnabled()
    assert calls["critical"] == []


def test_saved_session_prompt_cancel_and_load_saved(window_factory, monkeypatch):
    calls = _disable_dialogs(monkeypatch)
    window, resolve = window_factory()
    clip_a, clip_b = resolve._clips[0], resolve._clips[1]
    saved_transcript = synthetic_transcript("saved words")
    saved_transcript.save(window._session_path(clip_b), clean=False)

    window._select_clip_in_combo(clip_a)
    window.clip_combo.blockSignals(True)
    window.clip_combo.setCurrentIndex(1)
    window.clip_combo.blockSignals(False)
    monkeypatch.setattr(window, "_choose_load_source", lambda: None)
    window._transcribe()
    assert len(ControlledClipWorker.instances) == 0
    assert calls["question"]
    assert "saved transcript exists" in calls["question"][-1][2]
    assert window.current_clip.clip_id == clip_a.clip_id
    assert window._caption_anchor_clip.clip_id == clip_a.clip_id
    assert window._timeline_batch_mode is False
    assert window.clip_combo.currentIndex() == 1
    assert window.transcribe_btn.isEnabled()

    monkeypatch.setattr(window, "_choose_load_source", lambda: "saved")
    window._transcribe()
    assert len(ControlledClipWorker.instances) == 0
    assert window.current_clip.clip_id == clip_b.clip_id
    assert window._caption_anchor_clip.clip_id == clip_b.clip_id
    assert window._timeline_batch_mode is False
    assert window.clip_combo.currentIndex() == 1
    assert [word.text for word in window.view.transcript.words] == [
        "saved",
        "words",
    ]
    assert window.transcribe_btn.isEnabled()
    assert window.view.isEnabled()


def test_failed_job_restores_previous_context_edits_and_allows_retry(
    qapp, window_factory, monkeypatch
):
    calls = _disable_dialogs(monkeypatch)
    window, resolve = window_factory()
    clip_a, clip_b = resolve._clips[0], resolve._clips[1]
    window._select_clip_in_combo(clip_b)
    previous = synthetic_transcript("previous words here now", duration=1.6)
    previous.removed = {1}
    previous.order = [0, 2, 1, 3]
    previous.silence_cuts = [(0.2, 0.4)]
    window._show_transcript(previous)
    window.view.select_word(0)
    selection_before = [
        index.row() for index in window.view.selectionModel().selectedIndexes()
    ]
    assert selection_before

    failed_script = WorkerScript(error="Synthetic failure", auto_result=False)
    ControlledTimelineWorker.scripts.append(failed_script)
    dialogs: list[str] = []
    run_with_dialog_action(
        qapp, lambda: window._transcribe_timeline(), "accept", dialogs
    )
    assert wait_until(qapp, lambda: failed_script.run_started.is_set())
    assert len(ControlledTimelineWorker.instances) == 1
    failed_worker = ControlledTimelineWorker.instances[0]
    assert window._timeline_batch_mode is True
    assert window.current_clip.clip_id.startswith("timeline:")

    failed_script.result_gate.set()
    assert wait_until(qapp, lambda: len(calls["critical"]) == 1)
    assert failed_worker.isRunning()
    assert not window.transcribe_btn.isEnabled()
    assert window.current_clip.clip_id == clip_b.clip_id
    assert window._caption_anchor_clip.clip_id == clip_b.clip_id
    assert window._timeline_batch_mode is False
    assert window.clip_combo.currentIndex() == 1
    restored = window.view.transcript
    assert restored is not None
    assert restored.removed == {1}
    assert restored.order == [0, 2, 1, 3]
    assert restored.silence_cuts == [(0.2, 0.4)]
    assert [
        index.row() for index in window.view.selectionModel().selectedIndexes()
    ] == selection_before
    assert "Transcription failed:" in calls["critical"][0][2]
    assert "Synthetic failure" in calls["critical"][0][2]

    failed_script.finish_gate.set()
    assert wait_until(
        qapp, lambda: not failed_worker.isRunning() and window.worker is None
    )
    qapp.processEvents()
    assert window.transcribe_btn.isEnabled()
    assert window.transcribe_timeline_btn.isEnabled()
    assert window.import_script_btn.isEnabled()
    assert window.settings_btn.isEnabled()
    assert window.view.isEnabled()
    assert window.apply_btn.isEnabled()
    assert window.current_clip.clip_id == clip_b.clip_id
    assert window._timeline_batch_mode is False
    save_screenshot(window, qapp, "job-failed.png")

    retry_script = WorkerScript(
        transcript=synthetic_transcript("retry works"), auto_result=False
    )
    ControlledClipWorker.scripts.append(retry_script)
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    assert wait_until(qapp, lambda: retry_script.run_started.is_set())
    assert len(ControlledClipWorker.instances) == 1
    retry_worker = ControlledClipWorker.instances[0]
    retry_script.result_gate.set()
    assert wait_until(
        qapp,
        lambda: window.view.transcript is not None
        and window.view.transcript.words[0].text == "retry",
    )
    retry_script.finish_gate.set()
    assert wait_until(
        qapp, lambda: not retry_worker.isRunning() and window.worker is None
    )
    qapp.processEvents()
    assert window.apply_btn.isEnabled()
    assert window.transcribe_btn.isEnabled()
    loaded = Transcript.load(window._session_path(clip_b), clean=False)
    assert [word.text for word in loaded.words] == ["retry", "works"]


def test_safe_close_defers_until_worker_finished(qapp, window_factory):
    window, _resolve = window_factory()
    script = WorkerScript(
        transcript=synthetic_transcript("closing safely"), auto_result=False
    )
    ControlledClipWorker.scripts.append(script)
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    assert wait_until(qapp, lambda: script.run_started.is_set())
    worker = ControlledClipWorker.instances[0]

    assert window.close() is False
    qapp.processEvents()
    assert window.isVisible()
    assert worker.isRunning()
    status = window.statusBar().currentMessage().lower()
    assert "transcription" in status or "close" in status

    script.result_gate.set()
    script.finish_gate.set()
    assert wait_until(
        qapp, lambda: not worker.isRunning() and not window.isVisible()
    )


def test_start_failure_restores_ui_and_allows_retry(qapp, window_factory, monkeypatch):
    calls = _disable_dialogs(monkeypatch)
    window, resolve = window_factory()
    previous = synthetic_transcript("previous state")
    window._show_transcript(previous)
    ControlledClipWorker.fail_starts = 1
    ControlledClipWorker.scripts.append(
        WorkerScript(transcript=synthetic_transcript("first attempt"))
    )
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert len(calls["critical"]) == 1
    assert "Synthetic start failure" in calls["critical"][0][2]
    assert window.worker is None
    assert window.current_clip.clip_id == resolve._clips[0].clip_id
    assert window.transcribe_btn.isEnabled()
    assert window.transcribe_timeline_btn.isEnabled()
    assert window.view.isEnabled()
    assert window.apply_btn.isEnabled()
    assert window.view.transcript is previous

    retry_script = WorkerScript(
        transcript=synthetic_transcript("start retry"), auto_result=False
    )
    ControlledClipWorker.scripts.append(retry_script)
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    assert wait_until(qapp, lambda: retry_script.run_started.is_set())
    worker = ControlledClipWorker.instances[-1]
    retry_script.result_gate.set()
    assert wait_until(
        qapp,
        lambda: window.view.transcript is not None
        and window.view.transcript.words[0].text == "start",
    )
    retry_script.finish_gate.set()
    assert wait_until(qapp, lambda: not worker.isRunning() and window.worker is None)
    qapp.processEvents()
    assert window.transcribe_btn.isEnabled()
    assert [word.text for word in window.view.transcript.words] == ["start", "retry"]


def test_save_failure_restores_previous_transcript_and_allows_retry(
    qapp, window_factory, monkeypatch
):
    calls = _disable_dialogs(monkeypatch)
    window, resolve = window_factory()
    clip_a, clip_b = resolve._clips[0], resolve._clips[1]
    previous = synthetic_transcript("previous transcript")
    window._show_transcript(previous)
    window.clip_combo.blockSignals(True)
    window.clip_combo.setCurrentIndex(1)
    window.clip_combo.blockSignals(False)

    original_save = Transcript.save
    state = {"remaining_failures": 1}

    def flaky_save(self, path, *, clean=False):
        if state["remaining_failures"] > 0:
            state["remaining_failures"] -= 1
            raise OSError("Synthetic save failure")
        return original_save(self, path, clean=clean)

    monkeypatch.setattr(Transcript, "save", flaky_save)
    script = WorkerScript(
        transcript=synthetic_transcript("new result"), auto_result=False
    )
    ControlledClipWorker.scripts.append(script)
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    assert wait_until(qapp, lambda: script.run_started.is_set())
    worker = ControlledClipWorker.instances[0]
    script.result_gate.set()
    assert wait_until(qapp, lambda: len(calls["critical"]) == 1)
    assert worker.isRunning()
    assert "Synthetic save failure" in calls["critical"][0][2]
    assert window.current_clip.clip_id == clip_a.clip_id
    assert window._caption_anchor_clip.clip_id == clip_a.clip_id
    assert window._timeline_batch_mode is False
    assert window.clip_combo.currentIndex() == 1
    assert window.view.transcript is previous
    assert not window.transcribe_btn.isEnabled()

    script.finish_gate.set()
    assert wait_until(qapp, lambda: not worker.isRunning() and window.worker is None)
    qapp.processEvents()
    assert window.transcribe_btn.isEnabled()
    assert window.view.isEnabled()
    assert window.view.transcript is previous
    assert window.apply_btn.isEnabled()

    retry_script = WorkerScript(
        transcript=synthetic_transcript("save retry"), auto_result=False
    )
    ControlledClipWorker.scripts.append(retry_script)
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    assert wait_until(qapp, lambda: retry_script.run_started.is_set())
    retry_worker = ControlledClipWorker.instances[-1]
    retry_script.result_gate.set()
    assert wait_until(
        qapp,
        lambda: window.view.transcript is not None
        and window.view.transcript.words[0].text == "save",
    )
    retry_script.finish_gate.set()
    assert wait_until(
        qapp, lambda: not retry_worker.isRunning() and window.worker is None
    )
    qapp.processEvents()
    assert window.current_clip.clip_id == clip_b.clip_id
    loaded = Transcript.load(window._session_path(clip_b), clean=False)
    assert [word.text for word in loaded.words] == ["save", "retry"]
    assert not window._session_path(clip_a).exists()


def test_prompt_and_script_metadata_preserved_for_clip_job(
    qapp, window_factory, monkeypatch, tmp_path
):
    _disable_dialogs(monkeypatch)
    window, resolve = window_factory()
    script_path = tmp_path / "synthetic-script.txt"
    script_path.write_text("alpha beta gamma", encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(script_path), "Scripts"),
    )
    window.import_script_btn.click()
    qapp.processEvents()
    assert window._script_tokens == ["alpha", "beta", "gamma"]

    job_script = WorkerScript(
        transcript=synthetic_transcript("alpha beta gamma"), auto_result=False
    )
    ControlledClipWorker.scripts.append(job_script)
    QTest.mouseClick(window.transcribe_btn, Qt.MouseButton.LeftButton)
    assert wait_until(qapp, lambda: job_script.run_started.is_set())
    worker = ControlledClipWorker.instances[0]
    assert worker.initial_prompt == "alpha beta gamma"
    job_script.result_gate.set()
    assert wait_until(
        qapp,
        lambda: window.view.transcript is not None
        and window.view.transcript.words[0].text == "alpha",
    )
    assert window.view.transcript.script_text == "alpha beta gamma"
    assert window.script_panel.isVisible()
    job_script.finish_gate.set()
    assert wait_until(qapp, lambda: not worker.isRunning() and window.worker is None)
    qapp.processEvents()
    saved = Transcript.load(window._session_path(resolve._clips[0]), clean=False)
    assert saved.script_text == "alpha beta gamma"
