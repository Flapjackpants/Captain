import types

from captain.engine import Transcriber, _repo_for_model, _verbatim_suppress_tokens

TURBO_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"


def test_repo_for_turbo_models():
    assert _repo_for_model("large-v3-turbo") == TURBO_REPO
    assert _repo_for_model("turbo") == TURBO_REPO


def test_repo_for_crisperwhisper():
    assert _repo_for_model("crisperwhisper") == "nyralabs/faster_CrisperWhisper"


def test_repo_for_systran_and_custom():
    assert _repo_for_model("small") == "Systran/faster-whisper-small"
    assert _repo_for_model("org/custom") == "org/custom"


def test_transcriber_default_model():
    assert Transcriber().model_name == "large-v3-turbo"


def test_verbatim_suppress_tokens_drops_space_token():
    tokenizer = types.SimpleNamespace(
        non_speech_tokens=(1, 220, 300), encode=lambda _s: [220]
    )
    assert _verbatim_suppress_tokens(tokenizer) == [1, 300]


def test_crisperwhisper_transcription_kwargs(monkeypatch):
    calls = []
    pipelines = []

    class Model:
        hf_tokenizer = None
        model = types.SimpleNamespace(is_multilingual=True)

    class FakePipeline:
        def __init__(self, model):
            self.model = model
            pipelines.append(self)

        def transcribe(self, _path, **kwargs):
            calls.append(kwargs)
            return [], None

    class FakeTokenizer:
        non_speech_tokens = (1, 220, 300)

        def __init__(self, *args, **kwargs):
            pass

        def encode(self, _text):
            return [220]

    monkeypatch.setattr("captain.engine.probe_duration", lambda _p: 1.0)
    monkeypatch.setattr("faster_whisper.tokenizer.Tokenizer", FakeTokenizer)
    monkeypatch.setattr("faster_whisper.BatchedInferencePipeline", FakePipeline)

    model = Model()
    transcriber = Transcriber(model_name="crisperwhisper")
    transcriber._model = model
    transcriber.transcribe("/tmp/a.wav")
    assert pipelines[-1].model is model
    assert calls[-1]["suppress_tokens"] == [1, 300]
    assert "without_timestamps" not in calls[-1]
    assert calls[-1]["word_timestamps"] is True
    assert calls[-1]["vad_filter"] is True

    model = Model()
    transcriber = Transcriber(model_name="large-v3-turbo")
    transcriber._model = model
    transcriber.transcribe("/tmp/a.wav")
    assert pipelines[-1].model is model
    assert "suppress_tokens" not in calls[-1]
    assert "without_timestamps" not in calls[-1]


def test_transcribe_returns_words_from_batched_segments(monkeypatch):
    class Model:
        hf_tokenizer = None
        model = types.SimpleNamespace(is_multilingual=True)

    class FakePipeline:
        def __init__(self, _model):
            pass

        def transcribe(self, _path, **_kwargs):
            words = [
                types.SimpleNamespace(word=" hi", start=0.0, end=0.5),
                types.SimpleNamespace(word=" there", start=0.5, end=1.0),
            ]
            return [types.SimpleNamespace(end=1.0, words=words)], None

    monkeypatch.setattr("captain.engine.probe_duration", lambda _p: 1.0)
    monkeypatch.setattr("faster_whisper.BatchedInferencePipeline", FakePipeline)

    transcriber = Transcriber(model_name="large-v3-turbo")
    transcriber._model = Model()
    transcript = transcriber.transcribe("/tmp/a.wav")

    assert [w.text for w in transcript.words] == ["hi", "there"]
    assert [w.segment_id for w in transcript.words] == [0, 0]


def test_transcriber_speech_detection_modes(monkeypatch):
    pipeline_calls = []
    model_calls = []

    class FakeModel:
        hf_tokenizer = None
        model = types.SimpleNamespace(is_multilingual=True)

        def transcribe(self, path, **kwargs):
            model_calls.append((path, kwargs))
            words = [
                types.SimpleNamespace(word=" raw", start=0.1, end=0.5),
                types.SimpleNamespace(word=" audio", start=0.6, end=1.0),
            ]
            return [types.SimpleNamespace(end=35.0, words=words)], None

    class FakePipeline:
        def __init__(self, model):
            self.model = model

        def transcribe(self, path, **kwargs):
            pipeline_calls.append((path, kwargs))
            words = [types.SimpleNamespace(word=" ok", start=0.0, end=0.4)]
            return [types.SimpleNamespace(end=1.0, words=words)], None

    class FakeTokenizer:
        non_speech_tokens = (1, 220, 300)

        def __init__(self, *args, **kwargs):
            pass

        def encode(self, _text):
            return [220]

    monkeypatch.setattr("captain.engine.probe_duration", lambda _p: 40.0)
    monkeypatch.setattr("faster_whisper.BatchedInferencePipeline", FakePipeline)
    monkeypatch.setattr("faster_whisper.tokenizer.Tokenizer", FakeTokenizer)

    # Default / standard: batched, vad_filter=True, no explicit vad_parameters.
    t_std = Transcriber(model_name="large-v3-turbo")
    assert t_std.speech_detection == "standard"
    t_std._model = FakeModel()
    t_std.transcribe("/tmp/a.wav", language="en", initial_prompt="hello")
    assert len(pipeline_calls) == 1
    assert len(model_calls) == 0
    _, std_kwargs = pipeline_calls[-1]
    assert std_kwargs["vad_filter"] is True
    assert "vad_parameters" not in std_kwargs
    assert std_kwargs["language"] == "en"
    assert std_kwargs["initial_prompt"] == "hello"
    assert std_kwargs["word_timestamps"] is True

    # Sensitive: batched, vad_filter=True, explicit vad_parameters per call.
    t_sens = Transcriber(model_name="large-v3-turbo", speech_detection="sensitive")
    assert t_sens.speech_detection == "sensitive"
    t_sens._model = FakeModel()
    t_sens.transcribe("/tmp/b.wav")
    assert len(pipeline_calls) == 2
    assert len(model_calls) == 0
    _, sens_kwargs = pipeline_calls[-1]
    assert sens_kwargs["vad_filter"] is True
    assert sens_kwargs["vad_parameters"] == {
        "threshold": 0.25,
        "min_silence_duration_ms": 160,
    }
    sens_kwargs["vad_parameters"]["threshold"] = 0.99
    t_sens.transcribe("/tmp/b2.wav")
    assert pipeline_calls[-1][1]["vad_parameters"] == {
        "threshold": 0.25,
        "min_silence_duration_ms": 160,
    }

    # Off (>30s): direct WhisperModel.transcribe, vad_filter=False, no vad_parameters,
    # preserves language/initial_prompt, CrisperWhisper suppress_tokens, progress, output.
    progress_updates = []
    t_off = Transcriber(model_name="crisperwhisper", speech_detection="off")
    assert t_off.speech_detection == "off"
    t_off._model = FakeModel()
    transcript = t_off.transcribe(
        "/tmp/long.wav",
        language="en",
        initial_prompt="verbatim",
        progress=lambda f, m: progress_updates.append((f, m)),
    )
    assert len(pipeline_calls) == 3  # unchanged from earlier calls
    assert len(model_calls) == 1
    off_path, off_kwargs = model_calls[0]
    assert off_path == "/tmp/long.wav"
    assert off_kwargs["vad_filter"] is False
    assert "vad_parameters" not in off_kwargs
    assert off_kwargs["language"] == "en"
    assert off_kwargs["initial_prompt"] == "verbatim"
    assert off_kwargs["word_timestamps"] is True
    assert off_kwargs["suppress_tokens"] == [1, 300]
    assert [w.text for w in transcript.words] == ["raw", "audio"]
    assert transcript.duration == 40.0
    assert transcript.source_path == "/tmp/long.wav"
    assert progress_updates[0][0] == 0.05
    assert progress_updates[-1] == (1.0, "Done: 2 words")

    # Invalid speech_detection falls back to standard.
    t_bad = Transcriber(speech_detection="invalid")
    assert t_bad.speech_detection == "standard"
