# JJS-VR

Веб-камера + телефон (опционально) как 6DoF VR-трекер головы и рук для SteamVR и Roblox (JJS VR).

## Состав проекта
- `tracker/jjs_vr_tracker.py` — тонкий лаунчер (совместимость со старым путём запуска).
- `tracker/jjs_vr/` — модульная система трекинга: каждая часть трекинга = отдельная нода.
- `SteamVR_Driver/` — готовый собранный OpenVR-драйвер (`driver_jjsvr.dll`).
- `driver/` — исходники C++ драйвера (`driver_jjsvr.cpp`, `CMakeLists.txt`).
- `_portable_msvc/portable-msvc.py` — скрипт загрузки портативного MSVC/Windows SDK для пересборки драйвера.
- `Запустить_Трекер.bat` — быстрый запуск трекера.

## Ноды трекера (`tracker/jjs_vr/`)
| Нода | Ответственность |
|------|-----------------|
| `config.py` | Константы, пути, `AppConfig` (настройки в `settings.json`) |
| `math3d.py` | Кватернионы, матрицы, One Euro фильтры, дебаунсер жестов |
| `webcam.py` | Захват веб-камеры (OpenCV) + подготовка кадра для ИИ |
| `head.py` | 6DoF головы по лицевым ориентирам (face landmarker) |
| `hands.py` | 6DoF кистей, пальцы, жесты (peace/horns/pinch/fist/point) |
| `stereo.py` | Калибровка 2-й камеры и триангуляция 3D-глубины Z |
| `phone/bridge.py` | HTTPS/WebSocket сервер приёма кадров с телефона |
| `phone/vision.py` | Hand landmarker по кадрам телефона (WiFi или USB) |
| `phone/page.py` | HTML/JS клиент камеры телефона |
| `driver_link.py` | UDP-стрим 90Hz в SteamVR-драйвер |
| `worker.py` | Оркестратор: связывает ноды в главном цикле трекинга |
| `tls.py` | Самоподписанный сертификат для HTTPS телефона |
| `netutils.py` | Поиск LAN IP, установка/поиск ADB |
| `win32.py` | Hotkeys, курсор Roblox, приоритет процесса, acrylic |
| `ui/` | HUD-окно (`window.py`), вьюпорты (`viewports.py`), виджеты (`widgets.py`) |

## Быстрый старт

**Для новичков: [БЫСТРЫЙ_СТАРТ.md](БЫСТРЫЙ_СТАРТ.md)** — пошаговая инструкция «для тех, кто вообще не шарит».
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
