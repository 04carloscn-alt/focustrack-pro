"""Monitor opcional de ventana activa (Fase 2).

Un hilo *daemon* consulta cada 5 segundos el título de la ventana en primer
plano y lo clasifica como productivo, distracción o neutral según palabras
clave. Solo se mira la ventana activa, así que YouTube reproduciendo música en
una pestaña o ventana de fondo mientras trabajas en VS Code cuenta como
productivo (regla de segundo plano).

Backends sin dependencias extra:

* **Windows:** ``ctypes`` + ``GetForegroundWindow``/``GetWindowTextW``.
* **Linux (X11):** ``xdotool getactivewindow getwindowname`` (``sudo apt
  install xdotool``). En Wayland puro no hay API estándar y el monitor queda
  deshabilitado.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from datetime import date
from typing import Callable, Optional

from database import Database

PRODUCTIVE = "PRODUCTIVE"
DISTRACTION = "DISTRACTION"
NEUTRAL = "NEUTRAL"

PRODUCTIVE_KEYWORDS: tuple[str, ...] = ("Kaggle", "Colab", "Visual Studio Code", "VS Code",
                                        "GitHub", "Overleaf", "Jupyter", "PyCharm")
DISTRACTION_KEYWORDS: tuple[str, ...] = ("YouTube", "Instagram", "Facebook", "TikTok",
                                         "Netflix", "Twitter", " X ", "Reddit")

POLL_SECONDS = 5
FLUSH_EVERY_POLLS = 12  # escribe a la base de datos cada ~60 s


def classify_title(title: str) -> tuple[str, str]:
    """Clasifica el título de una ventana.

    Las palabras de distracción se evalúan primero: una pestaña de YouTube en
    primer plano es distracción aunque el título contenga también "GitHub".

    Args:
        title: Título de la ventana activa.

    Returns:
        ``(clasificación, palabra clave)``; la palabra es ``"-"`` si es neutral.
    """
    lowered = f" {title.lower()} "
    for keyword in DISTRACTION_KEYWORDS:
        if keyword.lower() in lowered:
            return DISTRACTION, keyword.strip()
    for keyword in PRODUCTIVE_KEYWORDS:
        if keyword.lower() in lowered:
            return PRODUCTIVE, "VS Code" if keyword == "Visual Studio Code" else keyword
    return NEUTRAL, "-"


def _windows_title() -> Optional[str]:
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _xdotool_title() -> Optional[str]:
    try:
        result = subprocess.run(["xdotool", "getactivewindow", "getwindowname"],
                                capture_output=True, text=True, timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() or None


def get_title_reader() -> Optional[Callable[[], Optional[str]]]:
    """Devuelve la función que lee el título activo en este SO, o ``None``."""
    if sys.platform.startswith("win"):
        return _windows_title
    if sys.platform.startswith("linux") and shutil.which("xdotool"):
        return _xdotool_title
    return None


class ActivityMonitor:
    """Hilo que acumula segundos por clasificación de ventana activa."""

    def __init__(self, db: Database) -> None:
        """Prepara el monitor (no arranca hasta llamar a :meth:`start`).

        Args:
            db: Base de datos donde se acumulan los segundos.
        """
        self._db = db
        self._reader = get_title_reader()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._pending: dict[tuple[date, str, str], int] = {}
        self.current: tuple[str, str] = (NEUTRAL, "-")

    @property
    def available(self) -> bool:
        """``True`` si el SO permite leer la ventana activa."""
        return self._reader is not None

    @property
    def running(self) -> bool:
        """``True`` mientras el hilo está activo."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """Arranca el hilo. Devuelve ``False`` si no hay backend disponible."""
        if not self.available or self.running:
            return self.running
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="activity-monitor", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        """Detiene el hilo y vuelca lo pendiente a la base de datos."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=POLL_SECONDS + 1)
        self._thread = None
        self.flush()

    def flush(self) -> None:
        """Escribe los segundos acumulados en memoria."""
        with self._lock:
            pending, self._pending = self._pending, {}
        for (day, classification, keyword), seconds in pending.items():
            self._db.add_window_activity(day, classification, keyword, seconds)

    def _run(self) -> None:
        assert self._reader is not None
        polls = 0
        while not self._stop.wait(POLL_SECONDS):
            title = self._reader() or ""
            self.current = classify_title(title)
            key = (date.today(), *self.current)
            with self._lock:
                self._pending[key] = self._pending.get(key, 0) + POLL_SECONDS
            polls += 1
            if polls % FLUSH_EVERY_POLLS == 0:
                self.flush()
