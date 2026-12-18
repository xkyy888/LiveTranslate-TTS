"""TTS broadcast engine for LiveTranslate.

Adds: real-time voice broadcast of translated text via edge-tts, automatic
male/female voice detection from the source audio (pitch analysis) with
matching voice timbre, and a pygame in-memory MP3 player (no external player).

Designed to be dependency-light and thread-safe:
- speak(text, gender) is non-blocking; a single worker serializes playback.
- A new speak() call cancels the previous one (latest subtitle wins).
- pitch_gender(audio) does pure-numpy analysis, no extra models.
"""

import asyncio
import io
import logging
import threading

import numpy as np

log = logging.getLogger("tts_engine")

# ---------- Voice presets (edge-tts online voices) ----------
# key: target language code -> {"Female": voice, "Male": voice}
VOICE_MAP = {
    "zh": {"Female": "zh-CN-XiaoxiaoNeural", "Male": "zh-CN-YunxiNeural"},
    "en": {"Female": "en-US-JennyNeural", "Male": "en-US-GuyNeural"},
    "ja": {"Female": "ja-JP-NanamiNeural", "Male": "ja-JP-KeitaNeural"},
    "ko": {"Female": "ko-KR-SunHiNeural", "Male": "ko-KR-InJoonNeural"},
    "fr": {"Female": "fr-FR-DeniseNeural", "Male": "fr-FR-HenriNeural"},
    "de": {"Female": "de-DE-KatjaNeural", "Male": "de-DE-ConradNeural"},
    "es": {"Female": "es-ES-ElviraNeural", "Male": "es-ES-AlvaroNeural"},
    "ru": {"Female": "ru-RU-SvetlanaNeural", "Male": "ru-RU-DmitryNeural"},
}
DEFAULT_VOICES = VOICE_MAP["zh"]


def normalize_lang(code: str) -> str:
    """'zh-CN' -> 'zh', 'en-US' -> 'en' etc."""
    if not code:
        return "zh"
    return code.split("-")[0].lower()


def pitch_gender(audio: np.ndarray, sample_rate: int = 16000) -> str:
    """Heuristically classify speaker gender from the fundamental frequency.

    Adult male voices typically sit below ~165 Hz, female above ~180 Hz.
    Uses autocorrelation on a downsampled, band-limited signal. Returns
    'Male', 'Female', or 'Unknown' when there is not enough voiced content.
    """
    try:
        if audio is None or len(audio) < sample_rate * 0.2:
            return "Unknown"
        x = np.asarray(audio, dtype=np.float32).reshape(-1)
        # Remove DC and normalize
        x = x - np.mean(x)
        peak = np.max(np.abs(x))
        if peak < 1e-5:
            return "Unknown"
        x = x / peak

        # Downsample to 8k for speed (pitch < 400 Hz is preserved)
        factor = max(1, int(sample_rate // 8000))
        xs = x[::factor]
        fs = sample_rate / factor

        # Frame-wise autocorrelation pitch estimate
        frame_len = int(fs * 0.04)  # 40 ms
        hop = frame_len
        pitches = []
        for start in range(0, len(xs) - frame_len, hop):
            frame = xs[start:start + frame_len]
            energy = np.sqrt(np.mean(frame ** 2))
            if energy < 0.04:  # skip silence / unvoiced
                continue
            frame = frame - np.mean(frame)
            n = len(frame)
            # FFT-based autocorrelation
            fft = np.fft.rfft(frame, n=2 * n)
            ac = np.fft.irfft(fft * np.conj(fft))[:n]
            if ac[0] <= 0:
                continue
            ac = ac / ac[0]
            # Search lag range corresponding to 70-400 Hz
            min_lag = int(fs / 400)
            max_lag = int(fs / 70)
            max_lag = min(max_lag, n - 1)
            if max_lag <= min_lag:
                continue
            lag = int(np.argmax(ac[min_lag:max_lag + 1])) + min_lag
            if ac[lag] < 0.3:  # weak periodicity -> unvoiced
                continue
            pitches.append(fs / lag)

        if len(pitches) < 2:
            return "Unknown"
        pitches = np.array(pitches)
        # Robust median, trim outliers
        med = float(np.median(pitches))
        inliers = pitches[np.abs(pitches - med) < med * 0.4]
        f0 = float(np.median(inliers)) if len(inliers) else med
        if f0 < 165:
            return "Male"
        if f0 >= 180:
            return "Female"
        # 165-180 overlap: lean female at 172
        return "Female" if f0 >= 172 else "Male"
    except Exception as e:
        log.debug(f"pitch_gender failed: {e}")
        return "Unknown"


class TTSWorker(threading.Thread):
    """Serializes edge-tts generation + pygame playback on one worker thread."""

    def __init__(self, engine):
        super().__init__(daemon=True)
        self.engine = engine
        self._queue = asyncio.Queue()
        self._loop = None
        self._stop_flag = threading.Event()

    def run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._consume())
        except Exception as e:
            log.error(f"TTS worker crashed: {e}", exc_info=True)
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    def submit(self, text, voice):
        if self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._queue.put((text, voice)), self._loop)

    def stop(self):
        self._stop_flag.set()
        if self._loop is not None:
            try:
                asyncio.run_coroutine_threadsafe(self._queue.put((None, None)), self._loop)
            except Exception:
                pass

    async def _consume(self):
        import edge_tts
        import pygame
        pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
        while not self._stop_flag.is_set():
            text, voice = await self._queue.get()
            if text is None:
                break
            # Drain any queued-but-stale items: latest subtitle wins
            latest = (text, voice)
            while not self._queue.empty():
                try:
                    latest = self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if latest[0] is None:
                    self._stop_flag.set()
                    break
            text, voice = latest
            if text is None:
                break
            try:
                self.engine._notify_busy(True)
                communicate = edge_tts.Communicate(text, voice)
                mp3 = io.BytesIO()
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        mp3.write(chunk["data"])
                mp3.seek(0)
                if mp3.getbuffer().nbytes == 0:
                    raise RuntimeError("empty audio from edge-tts")
                # Play from memory; wait until finished so subtitles don't overlap
                pygame.mixer.music.load(mp3)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy() and not self._stop_flag.is_set():
                    await asyncio.sleep(0.05)
                pygame.mixer.music.stop()
            except Exception as e:
                log.warning(f"TTS speak failed: {e}")
            finally:
                try:
                    pygame.mixer.music.stop()
                except Exception:
                    pass
                self.engine._notify_busy(False)


class TTSEngine:
    """Public facade used by LiveTranslateApp."""

    def __init__(self, config: dict, on_busy_change=None):
        tts_cfg = config.get("tts", {}) if config else {}
        self.enabled = bool(tts_cfg.get("enabled", True))
        self.mode = tts_cfg.get("voice_mode", "auto")  # auto | male | female | off
        self.pause_capture = bool(tts_cfg.get("pause_capture", True))
        self.target_lang = normalize_lang(tts_cfg.get("language") or "zh")
        self._on_busy_change = on_busy_change
        self._busy = False
        self._worker = None
        if self.enabled:
            self._worker = TTSWorker(self)
            self._worker.start()
            log.info(f"TTS engine started (mode={self.mode}, lang={self.target_lang})")

    def _notify_busy(self, busy: bool):
        self._busy = busy
        if self._on_busy_change:
            try:
                self._on_busy_change(busy)
            except Exception:
                pass

    @property
    def is_busy(self):
        return self._busy

    def choose_voice(self, gender: str, lang: str = None) -> str:
        lang = normalize_lang(lang or self.target_lang)
        voices = VOICE_MAP.get(lang, DEFAULT_VOICES)
        if self.mode == "male":
            return voices["Male"]
        if self.mode == "female":
            return voices["Female"]
        if gender == "Male":
            return voices["Male"]
        if gender == "Female":
            return voices["Female"]
        return voices["Female"]  # neutral default

    def speak(self, text: str, gender: str = "Unknown", lang: str = None):
        if not self.enabled or not text or self.mode == "off":
            return
        if not self._worker:
            return
        voice = self.choose_voice(gender, lang)
        self._worker.submit(text, voice)

    def shutdown(self):
        if self._worker:
            try:
                self._worker.stop()
                self._worker.join(timeout=3)
            except Exception:
                pass
            self._worker = None
