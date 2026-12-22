import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    mode: str
    youtube_key: str
    gemini_key: str
    model: str
    db_path: Path
    gemini_timeout_seconds: int = 120
    fallback_models: tuple[str, ...] = ('gemini-3.8-flash',)


def settings() -> Settings:
    load_dotenv(ROOT / '.env')
    path = Path(os.getenv('DATABASE_PATH', 'data/shortform.db'))
    try:
        seconds = max(30, min(300, int(os.getenv('GEMINI_TIMEOUT_SECONDS', '120'))))
    except ValueError:
        seconds = 120
    return Settings(
        os.getenv('APP_MODE', 'demo'), os.getenv('YOUTUBE_API_KEY', ''),
        os.getenv('GEMINI_API_KEY', ''), os.getenv('GEMINI_MODEL', 'gemini-4-hydrogen'),
        path if path.is_absolute() else ROOT / path, seconds,
        tuple(m.strip() for m in os.getenv('GEMINI_FALLBACK_MODELS', 'gemini-3.8-flash').split(',') if m.strip()),
    )
