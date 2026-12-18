from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

import captain.api as api
from captain.api import ClipInfo, ResolveError, ResolveHandler


class RenderProject:
    def __init__(self):
        self.settings = None
        self.settings_calls = []
        self.render_settings = {"SelectAllFrames": True}
        self.format_codec = {"format": "mov", "codec": "H264"}
        self.deleted = []
        self.starts = []
        self.jobs = {}
        self.job_path = None
        self.selected_formats = []
        self.rendering = False
        self.status = {"JobStatus": "Complete", "CompletionPercentage": 100}
        self._job_seq = 0

    def GetRenderSettings(self):
        return dict(self.render_settings)

    def GetCurrentRenderFormatAndCodec(self):
        return dict(self.format_codec)

    def SetCurrentRenderFormatAndCodec(self, fmt, codec):
        self.selected_formats.append((fmt, codec))
        self.format_codec = {"format": fmt, "codec": codec}
        return True

    def GetRenderFormats(self):
        return {"QuickTime": "mov", "Wave": "wav"}

    def GetRenderCodecs(self, render_format):
        assert render_format in {"wav", "mov", "mp4"}
        if render_format == "wav":
            return {"Linear PCM": "LinearPCM"}
        return {"H.264": "H264"}

    def SetRenderSettings(self, settings):
        self.settings = dict(settings)
        self.settings_calls.append(dict(settings))
        self.render_settings = dict(settings)
        return True

    def AddRenderJob(self):
        self._job_seq += 1
        job_id = f"job-{self._job_seq}"
        extension = self.format_codec["format"]
        self.job_path = Path(self.settings["TargetDir"]) / f'{self.settings["CustomName"]}.{extension}'
        self.jobs[job_id] = self.job_path
        return job_id

    def StartRendering(self, jobs, interactive=False):
        self.starts.append((list(jobs), interactive))
        if self.rendering:
            return False
        for job in jobs:
            path = self.jobs.get(job)
            if path:
                path.write_bytes(b"wav")
        return True

    def GetRenderJobStatus(self, _job):
        return dict(self.status)

    def DeleteRenderJob(self, job_id):
        self.deleted.append(job_id)
        return True


def _compound_clip() -> ClipInfo:
    return ClipInfo(
        clip_id="video:2:120:10",
        name="Compound",
        track_type="video",
        track_index=2,
        timeline_start_frame=120,
        timeline_end_frame=220,
        source_start_frame=10,
        source_end_frame=110,
        file_path="",
        fps=25.0,
    )


def _handler_for(project, clip=None):
    handler = ResolveHandler()
    clip = clip or _compound_clip()
    handler._clips[clip.clip_id] = clip
    handler._project = lambda: project
    return handler, clip


def test_render_clip_audio_renders_timeline_range_and_restores_render_setup(tmp_path):
    clip = _compound_clip()
    project = RenderProject()
    handler, clip = _handler_for(project, clip)

    output = handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert output == str(tmp_path / "captured.wav")
    assert Path(output).read_bytes() == b"wav"
    render_settings = project.settings_calls[0]
    assert render_settings["MarkIn"] == 120
    assert render_settings["MarkOut"] == 219
    assert render_settings["SelectAllFrames"] is False
    assert render_settings["ExportVideo"] is False
    assert render_settings["ExportAudio"] is True
    assert render_settings["AudioSampleRate"] == 48000
    assert project.deleted == ["job-1"]
    assert project.starts == [(["job-1"], False)]
    assert project.render_settings == {"SelectAllFrames": True}
    assert project.selected_formats[0] == ("wav", "LinearPCM")
    assert project.format_codec == {"format": "mov", "codec": "H264"}


def test_render_clip_audio_reports_failure_and_removes_queued_job(tmp_path):
    clip = ClipInfo(
        clip_id="video:1:0:0", name="Fusion", track_type="video", track_index=1,
        timeline_start_frame=0, timeline_end_frame=50, source_start_frame=0,
        source_end_frame=50, file_path="", fps=25.0,
    )
    project = RenderProject()
    project.StartRendering = lambda *_args: False
    handler, clip = _handler_for(project, clip)

    with pytest.raises(ResolveError, match="could not start audio rendering") as exc_info:
        handler.render_clip_audio(clip, str(tmp_path / "failed.wav"))

    message = str(exc_info.value)
    assert "Wave (wav)/LinearPCM" in message
    assert "QuickTime (mov)/H264" in message
    assert "Refresh and Transcribe Timeline" in message
    assert sorted(project.deleted) == ["job-1", "job-2", "job-3"]
    assert len(project.deleted) == len(set(project.deleted))
    assert not (tmp_path / "failed.wav").exists()
    assert not list(tmp_path.iterdir())


def test_render_clip_audio_uses_audio_only_mov_when_wave_is_not_supported(tmp_path):
    class MovFallbackProject(RenderProject):
        def GetRenderFormats(self):
            # Reproduce Resolve builds that omit QuickTime despite accepting
            # the documented "mov" format ID.
            return {"Wave": "wav"}

        def GetRenderCodecs(self, render_format):
            return {}

        def SetCurrentRenderFormatAndCodec(self, fmt, codec):
            self.selected_formats.append((fmt, codec))
            if fmt == "wav":
                return False
            self.format_codec = {"format": fmt, "codec": codec}
            return True

    project = MovFallbackProject()
    handler, clip = _handler_for(project)

    output = handler.render_clip_audio(clip, str(tmp_path / "timeline-audio.wav"))

    assert output == str(tmp_path / "timeline-audio.mov")
    assert Path(output).read_bytes() == b"wav"
    assert project.selected_formats[:2] == [("wav", "LinearPCM"), ("mov", "H264")]
    assert project.settings_calls[0]["ExportVideo"] is False
    assert project.settings_calls[0]["ExportAudio"] is True
    assert "AudioCodec" not in project.settings_calls[0]


def test_render_clip_audio_falls_back_to_mov_when_wav_start_is_rejected(tmp_path):
    class RejectWavStartProject(RenderProject):
        def StartRendering(self, jobs, interactive=False):
            self.starts.append((list(jobs), interactive))
            if self.format_codec["format"] == "wav":
                return False
            return super().StartRendering(jobs, interactive)

    project = RejectWavStartProject()
    handler, clip = _handler_for(project)

    output = handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert output == str(tmp_path / "captured.mov")
    assert Path(output).read_bytes() == b"wav"
    assert project.selected_formats[:2] == [("wav", "LinearPCM"), ("mov", "H264")]
    assert project.selected_formats[-1] == ("mov", "H264")
    assert project.deleted == ["job-1", "job-2"]
    assert project.settings_calls[0]["AudioSampleRate"] == 48000
    assert project.settings_calls[1]["MarkIn"] == 120
    assert project.settings_calls[1]["MarkOut"] == 219
    assert "AudioCodec" not in project.settings_calls[1]
    assert "AudioSampleRate" not in project.settings_calls[1]
    assert project.format_codec == {"format": "mov", "codec": "H264"}


def test_render_clip_audio_falls_back_when_settings_are_rejected(tmp_path):
    class RejectWavSettingsProject(RenderProject):
        def SetRenderSettings(self, settings):
            self.settings_calls.append(dict(settings))
            if settings.get("AudioCodec") == "LinearPCM":
                return False
            self.settings = dict(settings)
            self.render_settings = dict(settings)
            return True

    project = RejectWavSettingsProject()
    handler, clip = _handler_for(project)

    output = handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert output == str(tmp_path / "captured.mov")
    assert project.selected_formats[:2] == [("wav", "LinearPCM"), ("mov", "H264")]
    assert list(project.jobs) == ["job-1"]
    assert project.deleted == ["job-1"]


def test_render_clip_audio_skips_when_another_render_is_active(tmp_path):
    project = RenderProject()
    project.IsRenderingInProgress = lambda: True
    handler, clip = _handler_for(project)

    with pytest.raises(ResolveError, match="already rendering"):
        handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert project.selected_formats == []
    assert project.jobs == {}
    assert project.deleted == []
    assert project.starts == []


@pytest.mark.parametrize("job_state", ["Cancelled", "Failed"])
def test_render_clip_audio_does_not_retry_after_start_failure(tmp_path, job_state):
    project = RenderProject()
    project.status = {"JobStatus": job_state}
    handler, clip = _handler_for(project)

    with pytest.raises(ResolveError, match="Resolve could not render clip audio"):
        handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert project.selected_formats[:-1] == [("wav", "LinearPCM")]
    assert project.selected_formats[-1] == ("mov", "H264")
    assert project.starts == [(["job-1"], False)]
    assert project.deleted == ["job-1"]


def test_render_clip_audio_times_out_without_retry(tmp_path, monkeypatch):
    class FakeTime:
        def __init__(self):
            self.now = 0.0
            self.sleeps = 0

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.sleeps += 1
            self.now += seconds

    fake_time = FakeTime()
    monkeypatch.setattr(api.time, "monotonic", fake_time.monotonic)
    monkeypatch.setattr(api.time, "sleep", fake_time.sleep)
    project = RenderProject()
    project.status = {"JobStatus": "Rendering", "CompletionPercentage": 10}
    handler, clip = _handler_for(project)

    with pytest.raises(ResolveError, match="timed out"):
        handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert fake_time.sleeps > 0
    assert project.selected_formats[:-1] == [("wav", "LinearPCM")]
    assert project.selected_formats[-1] == ("mov", "H264")
    assert project.starts == [(["job-1"], False)]
    assert project.deleted == ["job-1"]


def test_render_clip_audio_reports_missing_output_without_retry(tmp_path):
    class NoOutputProject(RenderProject):
        def StartRendering(self, jobs, interactive=False):
            self.starts.append((list(jobs), interactive))
            return True

    project = NoOutputProject()
    handler, clip = _handler_for(project)

    with pytest.raises(ResolveError, match="did not create the WAV file"):
        handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert project.selected_formats[:-1] == [("wav", "LinearPCM")]
    assert project.selected_formats[-1] == ("mov", "H264")
    assert project.deleted == ["job-1"]


def test_render_clip_audio_does_not_retry_after_ambiguous_start_exception(tmp_path):
    class ExplodingStartProject(RenderProject):
        def StartRendering(self, jobs, interactive=False):
            self.starts.append((list(jobs), interactive))
            raise RuntimeError("start exploded")

    project = ExplodingStartProject()
    handler, clip = _handler_for(project)

    with pytest.raises(ResolveError, match="start exploded"):
        handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert project.selected_formats[:-1] == [("wav", "LinearPCM")]
    assert project.selected_formats[-1] == ("mov", "H264")
    assert project.starts == [(["job-1"], False)]
    assert project.deleted == ["job-1"]


def test_render_clip_audio_preserves_user_jobs_and_limits_codec_attempts(tmp_path):
    class BusyQueueProject(RenderProject):
        def AddRenderJob(self):
            job_id = super().AddRenderJob()
            return f"captain-{job_id}"

        def DeleteRenderJob(self, job_id):
            self.deleted.append(job_id)
            return True

    class ManyCodecsProject(BusyQueueProject):
        def GetRenderFormats(self):
            return {}

        def GetRenderCodecs(self, render_format):
            if render_format == "wav":
                return {"a": "LinearPCM", "b": "linearpcm"}
            if render_format == "mov":
                return {"a": "H264", "b": "ProRes422", "c": "DNxHR", "d": "H265"}
            return {"a": "H264", "b": "h264"}

        def StartRendering(self, *_args):
            return False

    project = ManyCodecsProject()
    project.user_jobs = ["user-job-1", "user-job-2"]
    handler, clip = _handler_for(project)

    with pytest.raises(ResolveError, match="could not start audio rendering"):
        handler.render_clip_audio(clip, str(tmp_path / "captured.wav"))

    assert project.selected_formats[-1] == ("mov", "H264")
    assert project.selected_formats[:-1] == [
        ("wav", "LinearPCM"),
        ("mov", "H264"),
        ("mov", "ProRes422"),
        ("mp4", "H264"),
    ]
    assert project.deleted == [
        "captain-job-1",
        "captain-job-2",
        "captain-job-3",
        "captain-job-4",
    ]
    assert project.render_settings == {"SelectAllFrames": True}
    assert project.format_codec == {"format": "mov", "codec": "H264"}


def test_lua_render_audio_integration():
    luajit = shutil.which("luajit")
    if luajit is None:
        pytest.skip("luajit not installed")
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [luajit, "tests/lua/render_audio.lua"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
