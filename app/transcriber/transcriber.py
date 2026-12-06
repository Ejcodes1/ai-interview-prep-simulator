"""Speech-to-Text Transcriber component (WP-06).

Per the Component Diagram (Figure 5), the Web UI routes a recorded voice
answer (captured client-side via the MediaRecorder API, per Section 8) to
this component, which calls the Whisper API. The transcript is shown to
the candidate to confirm or edit before it is submitted as an Answer,
rather than being submitted automatically — that's the TR-02 mitigation
for inaccurate transcription of accented or low-quality audio.

Covers: FR-10 (transcribe a recorded voice answer to text and show it to
the user before submission).
"""
from __future__ import annotations

import logging

from openai import OpenAI

from app.env_utils import clean_env

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "whisper-1"
DEFAULT_TIMEOUT_SECONDS = 15


class TranscriptionError(Exception):
    """Raised when the speech-to-text API call fails or audio is unusable."""


def _detect_audio_extension(data: bytes) -> str | None:
    """Identify the audio container from its leading bytes.

    Browsers record in different formats (Chrome/Firefox: WebM, Safari:
    MP4), and Whisper rejects a file whose extension doesn't match its
    contents — so the name sent upstream is derived from the bytes, not
    trusted from the client.
    """
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if data[4:8] == b"ftyp":
        return "m4a"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    if data[:4] == b"fLaC":
        return "flac"
    return None


def _normalise_filename(filename: str, data: bytes) -> str:
    detected = _detect_audio_extension(data)
    if detected is None:
        return filename
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    return f"{stem or 'answer'}.{detected}"


def _build_client(client: OpenAI | None, timeout: float) -> OpenAI:
    if client is not None:
        return client
    api_key = clean_env("OPENAI_API_KEY")
    if not api_key:
        raise TranscriptionError(
            "Voice transcription is not configured (missing OPENAI_API_KEY). "
            "Use the typed answer input instead."
        )
    return OpenAI(api_key=api_key, timeout=timeout)


def transcribe_audio(
    audio_file,
    *,
    client: OpenAI | None = None,
    model: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    """Transcribe a recorded voice answer to text (FR-10)."""
    filename = getattr(audio_file, "filename", None)
    if audio_file is None or not filename:
        raise TranscriptionError("No audio was provided.")

    data = audio_file.read()
    if not data:
        raise TranscriptionError("The recorded audio is empty.")

    filename = _normalise_filename(filename, data)

    resolved_model = model or clean_env("WHISPER_MODEL", DEFAULT_MODEL)

    try:
        # Client construction is inside this block too: an incompatible
        # openai/httpx dependency pair, or any other environment issue,
        # must degrade to a clear message here rather than a raw 500.
        resolved_client = _build_client(client, timeout)
        response = resolved_client.audio.transcriptions.create(
            model=resolved_model,
            file=(filename, data),
            timeout=timeout,
        )
    except TranscriptionError:
        raise
    except Exception as exc:
        logger.error("Transcription failed: %s: %s", type(exc).__name__, exc)
        raise TranscriptionError(
            "The transcription service is temporarily unavailable. "
            "Please try again, or type your answer instead."
        ) from exc

    text = (getattr(response, "text", "") or "").strip()
    if not text:
        raise TranscriptionError("No speech could be transcribed from the recording.")

    return text
