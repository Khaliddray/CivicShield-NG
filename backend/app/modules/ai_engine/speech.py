"""Speech audio validation and honestly-labelled transcription adapters.

IMPORTANT: no credentialed speech recognition provider is configured in this
deployment. The default adapter returns an explicitly marked *demo* sample and
never presents itself as a real transcription of the uploaded audio. Browser
SpeechRecognition / SpeechSynthesis are used by the frontend instead; the
server endpoints exist for accessibility evaluation and traceability only.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

from backend.app.core.config import settings
from backend.app.core.exceptions import ValidationException
from backend.app.core.logging import logger

# Strict magic-byte signatures. A client-supplied content_type is never
# accepted as evidence of the actual audio format.
AUDIO_SIGNATURES = (
    (b"RIFF", 8, b"WAVE", "audio/wav"),
    (b"ID3", None, None, "audio/mpeg"),
    (b"OggS", None, None, "audio/ogg"),
    (b"\x1a\x45\xdf\xa3", None, None, "audio/webm"),
)


class BaseSpeechProvider(ABC):
    """Abstract speech-to-text provider interface."""

    is_demo: bool = False
    provider_label: str = "Unconfigured"

    @abstractmethod
    def transcribe(
        self,
        audio_content: bytes,
        mime_type: str,
        language_hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Convert speech audio bytes into a structured result."""
        raise NotImplementedError


class LocalDemoSpeechAdapter(BaseSpeechProvider):
    """Deterministic zero-dependency demo adapter.

    It ignores the audio bytes. Every field that would imply real recognition
    (confidence, duration, certainty) is intentionally left empty or uncertain.
    """

    is_demo = True
    provider_label = "CivicShield Local Demo Adapter (simulated; audio not analysed)"

    def transcribe(
        self,
        audio_content: bytes,
        mime_type: str,
        language_hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        is_pidgin = language_hint == "pcm"
        transcript = (
            "DEMO SAMPLE — no speech was recognised. "
            + (
                "Make una hear, dis na sample text wey demo system dey return."
                if is_pidgin
                else "This is sample text returned by the demo adapter; your audio was not analysed."
            )
        )
        return {
            "transcript": transcript,
            "detected_language": "pcm" if is_pidgin else "en",
            # No model scored this audio, so there is no real confidence value.
            "confidence": 0.0,
            "is_pidgin": is_pidgin,
            "duration_seconds": None,
            "is_uncertain": True,
            "demo_mode": True,
            "service_adapter": self.provider_label,
        }


# Backwards-compatible import used by existing integrations/tests.
LocalSpeechTestAdapter = LocalDemoSpeechAdapter


class CloudWhisperSpeechProvider(BaseSpeechProvider):
    """Unimplemented integration stub — NOT a credentialed provider.

    Constructing it with a key does not enable live transcription; it fails
    closed with a clear configuration error instead of returning fake text.
    """

    provider_label = "Cloud Whisper (not implemented)"

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key

    def transcribe(
        self,
        audio_content: bytes,
        mime_type: str,
        language_hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        raise ValidationException(
            "No live speech-to-text provider is configured for this deployment. "
            "Use browser dictation or configure a credentialed provider before enabling it."
        )


class SpeechTranscriptionService:
    """Validates audio and orchestrates the *configured* transcription adapter."""

    _provider: BaseSpeechProvider = LocalDemoSpeechAdapter()

    @classmethod
    def set_provider(cls, provider: BaseSpeechProvider) -> None:
        cls._provider = provider

    @classmethod
    def reset_provider(cls) -> None:
        """Restore the provider selected by deployment configuration."""
        cls._provider = cls._default_provider()

    @classmethod
    def _default_provider(cls) -> BaseSpeechProvider:
        if settings.VOICE_STT_PROVIDER == "disabled":
            return CloudWhisperSpeechProvider()
        return LocalDemoSpeechAdapter()

    @staticmethod
    def sniff_audio_type(prefix: bytes) -> Optional[str]:
        """Authoritative audio MIME detection from magic bytes only."""
        if len(prefix) >= 12 and prefix[0:4] == b"RIFF" and prefix[8:12] == b"WAVE":
            return "audio/wav"
        if prefix.startswith(b"ID3"):
            return "audio/mpeg"
        if len(prefix) > 1 and prefix[0] == 0xFF and prefix[1] & 0xE0 == 0xE0:
            return "audio/mpeg"
        if prefix.startswith(b"OggS"):
            return "audio/ogg"
        if prefix.startswith(b"\x1a\x45\xdf\xa3"):
            return "audio/webm"
        if len(prefix) >= 12 and prefix[4:8] == b"ftyp":
            return "audio/mp4"
        return None

    @classmethod
    def validate_audio(cls, audio_bytes: bytes, mime_type: str) -> str:
        """Validate audio bytes; return the authoritative detected MIME type."""
        if not audio_bytes:
            raise ValidationException("Audio file is empty. Please provide a valid voice recording.")
        if len(audio_bytes) > settings.MAX_UPLOAD_SIZE_BYTES:
            raise ValidationException(
                f"Audio recording exceeds the maximum size limit of "
                f"{settings.MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)}MB."
            )

        detected = cls.sniff_audio_type(audio_bytes[:32])
        if detected is None:
            raise ValidationException(
                "Unsupported audio format: file content is not a recognised WAV, MP3, OGG, WebM or M4A recording."
            )
        return detected

    @classmethod
    def transcribe(
        cls,
        audio_bytes: bytes,
        mime_type: str,
        language_hint: Optional[str] = None,
        report_id: Optional[str] = None,
        evidence_id: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        detected = cls.validate_audio(audio_bytes, mime_type)
        logger.info(
            "Voice transcription request (%s bytes, detected %s, declared %s) linked to "
            "report=%s evidence=%s using %s",
            len(audio_bytes), detected, mime_type, report_id, evidence_id, cls._provider.provider_label,
        )
        result = cls._provider.transcribe(
            audio_content=audio_bytes,
            mime_type=detected,
            language_hint=language_hint,
        )
        result.update(
            {
                "report_id": report_id,
                "evidence_id": evidence_id,
                "filename": filename,
                "detected_mime_type": detected,
                "declared_mime_type": mime_type,
            }
        )
        return result


# Select the provider once at import time from deployment configuration.
SpeechTranscriptionService.reset_provider()
