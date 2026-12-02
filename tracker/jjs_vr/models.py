"""Нода моделей: загрузка .task моделей MediaPipe при первом запуске."""

import urllib.request

from .config import MODELS_DIR


def ensure_model(url: str, filename: str) -> str:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    p = MODELS_DIR / filename
    if not p.exists():
        urllib.request.urlretrieve(url, p)
    return str(p)
