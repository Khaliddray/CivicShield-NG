"""Accessibility Voice I/O endpoints — honest capability reporting.

Server-side STT currently uses a clearly labelled demo adapter; server-side TTS
is not implemented. Real dictation and read-aloud happen in the citizen's
browser via the Web Speech API. Responses must never imply otherwise.
"""

from typing import Optional

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel, Field

from backend.app.core.config import settings
from backend.app.common.schemas import APIResponse
from backend.app.modules.ai_engine.speech import SpeechTranscriptionService

router = APIRouter(prefix="/voice", tags=["Accessibility & Voice I/O"])


class VoiceTranscriptionResponse(BaseModel):
    """Transcription result. `demo_mode=true` means no audio was analysed."""

    transcript: str
    detected_language: str
    confidence: float
    is_pidgin: bool = False
    duration_seconds: Optional[float] = None
    service_adapter: str
    demo_mode: bool = True
    detected_mime_type: Optional[str] = None
    declared_mime_type: Optional[str] = None
    report_id: Optional[str] = None
    evidence_id: Optional[str] = None
    is_uncertain: bool = True


class SpeechSynthesisRequest(BaseModel):
    text: str = Field(min_length=2, max_length=2000, description="Factual clarification or advisory text to speak")
    language: str = Field(default="en", description="Target language: en (English) or pcm (Nigerian Pidgin)")
    voice_speed: str = Field(default="normal", description="Speed: slow, normal, fast")


class SpeechSynthesisResponse(BaseModel):
    """Explicitly reports that no server-generated audio is available."""

    status: str
    language: str
    text_length: int
    audio_format: Optional[str] = None
    audio_url: Optional[str] = None
    server_generated_audio: bool = False
    message: str
    service_adapter: str


class VoiceService:
    @classmethod
    def transcribe_audio(
        cls,
        audio_content: bytes,
        mime_type: str,
        filename: Optional[str] = None,
        language_hint: Optional[str] = None,
        report_id: Optional[str] = None,
        evidence_id: Optional[str] = None,
    ) -> VoiceTranscriptionResponse:
        result = SpeechTranscriptionService.transcribe(
            audio_bytes=audio_content,
            mime_type=mime_type,
            language_hint=language_hint,
            report_id=report_id,
            evidence_id=evidence_id,
            filename=filename,
        )
        return VoiceTranscriptionResponse(
            transcript=result["transcript"],
            detected_language=result["detected_language"],
            confidence=result["confidence"],
            is_pidgin=result.get("is_pidgin", False),
            duration_seconds=result.get("duration_seconds"),
            service_adapter=result["service_adapter"],
            demo_mode=result.get("demo_mode", True),
            detected_mime_type=result.get("detected_mime_type"),
            declared_mime_type=result.get("declared_mime_type"),
            report_id=result.get("report_id"),
            evidence_id=result.get("evidence_id"),
            is_uncertain=result.get("is_uncertain", True),
        )

    @classmethod
    def synthesize_speech(cls, request: SpeechSynthesisRequest) -> SpeechSynthesisResponse:
        """Never claim audio generation that did not occur."""
        lang = request.language.lower()
        if lang not in ["en", "pcm", "ha", "yo", "ig"]:
            lang = "en"
        if settings.VOICE_TTS_PROVIDER == "browser":
            message = (
                "No server-generated audio is available. Read-aloud is performed locally by "
                "the browser's text-to-speech feature; the text is unchanged."
            )
        else:
            message = "Server-side speech synthesis is disabled for this deployment."
        return SpeechSynthesisResponse(
            status="NOT_AVAILABLE",
            language=lang,
            text_length=len(request.text),
            audio_format=None,
            audio_url=None,
            server_generated_audio=False,
            message=message,
            service_adapter="Not configured (browser text-to-speech only)",
        )


@router.post(
    "/transcribe",
    response_model=APIResponse[VoiceTranscriptionResponse],
    summary="Return a labelled demo transcript for uploaded audio (no server STT provider)",
)
async def transcribe_voice(
    file: UploadFile = File(..., description="Audio file recording (wav, mp3, ogg, webm, m4a)"),
    language_hint: Optional[str] = Form(None, description="Optional language hint: en, pcm"),
    report_id: Optional[str] = Form(None, description="Optional associated report ID for traceability"),
    evidence_id: Optional[str] = Form(None, description="Optional associated evidence record ID"),
) -> APIResponse[VoiceTranscriptionResponse]:
    """Validate audio and return an honestly labelled demo result."""
    declared_mime = file.content_type or "application/octet-stream"
    content = await file.read()
    result = VoiceService.transcribe_audio(
        audio_content=content,
        mime_type=declared_mime,
        filename=file.filename,
        language_hint=language_hint,
        report_id=report_id,
        evidence_id=evidence_id,
    )
    return APIResponse(
        data=result,
        message=(
            "Demo transcription only: no speech recognition provider is configured, so the "
            "uploaded audio was not analysed. Do not treat this text as a transcript."
        ),
    )


@router.post(
    "/synthesize",
    response_model=APIResponse[SpeechSynthesisResponse],
    summary="Report that server-side speech synthesis is unavailable (use browser TTS)",
)
def synthesize_speech(
    payload: SpeechSynthesisRequest,
) -> APIResponse[SpeechSynthesisResponse]:
    result = VoiceService.synthesize_speech(payload)
    return APIResponse(data=result, message=result.message)
