"""M4A extraction and audio transcription coverage."""

from __future__ import annotations

import array
import math
import os
import subprocess
import wave
from pathlib import Path

import pytest

from captain import config
from captain.api import ClipInfo
from captain.engine import (
    Transcriber,
    _find_tool,
    extract_audio,
    find_local_model,
    probe_duration,
)
from captain.transcript import Transcript, Word

PRIVATE_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "private"
REAL_RECORDINGS = [
    ("will1.m4a", 740.113),
    ("will2.m4a", 576.491),
]


def _require_ffmpeg() -> str:
    ffmpeg = _find_tool("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    return ffmpeg


def _require_ffprobe() -> str:
    ffprobe = _find_tool("ffprobe")
    if not ffprobe:
        pytest.skip("ffprobe not available")
    return ffprobe


def _require_private_file(filename: str) -> Path:
    path = PRIVATE_FIXTURES / filename
    if not path.is_file():
        pytest.skip(f"private fixture {filename} not present")
    return path


def _make_synthetic_m4a(
    ffmpeg: str, out_path: Path, sample_rate: int, duration: float = 4.0
) -> Path:
    """Create a stereo AAC .m4a with 440 Hz in the first half and 1200 Hz in the second."""
    half = duration / 2.0
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate={sample_rate}:duration={half}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=1200:sample_rate={sample_rate}:duration={half}",
        "-filter_complex",
        "[0:a][1:a]concat=n=2:v=0:a=1[a];[a]aformat=channel_layouts=stereo[out]",
        "-map",
        "[out]",
        "-c:a",
        "aac",
        "-ar",
        str(sample_rate),
        "-ac",
        "2",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out_path


def _read_wav_stats(wav_path: str | Path) -> tuple[int, int, int, float, int, float, int]:
    """Return (channels, sampwidth, framerate, duration, peak, rms, zero_crossings)."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    samples = array.array("h")
    samples.frombytes(raw)
    if not samples:
        return channels, sampwidth, framerate, 0.0, 0, 0.0, 0
    peak = max(abs(s) for s in samples)
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    zero_crossings = sum(
        1
        for i in range(1, len(samples))
        if (samples[i - 1] < 0 <= samples[i]) or (samples[i - 1] >= 0 > samples[i])
    )
    duration = nframes / framerate
    return channels, sampwidth, framerate, duration, peak, rms, zero_crossings


@pytest.mark.parametrize("sample_rate", [44100, 48000])
def test_extract_and_probe_synthetic_m4a(tmp_path: Path, sample_rate: int):
    ffmpeg = _require_ffmpeg()
    _require_ffprobe()

    media_dir = tmp_path / "m4a fixtures"
    out_dir = tmp_path / "extracted wavs"
    media_dir.mkdir()
    out_dir.mkdir()

    m4a_path = _make_synthetic_m4a(
        ffmpeg, media_dir / f"tone {sample_rate}.m4a", sample_rate=sample_rate, duration=4.0
    )

    probed = probe_duration(str(m4a_path))
    assert probed == pytest.approx(4.0, abs=0.2)

    default_wav = extract_audio(str(m4a_path))
    try:
        assert Path(default_wav).is_file()
        ch, sw, sr, dur, peak, rms, _ = _read_wav_stats(default_wav)
        assert (ch, sw, sr) == (1, 2, 16000)
        assert dur == pytest.approx(probed, abs=0.15)
        assert peak > 1000
        assert rms > 500.0
    finally:
        Path(default_wav).unlink(missing_ok=True)

    early_wav = extract_audio(
        str(m4a_path),
        start_sec=0.25,
        duration_sec=1.0,
        out_path=str(out_dir / "early slice.wav"),
    )
    late_wav = extract_audio(
        str(m4a_path),
        start_sec=2.25,
        duration_sec=1.0,
        out_path=str(out_dir / "late slice.wav"),
    )

    e_ch, e_sw, e_sr, e_dur, e_peak, e_rms, e_zc = _read_wav_stats(early_wav)
    l_ch, l_sw, l_sr, l_dur, l_peak, l_rms, l_zc = _read_wav_stats(late_wav)

    assert (e_ch, e_sw, e_sr) == (1, 2, 16000)
    assert (l_ch, l_sw, l_sr) == (1, 2, 16000)
    assert e_dur == pytest.approx(1.0, abs=0.1)
    assert l_dur == pytest.approx(1.0, abs=0.1)
    assert e_peak > 1000 and e_rms > 500.0
    assert l_peak > 1000 and l_rms > 500.0
    # 1200 Hz second half has ~2.7x more zero crossings than 440 Hz first half.
    assert l_zc > e_zc * 1.8


@pytest.mark.parametrize(("filename", "expected_sec"), REAL_RECORDINGS)
def test_extract_and_probe_private_m4a(
    tmp_path: Path, filename: str, expected_sec: float
):
    _require_ffmpeg()
    _require_ffprobe()
    m4a_path = _require_private_file(filename)

    probed = probe_duration(str(m4a_path))
    assert probed == pytest.approx(expected_sec, abs=1.0)

    full_wav = extract_audio(str(m4a_path), out_path=str(tmp_path / "full.wav"))
    ch, sw, sr, dur, peak, rms, _ = _read_wav_stats(full_wav)
    assert (ch, sw, sr) == (1, 2, 16000)
    assert dur == pytest.approx(probed, abs=0.5)
    assert peak > 0 and rms > 0.0

    early_wav = extract_audio(
        str(m4a_path),
        start_sec=5.0,
        duration_sec=3.0,
        out_path=str(tmp_path / "early.wav"),
    )
    late_wav = extract_audio(
        str(m4a_path),
        start_sec=60.0,
        duration_sec=3.0,
        out_path=str(tmp_path / "late.wav"),
    )
    e_stats = _read_wav_stats(early_wav)
    l_stats = _read_wav_stats(late_wav)
    assert e_stats[:3] == (1, 2, 16000)
    assert l_stats[:3] == (1, 2, 16000)
    assert e_stats[3] == pytest.approx(3.0, abs=0.15)
    assert l_stats[3] == pytest.approx(3.0, abs=0.15)
    assert e_stats[4] > 0 and e_stats[5] > 0.0
    assert l_stats[4] > 0 and l_stats[5] > 0.0
    assert Path(early_wav).read_bytes() != Path(late_wav).read_bytes()


def test_workers_extract_and_merge_m4a_audio_clips(tmp_path: Path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from captain.gui.main_window import TimelineTranscribeWorker, TranscribeWorker

    ffmpeg = _require_ffmpeg()
    _require_ffprobe()
    if QApplication.instance() is None:
        QApplication([])

    m4a_44k = _make_synthetic_m4a(
        ffmpeg, tmp_path / "clip 44k.m4a", sample_rate=44100, duration=4.0
    )
    m4a_48k = _make_synthetic_m4a(
        ffmpeg, tmp_path / "clip 48k.m4a", sample_rate=48000, duration=4.0
    )

    class ControlledTranscriber:
        def __init__(self, *, fail_on: str | None = None):
            self.calls: list[tuple[str, float]] = []
            self.fail_on = fail_on

        def transcribe(
            self,
            audio_path: str,
            language: str | None = None,
            progress=None,
            initial_prompt: str | None = None,
        ) -> Transcript:
            if self.fail_on and self.fail_on in audio_path:
                raise RuntimeError("controlled transcriber failure")
            ch, sw, sr, dur, peak, _rms, _zc = _read_wav_stats(audio_path)
            assert (ch, sw, sr) == (1, 2, 16000)
            assert peak > 1000
            self.calls.append((audio_path, dur))
            if progress:
                progress(0.5, "Halfway")
            words = [
                Word(index=0, text="one", start=0.1, end=0.4, segment_id=0),
                Word(index=1, text="two", start=0.5, end=0.9, segment_id=0),
            ]
            return Transcript(words=words, duration=dur, source_path=audio_path)

    clip_a = ClipInfo(
        clip_id="a:1:30:15",
        name="Clip 44k",
        track_type="audio",
        track_index=1,
        timeline_start_frame=30,
        timeline_end_frame=75,
        source_start_frame=15,
        source_end_frame=60,
        file_path=str(m4a_44k),
        fps=30.0,
    )
    clip_b = ClipInfo(
        clip_id="a:2:180:60",
        name="Clip 48k",
        track_type="audio",
        track_index=2,
        timeline_start_frame=180,
        timeline_end_frame=225,
        source_start_frame=60,
        source_end_frame=105,
        file_path=str(m4a_48k),
        fps=30.0,
    )

    single_results: list[Transcript] = []
    single_errors: list[str] = []
    transcriber = ControlledTranscriber()
    worker = TranscribeWorker(clip_a, transcriber, "en", resolve=None)
    worker.finished_ok.connect(single_results.append)
    worker.failed.connect(single_errors.append)
    worker.run()

    assert not single_errors
    assert len(single_results) == 1
    assert single_results[0].source_path == str(m4a_44k)
    assert len(single_results[0].words) == 2
    assert transcriber.calls[0][1] == pytest.approx(1.5, abs=0.1)

    # TimelineTranscribeWorker sorts out-of-order clips and preserves timeline offsets/gaps.
    tl_results: list[Transcript] = []
    tl_errors: list[str] = []
    tl_transcriber = ControlledTranscriber()
    tl_worker = TimelineTranscribeWorker(
        [clip_b, clip_a],
        tl_transcriber,
        "en",
        resolve=None,
        timeline_start_frame=0,
        fps=30.0,
        timeline_name="M4A Timeline",
    )
    tl_worker.finished_ok.connect(tl_results.append)
    tl_worker.failed.connect(tl_errors.append)
    tl_worker.run()

    assert not tl_errors
    assert len(tl_results) == 1
    merged = tl_results[0]
    assert merged.source_path == "timeline:M4A Timeline"
    assert merged.duration == pytest.approx(225 / 30.0)
    assert len(merged.words) == 4
    # Clip A starts at 1.0s; Clip B starts at 6.0s -> gap between word[1] and word[2].
    assert merged.words[0].start == pytest.approx(1.1)
    assert merged.words[1].end == pytest.approx(1.9)
    assert merged.words[2].start == pytest.approx(6.1)
    assert merged.words[3].end == pytest.approx(6.9)
    assert merged.words[2].start - merged.words[1].end > 4.0

    # Missing file triggers worker.failed for both workers.
    missing_clip = ClipInfo(
        clip_id="a:1:0:0",
        name="Missing",
        track_type="audio",
        track_index=1,
        timeline_start_frame=0,
        timeline_end_frame=30,
        source_start_frame=0,
        source_end_frame=30,
        file_path=str(tmp_path / "missing.m4a"),
        fps=30.0,
    )
    fail_single: list[str] = []
    w_fail = TranscribeWorker(missing_clip, transcriber, "en", resolve=None)
    w_fail.failed.connect(fail_single.append)
    w_fail.run()
    assert len(fail_single) == 1

    fail_tl: list[str] = []
    tl_fail = TimelineTranscribeWorker(
        [clip_a],
        ControlledTranscriber(fail_on="clip.wav"),
        "en",
        resolve=None,
        timeline_start_frame=0,
        fps=30.0,
        timeline_name="Fail Timeline",
    )
    tl_fail.failed.connect(fail_tl.append)
    tl_fail.run()
    assert len(fail_tl) == 1


@pytest.mark.parametrize(("filename", "expected_sec"), REAL_RECORDINGS)
def test_private_m4a_whisper_smoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str, expected_sec: float
):
    if os.environ.get("CAPTAIN_M4A_WHISPER") != "1":
        pytest.skip("set CAPTAIN_M4A_WHISPER=1 to run local Whisper smoke")

    _require_ffmpeg()
    _require_ffprobe()
    m4a_path = _require_private_file(filename)

    models_dir = str(config.models_dir())
    local_model = find_local_model("large-v3", models_dir)
    assert local_model is not None, "local cached large-v3 model not found"

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    wav_path = extract_audio(str(m4a_path), out_path=str(tmp_path / "smoke.wav"))
    transcriber = Transcriber(model_name="large-v3", models_dir=models_dir)
    transcript = transcriber.transcribe(wav_path)

    word_count = len(transcript.words)
    all_nonempty = all(bool(w.text.strip()) for w in transcript.words)
    all_finite = all(
        math.isfinite(w.start) and math.isfinite(w.end) for w in transcript.words
    )
    all_in_range = all(
        0.0 <= w.start <= w.end <= expected_sec + 1.0 for w in transcript.words
    )
    all_ordered = all(
        transcript.words[i].start <= transcript.words[i + 1].start
        for i in range(max(0, word_count - 1))
    )

    # Boolean/stat-only assertions so pytest never prints private transcript text.
    assert word_count > 0, f"expected nonempty words, got {word_count}"
    assert all_nonempty, "found empty word token"
    assert all_finite, "found non-finite word timestamp"
    assert all_in_range, "found out-of-range word timestamp"
    assert all_ordered, "found out-of-order word timestamps"
