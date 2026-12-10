"""Shared subtitle primitives: audio extraction, Whisper transcription and SRT/VTT rendering."""

import logging
import math
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# Коды языков для Whisper (ISO 639-1)
WHISPER_LANGUAGE_MAP = {
    "ru": "ru",
    "en": "en",
    "kg": "ky",  # киргизский
    "uz": "uz",
    "tg": "tg",  # таджикский может не быть, fallback на auto
}


class SubtitleTimingError(RuntimeError):
    """ASR returned speech without usable subtitle timestamps."""


def _resolve_asr_model(base_url: str, language: str | None) -> str:
    """Use the verified timestamp-capable Russian STT route on Polza."""
    if urlsplit(base_url).hostname == "polza.ai" and language == "ru":
        # Polza's Whisper routes currently reject verbose_json despite their catalog.
        return os.getenv("POLZA_AI_ASR_MODEL", "").strip() or "ai-sage/gigaam-v3-diarize"
    return "whisper-1"


def _seg_field(seg, key: str, default=None):
    """
    Безопасно достаёт поле сегмента из OpenAI Whisper ответа.
    Поддерживает как dict, так и объекты TranscriptionSegment (атрибуты).
    """
    if isinstance(seg, dict):
        return seg.get(key, default)
    return getattr(seg, key, default)


def _resolve_asr_credentials() -> tuple[str, str | None]:
    """(api_key, base_url) для Whisper — те же креды, что у остального LLM-стека.

    Прод работает через Polza, и она отдаёт ``/audio/transcriptions``, поэтому требовать
    именно ``OPENAI_API_KEY`` нельзя. Приоритет провайдеров общий для всех
    OpenAI-совместимых вызовов, см. ``platform.llm.openai_compat``.
    """
    from content_factory.platform.llm.openai_compat import resolve_openai_compatible_credentials

    return resolve_openai_compatible_credentials()


def _get_openai_client():
    """Возвращает OpenAI-совместимый клиент для Whisper (тот же провайдер, что и LLM)."""
    from openai import OpenAI
    api_key, base_url = _resolve_asr_credentials()
    return OpenAI(api_key=api_key, base_url=base_url)


def _format_timestamp_srt(seconds: float) -> str:
    """Форматирует секунды в SRT-таймкод 00:00:00,000."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _format_timestamp_vtt(seconds: float) -> str:
    """Форматирует секунды в VTT-таймкод 00:00:00.000."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def build_srt(segments: list[dict]) -> str:
    """Собирает строку SRT из списка сегментов {start, end, text}."""
    lines = []
    for i, seg in enumerate(segments, 1):
        start = seg.get("start", 0)
        end = seg.get("end", 0)
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        lines.append(str(i))
        lines.append(f"{_format_timestamp_srt(start)} --> {_format_timestamp_srt(end)}")
        lines.append(text.replace("\n", " "))
        lines.append("")
    return "\n".join(lines).strip()


def build_vtt(segments: list[dict]) -> str:
    """Собирает строку WebVTT из списка сегментов {start, end, text}."""
    lines = ["WEBVTT", ""]
    for seg in segments:
        start = seg.get("start", 0)
        end = seg.get("end", 0)
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        lines.append(f"{_format_timestamp_vtt(start)} --> {_format_timestamp_vtt(end)}")
        lines.append(text.replace("\n", " "))
        lines.append("")
    return "\n".join(lines).strip()


def extract_audio(video_path: str | Path, progress_callback: Callable[[str], None] | None = None) -> str:
    """
    Извлекает аудиодорожку из видео в временный mp3 через ffmpeg.

    Returns:
        Путь к созданному аудиофайлу.
    """
    if progress_callback:
        progress_callback("extract_audio")
    video_path = Path(video_path)
    if not video_path.is_file():
        raise FileNotFoundError(f"Видео не найдено: {video_path}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg не найден. Установите ffmpeg (например: apt install ffmpeg) для обработки видео."
        )
    suffix = ".mp3"
    fd, out_path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    try:
        cmd = [
            ffmpeg,
            "-y",
            "-i", str(video_path),
            "-vn",
            "-acodec", "libmp3lame",
            "-ac", "1",
            "-q:a", "4",
            "-ar", "16000",
            out_path,
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode != 0:
            stderr = (result.stderr or "")[-1000:]
            raise RuntimeError(f"ffmpeg завершился с ошибкой: {stderr}")
        return out_path
    except Exception:
        if os.path.exists(out_path):
            try:
                os.unlink(out_path)
            except OSError:
                pass
        raise


def transcribe(
    audio_path: str,
    source_language: str | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> list[dict]:
    """
    Транскрибирует аудио через OpenAI Whisper API.

    Args:
        audio_path: путь к аудиофайлу
        source_language: код языка речи (ru, en, kg, uz, tg) или None для авто
        progress_callback: вызывается с фазой "transcribe"

    Returns:
        Список сегментов [{"start": float, "end": float, "text": str}, ...]
    """
    if progress_callback:
        progress_callback("transcribe")
    client = _get_openai_client()
    lang = None
    if source_language:
        lang = WHISPER_LANGUAGE_MAP.get(source_language.lower(), source_language.lower())
        if lang == "tg":
            lang = None
    model = _resolve_asr_model(str(getattr(client, "base_url", "")), lang)
    logger.info("Subtitle ASR request model=%s language=%s format=verbose_json", model, lang or "auto")
    with open(audio_path, "rb") as f:
        create_kwargs = {
            "model": model,
            "file": f,
            "response_format": "verbose_json",
        }
        if lang:
            create_kwargs["language"] = lang
        response = client.audio.transcriptions.create(**create_kwargs)
    segments: list[dict] = []
    for seg in getattr(response, "segments", None) or []:
        start = float(_seg_field(seg, "start", 0.0) or 0.0)
        end = float(_seg_field(seg, "end", 0.0) or 0.0)
        text_val = _seg_field(seg, "text", "") or ""
        text = str(text_val).strip()
        # Never manufacture zero-length cues or pass invalid ASR timestamps to rendering.
        if text and (not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start):
            raise SubtitleTimingError("Распознавание вернуло некорректные таймкоды субтитров")
        segments.append({"start": start, "end": end, "text": text})
    if not segments and getattr(response, "text", None):
        raise SubtitleTimingError("Распознавание вернуло текст без таймкодов; субтитры не созданы")
    return segments
