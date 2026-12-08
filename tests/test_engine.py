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

    class Model:
        hf_tokenizer = None
        model = types.SimpleNamespace(is_multilingual=True)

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

    transcriber = Transcriber(model_name="crisperwhisper")
    transcriber._model = Model()
    transcriber.transcribe("/tmp/a.wav")
    assert calls[-1]["suppress_tokens"] == [1, 300]
    assert "without_timestamps" not in calls[-1]

    transcriber = Transcriber(model_name="large-v3-turbo")
    transcriber._model = Model()
    transcriber.transcribe("/tmp/a.wav")
    assert "suppress_tokens" not in calls[-1]
    assert "without_timestamps" not in calls[-1]
