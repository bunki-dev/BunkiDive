"""Optional push-to-talk voice input via local faster-whisper.

Off by default (config: voice_enabled). Everything runs on-device:
microphone -> faster-whisper -> task text. No cloud speech API, ever.
Install with: pip install 'bunkidive[voice]'
"""
from __future__ import annotations


class VoiceInput:
    def __init__(self, model: str = "small.en"):
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "faster-whisper is not installed — run: "
                "pip install 'bunkidive[voice]'"
            ) from exc
        # int8 on CPU is plenty for short commands; GPU if CUDA present.
        self._model = WhisperModel(model, device="auto",
                                   compute_type="int8")

    def transcribe_file(self, wav_path: str) -> str:
        segments, _info = self._model.transcribe(wav_path, beam_size=1)
        return " ".join(seg.text.strip() for seg in segments).strip()

    def record_and_transcribe(self, seconds: float = 6.0) -> str:
        """Record from the default mic for `seconds`, then transcribe."""
        try:
            import sounddevice as sd
            import soundfile as sf
        except ImportError as exc:
            raise RuntimeError(
                "sounddevice/soundfile not installed — run: "
                "pip install 'bunkidive[voice]'"
            ) from exc
        import tempfile
        sample_rate = 16000
        audio = sd.rec(int(seconds * sample_rate), samplerate=sample_rate,
                       channels=1, dtype="float32")
        sd.wait()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            sf.write(fh.name, audio, sample_rate)
            return self.transcribe_file(fh.name)
