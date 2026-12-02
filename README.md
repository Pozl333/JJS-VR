# JJS-VR

Веб-камера + телефон (опционально) как 6DoF VR-трекер головы и рук для SteamVR и Roblox (JJS VR).

## Состав проекта
- `tracker/jjs_vr_tracker.py` — трекер головы, рук и жестов (MediaPipe + PySide6 HUD) + сервер 2-й камеры.
- `SteamVR_Driver/` — готовый собранный OpenVR-драйвер (`driver_jjsvr.dll`).
- `driver/` — исходники C++ драйвера (`driver_jjsvr.cpp`, `CMakeLists.txt`).
- `_portable_msvc/portable-msvc.py` — скрипт загрузки портативного MSVC/Windows SDK для пересборки драйвера.
- `Запустить_Трекер.bat` — быстрый запуск трекера.

## Быстрый старт
```bash
pip install -r requirements.txt
python tracker/jjs_vr_tracker.py
```

## Сборка C++ драйвера (если нужно пересобрать)
1. Запустите `_portable_msvc/portable-msvc.py` (скачает компилятор в `_portable_msvc/msvc/`).
2. Соберите `driver/driver_jjsvr.cpp` через CMake или `setup_x64.bat`.

## Горячие клавиши трекера
- `F1` — режим мыши/луча | `F2` / `F3` — инверсия взгляда | `F4` — настройки камеры
- `F5` — турбо-выдержка | `F6` — переворот 180° | `F7` — фиксация головы
- `F8` — центр стойки | `F9` — автоповорот 360° | `F10` — пауза
