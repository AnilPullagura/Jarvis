import os
import threading
import numpy as np

class WhisperSTT:
    """
    Real-time Whisper Speech-to-Text for Jarvis 2.0.
    Uses faster-whisper with deferred background loading.
    Falls back to speech_recognition if Whisper is unavailable.
    """
    def __init__(self, model_size="base"):
        self.model_size = model_size
        self.model = None
        self._ready = threading.Event()
        self._failed = False
        # Delay loading so PyQt6 can fully initialize its COM apartment first
        t = threading.Thread(target=self._load_model, daemon=True)
        t.start()

    def _load_model(self):
        """Load Whisper model with a boot delay to allow PyQt6 to stabilize."""
        import time
        time.sleep(3)  # Allow PyQt6 COM apartment to fully initialize before ctranslate2 loads
        try:
            import os
            # Set these inside the thread too — ctranslate2 checks them at load time
            os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
            os.environ["OMP_NUM_THREADS"] = "1"
            os.environ["MKL_NUM_THREADS"] = "1"
            
            from faster_whisper import WhisperModel
            print(f"DEBUG [WhisperSTT]: Loading Whisper ({self.model_size}, int8, cpu_threads=1)...")
            self.model = WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
                cpu_threads=1,
                num_workers=1
            )
            print("DEBUG [WhisperSTT]: Whisper loaded successfully.")
            self._failed = False
        except Exception as e:
            print(f"WARNING [WhisperSTT]: Whisper failed to load ({e}). Will use speech_recognition fallback.")
            self.model = None
            self._failed = True
        finally:
            self._ready.set()

    def wait_until_ready(self, timeout=90):
        return self._ready.wait(timeout=timeout)

    @property
    def is_ready(self):
        return self._ready.is_set()

    def transcribe(self, audio_data: np.ndarray) -> str:
        """Transcribe float32 audio data at 16kHz sample rate."""
        if not self._ready.is_set():
            print("DEBUG [WhisperSTT]: Waiting for model to load...")
            self._ready.wait(timeout=90)

        if self.model and not self._failed:
            return self._whisper_transcribe(audio_data)
        else:
            return self._sr_fallback_transcribe(audio_data)

    def _whisper_transcribe(self, audio_data: np.ndarray) -> str:
        try:
            # Tune Whisper for better accent handling (Section 13)
            prompt = "I am JARVIS, a sophisticated AI. I understand South Indian English and Telugu accents. I am ready to serve the Captain. Commands: open, search, analyze, time."
            segments, _ = self.model.transcribe(
                audio_data,
                beam_size=5,
                language="en",
                initial_prompt=prompt,
                vad_filter=False  # Disabled for better accent sensitivity as per archive
            )
            text = "".join([s.text for s in segments]).strip()
            if text:
                print(f"DEBUG [WhisperSTT]: '{text}'")
            return text
        except Exception as e:
            print(f"ERROR [WhisperSTT]: Transcription error: {e}")
            return ""

    def _sr_fallback_transcribe(self, audio_data: np.ndarray) -> str:
        """Fallback using Google Web Speech via speech_recognition."""
        try:
            import speech_recognition as sr
            import io, wave

            recognizer = sr.Recognizer()
            pcm_16 = (audio_data * 32767).astype(np.int16)
            buf = io.BytesIO()
            with wave.open(buf, 'wb') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm_16.tobytes())
            buf.seek(0)
            with sr.AudioFile(buf) as source:
                audio = recognizer.record(source)
            text = recognizer.recognize_google(audio)
            print(f"DEBUG [WhisperSTT] (SR fallback): '{text}'")
            return text
        except Exception as e:
            print(f"DEBUG [WhisperSTT]: SR fallback failed: {e}")
            return ""
