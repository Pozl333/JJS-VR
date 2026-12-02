#!/usr/bin/env python3
"""Лаунчер JJS VR Tracker (совместимость со старым путём запуска).

Сам трекер разбит на модули-ноды в пакете tracker/jjs_vr/.
Запуск: python tracker/jjs_vr_tracker.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jjs_vr.app import main

if __name__ == "__main__":
    main()
