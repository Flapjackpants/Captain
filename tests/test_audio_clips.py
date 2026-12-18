"""Tests for audio clip playhead selection, timecode parsing, and audio-only captions."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from captain import config
from captain.api import ClipInfo, ResolveError, ResolveHandler
from captain.transcript import Transcript, Word


class _FakeItem:
    def __init__(
        self,
        name: str,
        *,
        track_type: str = "audio",
        track_index: int = 1,
        start: int = 0,
        end: int = 100,
        source_start: int = 0,
        source_end: int = 100,
        file_path: str = "",
    ):
        self._name = name
        self._track_type = track_type
        self._track_index = track_index
        self._start = start
        self._end = end
        self._source_start = source_start
        self._source_end = source_end
        self._file_path = file_path

    def GetName(self):
        return self._name

    def GetStart(self):
        return self._start

    def GetEnd(self):
        return self._end

    def GetSourceStartFrame(self):
        return self._source_start

    def GetSourceEndFrame(self):
        return self._source_end

    def GetTrackTypeAndIndex(self):
        return (self._track_type, self._track_index)

    def GetMediaPoolItem(self):
        fp = self._file_path
        return type("MP", (), {"GetClipProperty": lambda _s, k=None: fp if k == "File Path" else ""})()


class _FakeTimeline:
    def __init__(
        self,
        *,
        fps: str = "24",
        tc: str = "00:00:00:00",
        start_frame: int | None = None,
        start_tc: str | None = None,
        current_video_item=None,
        video_tracks: dict[int, list[_FakeItem]] | None = None,
        audio_tracks: dict[int, list[_FakeItem]] | None = None,
    ):
        self.fps = fps
        self.tc = tc
        self.start_frame = start_frame
        self.start_tc = start_tc
        self.current_video_item = current_video_item
        self.video_tracks = video_tracks or {}
        self.audio_tracks = audio_tracks or {}

    def GetName(self):
        return "Audio Timeline"

    def GetSetting(self, key: str):
        return {
            "timelineFrameRate": self.fps,
            "timelineResolutionWidth": "1920",
            "timelineResolutionHeight": "1080",
        }.get(key)

    def GetCurrentTimecode(self):
        return self.tc

    def GetStartFrame(self):
        return self.start_frame

    def GetStartTimecode(self):
        return self.start_tc

    def GetCurrentVideoItem(self):
        return self.current_video_item

    def GetTrackCount(self, track_type: str):
        tracks = self.video_tracks if track_type == "video" else self.audio_tracks
        return max(tracks.keys(), default=0)

    def GetItemListInTrack(self, track_type: str, index: int):
        tracks = self.video_tracks if track_type == "video" else self.audio_tracks
        return list(tracks.get(index, []))


def _handler_for(timeline: _FakeTimeline) -> ResolveHandler:
    project = type(
        "Project",
        (),
        {
            "GetCurrentTimeline": lambda _s: timeline,
            "GetSetting": lambda _s, k: timeline.GetSetting(k),
        },
    )()
    pm = type("PM", (), {"GetCurrentProject": lambda _s: project})()
    handler = ResolveHandler()
    handler.resolve = type("Resolve", (), {"GetProjectManager": lambda _s: pm})()
    return handler


def test_timeline_info_origin_drop_frame_and_invalid_tc():
    tl = _FakeTimeline(
        fps="24",
        start_frame=86400,
        start_tc="01:00:00:00",
        tc="01:00:02:12",
    )
    handler = _handler_for(tl)

    info = handler.timeline_info()
    assert set(info) == {"fps", "width", "height", "playhead_timecode", "playhead_frame"}
    assert info["playhead_frame"] == 86460

    tl.start_frame = 0
    assert handler.timeline_info()["playhead_frame"] == 60

    tl.start_frame = None
    tl.start_tc = None
    assert handler.timeline_info()["playhead_frame"] == 86460

    # 29.97 drop-frame including tenth-minute exception and invalid dropped frame
    tl.fps = "29.97"
    tl.tc = "00:01:00;02"
    assert handler.timeline_info()["playhead_frame"] == 1800
    tl.tc = "00:10:00;00"
    assert handler.timeline_info()["playhead_frame"] == 17982
    tl.tc = "01:00:00;00"
    assert handler.timeline_info()["playhead_frame"] == 107892
    tl.tc = "00:01:00;00"
    assert handler.timeline_info()["playhead_frame"] == 0

    # 59.94 drop-frame
    tl.fps = "59.94"
    tl.tc = "00:01:00;04"
    assert handler.timeline_info()["playhead_frame"] == 3600
    tl.tc = "00:10:00;00"
    assert handler.timeline_info()["playhead_frame"] == 35964

    # Malformed TC does not crash and preserves keys
    tl.tc = "not-a-tc"
    bad = handler.timeline_info()
    assert bad["playhead_frame"] == 0
    assert bad["playhead_timecode"] == "not-a-tc"


def test_clip_under_playhead_audio_bounds_gaps_overlaps_priority_and_invalid_tc():
    a1_first = _FakeItem("Intro.m4a", track_type="audio", track_index=1, start=86400, end=86500, file_path="")
    a2_second = _FakeItem("Voice.m4a", track_type="audio", track_index=2, start=86550, end=86700, file_path="")
    a1_overlap = _FakeItem("Overlap.m4a", track_type="audio", track_index=1, start=86600, end=86700, file_path="")
    v1_item = _FakeItem("Cam.mov", track_type="video", track_index=1, start=86400, end=86500, file_path="/tmp/cam.mov")

    tl = _FakeTimeline(
        fps="24",
        start_frame=86400,
        start_tc="01:00:00:00",
        tc="01:00:00:00",
        audio_tracks={1: [a1_first, a1_overlap], 2: [a2_second]},
    )
    handler = _handler_for(tl)

    # Start boundary inclusive, no file_path required
    clip = handler.clip_under_playhead()
    assert clip.clip_id == "audio:1:86400:0"
    assert clip.track_type == "audio"

    # End boundary exclusive (frame 86500 = 01:00:04:04) -> gap error
    tl.tc = "01:00:04:04"
    with pytest.raises(ResolveError, match="No video or audio clip"):
        handler.clip_under_playhead()

    # Single audio clip on A2 at frame 86560
    tl.tc = "01:00:06:16"
    clip2 = handler.clip_under_playhead()
    assert clip2.clip_id == "audio:2:86550:0"

    # Overlapping audio clips at frame 86620 -> dropdown error
    tl.tc = "01:00:09:04"
    with pytest.raises(ResolveError, match="dropdown"):
        handler.clip_under_playhead()

    # Invalid TC must NOT silently become frame 0 (which would match a clip at 0 if present)
    tl.audio_tracks[1].append(_FakeItem("AtZero.m4a", track_type="audio", track_index=1, start=0, end=100))
    tl.start_frame = None
    tl.start_tc = None
    tl.tc = "bad-tc"
    with pytest.raises(ResolveError, match="timecode"):
        handler.clip_under_playhead()

    # Video priority wins over audio under playhead
    tl.start_frame = 86400
    tl.start_tc = "01:00:00:00"
    tl.tc = "01:00:00:00"
    tl.video_tracks = {1: [v1_item]}
    tl.current_video_item = v1_item
    vclip = handler.clip_under_playhead()
    assert vclip.track_type == "video"
    assert vclip.clip_id == "video:1:86400:0"


def test_lua_audio_clips_integration():
    luajit = shutil.which("luajit")
    if luajit is None:
        pytest.skip("luajit not installed")
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [luajit, "tests/lua/audio_clips.lua"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"


def test_gui_audio_playhead_and_captions_offscreen(tmp_path, monkeypatch):
    PySide6 = pytest.importorskip("PySide6")
    del PySide6
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

    from captain.gui import main_window as mw
    from captain.gui.caption_dialog import CaptionSettingsDialog

    app = QApplication.instance() or QApplication([])

    config_path = tmp_path / "config.json"
    sessions = tmp_path / "sessions"
    models = tmp_path / "models"
    monkeypatch.setattr(config, "_config_path", lambda: config_path)
    monkeypatch.setattr(config, "sessions_dir", lambda: (sessions.mkdir(parents=True, exist_ok=True), sessions)[1])
    monkeypatch.setattr(config, "models_dir", lambda: (models.mkdir(parents=True, exist_ok=True), models)[1])
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *_a, **_kw: QMessageBox.StandardButton.Ok)

    a1_clip = ClipInfo(
        clip_id="audio:1:240:0",
        name="Interview_A1.m4a",
        track_type="audio",
        track_index=1,
        timeline_start_frame=240,
        timeline_end_frame=480,
        source_start_frame=0,
        source_end_frame=240,
        file_path="",
        fps=24.0,
    )
    a2_same_start = ClipInfo(
        clip_id="audio:2:240:0",
        name="Interview_A2.m4a",
        track_type="audio",
        track_index=2,
        timeline_start_frame=240,
        timeline_end_frame=480,
        source_start_frame=0,
        source_end_frame=240,
        file_path="",
        fps=24.0,
    )
    a1_second = ClipInfo(
        clip_id="audio:1:500:0",
        name="Followup_A1.m4a",
        track_type="audio",
        track_index=1,
        timeline_start_frame=500,
        timeline_end_frame=740,
        source_start_frame=0,
        source_end_frame=240,
        file_path="",
        fps=24.0,
    )

    class _GuiFakeResolve:
        def __init__(self):
            self.connected = True
            self.mode = "direct"
            self.clips = [a1_clip, a2_same_start, a1_second]
            self.playhead_clip = a1_clip
            self.caption_calls: list[tuple[ClipInfo | str, list[dict], dict]] = []
            self.capture_calls = 0

        def connect(self):
            self.connected = True

        def timeline_name(self):
            return "Podcast Audio"

        def list_clips(self):
            return list(self.clips)

        def clip_under_playhead(self):
            return self.playhead_clip

        def timeline_info(self):
            return {
                "fps": 24.0,
                "width": 1920,
                "height": 1080,
                "playhead_timecode": "00:00:10:00",
                "playhead_frame": 240,
            }

        def capture_current_frame(self, *_a, **_kw):
            self.capture_calls += 1
            raise AssertionError("capture_current_frame must not be called for audio")

        def create_captions(self, clip, captions, settings):
            self.caption_calls.append((clip, captions, settings))
            return len(captions)

    monkeypatch.setattr(
        mw,
        "extract_frame",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("extract_frame must not be called for audio")),
    )

    fake_resolve = _GuiFakeResolve()
    monkeypatch.setattr(mw, "create_resolve_handler", lambda: fake_resolve)
    window = mw.MainWindow()
    screenshots_dir = Path(".pytest_cache/captain-ui")
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    try:
        window.resize(980, 680)
        window.show()
        app.processEvents()

        # 1. Tooltip & track identity fallback
        assert "audio" in window.playhead_btn.toolTip().lower()
        assert window._find_clip_index(
            ClipInfo(
                clip_id="different-id",
                name="Interview_A2.m4a",
                track_type="audio",
                track_index=2,
                timeline_start_frame=240,
                timeline_end_frame=480,
                source_start_frame=0,
                source_end_frame=240,
                file_path="",
                fps=24.0,
            )
        ) == 1

        # 2. Click Use Playhead Clip -> selects [A1] Interview_A1.m4a
        QTest.mouseClick(window.playhead_btn, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert window.current_clip is a1_clip
        assert "[A1]" in window.clip_combo.currentText()

        single_transcript = Transcript(
            words=[
                Word(index=0, text="Hello", start=0.5, end=1.0, segment_id=0),
                Word(index=1, text="audio", start=1.1, end=1.6, segment_id=0),
                Word(index=2, text="world.", start=1.7, end=2.2, segment_id=0),
            ],
            duration=2.5,
        )
        window._show_transcript(single_transcript)
        app.processEvents()
        assert window.create_captions_btn.isEnabled()
        assert window.grab().save(str(screenshots_dir / "audio-selected.png"))

        # 3. Open real CaptionSettingsDialog via Create Captions, grab preview, accept via timer
        dialog_seen: dict[str, object] = {}

        def _drive_single_dialog():
            dlg = next(
                (w for w in app.topLevelWidgets() if isinstance(w, CaptionSettingsDialog) and w.isVisible()),
                None,
            )
            if dlg is None:
                QTimer.singleShot(10, _drive_single_dialog)
                return
            try:
                labels = [lbl.text() for lbl in dlg.findChildren(QLabel)]
                dialog_seen["neutral"] = any("neutral background" in text for text in labels)
                assert dialog_seen["neutral"], f"Expected neutral preview label, got {labels}"
                assert dlg.grab().save(str(screenshots_dir / "audio-preview.png"))
            finally:
                dlg.accept()

        QTimer.singleShot(10, _drive_single_dialog)
        QTest.mouseClick(window.create_captions_btn, Qt.MouseButton.LeftButton)
        app.processEvents()

        assert dialog_seen.get("neutral") is True
        assert fake_resolve.capture_calls == 0
        assert len(fake_resolve.caption_calls) == 1
        sent_clip, sent_captions, _ = fake_resolve.caption_calls[0]
        assert sent_clip == a1_clip
        assert sent_captions[0]["start_frame"] >= 240 + 12  # nonzero offset (240 + 0.5*24)
        assert window.current_clip is a1_clip

        # 4. Merged audio transcript spanning past first clip (240..740)
        aggregate = ClipInfo(
            clip_id="timeline:mergedaudio",
            name="Podcast Audio",
            track_type="audio",
            track_index=1,
            timeline_start_frame=240,
            timeline_end_frame=740,
            source_start_frame=0,
            source_end_frame=500,
            file_path="",
            fps=24.0,
        )
        window._apply_context(mw._TranscriptContext(aggregate, a1_clip, True, 0))
        merged_transcript = Transcript(
            words=[
                Word(index=0, text="First", start=0.5, end=1.0, segment_id=0),
                Word(index=1, text="clip.", start=1.1, end=1.5, segment_id=0),
                Word(index=2, text="Second", start=12.0, end=12.5, segment_id=1),
                Word(index=3, text="clip.", start=12.6, end=13.0, segment_id=1),
            ],
            duration=14.0,
        )
        window._show_transcript(merged_transcript)
        app.processEvents()
        assert window.create_captions_btn.isEnabled()
        assert not window.apply_btn.isEnabled()
        assert window.grab().save(str(screenshots_dir / "audio-merged.png"))

        def _drive_merged_dialog():
            dlg = next(
                (w for w in app.topLevelWidgets() if isinstance(w, CaptionSettingsDialog) and w.isVisible()),
                None,
            )
            if dlg is None:
                QTimer.singleShot(10, _drive_merged_dialog)
                return
            dlg.accept()

        QTimer.singleShot(10, _drive_merged_dialog)
        QTest.mouseClick(window.create_captions_btn, Qt.MouseButton.LeftButton)
        app.processEvents()

        assert len(fake_resolve.caption_calls) == 2
        merged_anchor, merged_captions, _ = fake_resolve.caption_calls[1]
        assert merged_anchor == a1_clip
        assert merged_captions[-1]["end_frame"] > a1_clip.timeline_end_frame
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
