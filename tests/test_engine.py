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
