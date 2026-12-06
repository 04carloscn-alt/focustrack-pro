"""Roadmap de objetivos en Markdown (extensión de FocusTrack Pro).

El roadmap es un archivo Markdown normal, editable en cualquier editor y que
GitHub muestra como checklist. La app lo lee, marca/desmarca tareas
reescribiendo solo el ``[ ]``/``[x]`` de la línea correspondiente, y lo cruza
con los registros de tiempo.

Formato::

    # Título del roadmap

    ## Fase 1: Nombre de la fase

    ### Semana 1: Tema de la semana
    > Fechas: 2026-12-02 → 2026-12-08 · Meta: 5 h/día

    - [ ] Una tarea
    - [x] Una tarea terminada
    - [ ] Tarea de tesis #tesis      (▶ la cronometra como Tesis)
    - [ ] Clase de inglés #escuela   (▶ como Escuela; también #hogar, #ejercicio)

    ### Pausa
    > Fechas: 2026-12-24 → 2027-01-07 · Descanso

* ``Meta: N h/día`` fija la meta diaria de esos días (``Descanso`` = 0 h).
* Cualquier otra línea de texto dentro de una semana se muestra como nota.

Meta vinculada: al pulsar ▶ en una tarea, esa tarea queda vinculada a su
estado (p. ej. Estudio / Dev). Desde entonces, cada vez que se elige ese estado
en el widget, el tiempo se anota en la tarea, hasta completarla o desvincularla.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

PROJECT_DIR = Path(__file__).resolve().parent
EXAMPLE_PATH = PROJECT_DIR / "roadmap.example.md"
TASK_NOTE_PREFIX = "Roadmap · "
#: Etiqueta de la tarea → estado con el que se cronometra (por defecto Estudio / Dev).
TAG_STATES: dict[str, str] = {
    "#tesis": "THESIS",
    "#escuela": "SCHOOL",
    "#hogar": "HOUSEHOLD",
    "#ejercicio": "EXERCISE",
}
DEFAULT_TASK_STATE = "STUDY_DEV"
FOCUS_META_PREFIX = "roadmap_focus:"

_TASK_RE = re.compile(r"^(\s*[-*+]\s+\[)([ xX])(\]\s+)(.+?)\s*$")
_DATES_RE = re.compile(
    r"Fechas?:\s*(\d{4}-\d{2}-\d{2})\s*(?:→|->|–|—|\.\.|a|al|hasta)\s*(\d{4}-\d{2}-\d{2})", re.IGNORECASE
)
_GOAL_RE = re.compile(r"Meta:\s*(\d+(?:[.,]\d+)?)\s*h", re.IGNORECASE)
_REST_RE = re.compile(r"\bDescanso\b", re.IGNORECASE)
_TAG_RE = re.compile(r"(?<!\S)#[\w-]+")


def default_roadmap_path() -> Path:
    """Ruta del roadmap personal (``FOCUSTRACK_ROADMAP`` o ``roadmap.md``)."""
    env = os.environ.get("FOCUSTRACK_ROADMAP")
    return Path(env).expanduser() if env else PROJECT_DIR / "roadmap.md"


def ensure_roadmap(path: Optional[Path] = None) -> Path:
    """Crea el roadmap personal copiando la plantilla si aún no existe.

    Returns:
        La ruta del roadmap personal.
    """
    path = path or default_roadmap_path()
    if not path.exists() and EXAMPLE_PATH.exists():
        shutil.copyfile(EXAMPLE_PATH, path)
    return path


@dataclass
class Task:
    """Una línea ``- [ ]`` del roadmap."""

    line_no: int
    text: str
    done: bool

    @property
    def tags(self) -> list[str]:
        """Etiquetas ``#algo`` de la tarea, en minúsculas."""
        return [t.lower() for t in _TAG_RE.findall(self.text)]

    @property
    def title(self) -> str:
        """Texto de la tarea sin etiquetas ni marcas de Markdown."""
        clean = _TAG_RE.sub("", self.text).replace("**", "").replace("`", "")
        return re.sub(r"\s{2,}", " ", clean).strip()

    @property
    def state_code(self) -> str:
        """Estado que se cronometra con ▶ según sus etiquetas (ver :data:`TAG_STATES`)."""
        return next((TAG_STATES[t] for t in self.tags if t in TAG_STATES), DEFAULT_TASK_STATE)

    @property
    def note(self) -> str:
        """Nota con la que se guardan los bloques de esta tarea."""
        return f"{TASK_NOTE_PREFIX}{self.title}"


@dataclass
class Week:
    """Una sección ``###`` (semana o periodo) del roadmap."""

    title: str
    phase: str
    start: Optional[date] = None
    end: Optional[date] = None
    goal_hours: Optional[float] = None
    is_rest: bool = False
    notes: list[str] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)

    @property
    def done_count(self) -> int:
        """Tareas completadas."""
        return sum(t.done for t in self.tasks)

    @property
    def progress(self) -> float:
        """Fracción de tareas completadas (1.0 si no tiene tareas)."""
        return self.done_count / len(self.tasks) if self.tasks else 1.0

    def contains(self, day: date) -> bool:
        """``True`` si ``day`` cae dentro de las fechas de la semana."""
        return bool(self.start and self.end and self.start <= day <= self.end)

    def status(self, today: date) -> str:
        """``"pasada"``, ``"actual"``, ``"futura"`` o ``"sin fechas"``."""
        if not (self.start and self.end):
            return "sin fechas"
        if today > self.end:
            return "pasada"
        if today < self.start:
            return "futura"
        return "actual"

    def pace(self, today: date) -> Optional[str]:
        """Compara tareas hechas con el tiempo transcurrido de la semana.

        Returns:
            ``"al día"``, ``"atrasado"``, ``"completa"`` o ``None`` si no aplica.
        """
        if not self.tasks or self.is_rest or not (self.start and self.end):
            return None
        if self.done_count == len(self.tasks):
            return "completa"
        if today < self.start:
            return None
        total_days = (self.end - self.start).days + 1
        elapsed = min(total_days, (today - self.start).days + 1) / total_days
        return "al día" if self.progress + 0.15 >= elapsed else "atrasado"


@dataclass
class Roadmap:
    """Roadmap completo leído de disco."""

    path: Path
    title: str
    weeks: list[Week]
    digest: str

    @property
    def tasks(self) -> list[Task]:
        """Todas las tareas en orden."""
        return [t for w in self.weeks for t in w.tasks]

    @property
    def done_count(self) -> int:
        """Total de tareas completadas."""
        return sum(t.done for t in self.tasks)

    @property
    def progress(self) -> float:
        """Fracción global de tareas completadas."""
        tasks = self.tasks
        return self.done_count / len(tasks) if tasks else 0.0

    def find_task(self, title: str) -> Optional[Task]:
        """Busca una tarea por su título limpio."""
        return next((t for t in self.tasks if t.title == title), None)

    def week_for(self, day: date) -> Optional[Week]:
        """La semana que contiene ``day``, si existe."""
        return next((w for w in self.weeks if w.contains(day)), None)

    def span(self) -> Optional[tuple[date, date]]:
        """Primer y último día cubiertos por semanas con fechas."""
        dated = [w for w in self.weeks if w.start and w.end]
        if not dated:
            return None
        return min(w.start for w in dated), max(w.end for w in dated)  # type: ignore[type-var]


def parse_roadmap(text: str, path: Path) -> Roadmap:
    """Convierte el Markdown en un :class:`Roadmap`.

    Args:
        text: Contenido del archivo.
        path: Ruta de origen (se guarda para poder reescribirlo).
    """
    title = path.stem
    phase = ""
    weeks: list[Week] = []
    current: Optional[Week] = None
    for line_no, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if line.startswith("### "):
            current = Week(title=line[4:].strip(), phase=phase)
            weeks.append(current)
        elif line.startswith("## "):
            phase, current = line[3:].strip(), None
        elif line.startswith("# "):
            title = line[2:].strip()
        elif match := _TASK_RE.match(raw):
            if current is None:
                current = Week(title=phase or "General", phase=phase)
                weeks.append(current)
            current.tasks.append(Task(line_no, match.group(4), match.group(2).lower() == "x"))
        elif current is not None and line and not line.startswith("<!--"):
            dates = _DATES_RE.search(line)
            if dates:
                current.start = date.fromisoformat(dates.group(1))
                current.end = date.fromisoformat(dates.group(2))
                goal = _GOAL_RE.search(line)
                current.is_rest = bool(_REST_RE.search(line))
                if goal:
                    current.goal_hours = float(goal.group(1).replace(",", "."))
                elif current.is_rest:
                    current.goal_hours = 0.0
            else:
                current.notes.append(line.lstrip(">*-• ").strip())
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
    return Roadmap(path=path, title=title, weeks=weeks, digest=digest)


def load_roadmap(path: Optional[Path] = None) -> Optional[Roadmap]:
    """Lee el roadmap de disco; ``None`` si el archivo no existe."""
    path = path or default_roadmap_path()
    if not path.exists():
        return None
    return parse_roadmap(path.read_text(encoding="utf-8"), path)


def set_task_done(roadmap: Roadmap, task: Task, done: bool) -> Roadmap:
    """Marca o desmarca una tarea reescribiendo solo su casilla en disco.

    Relee el archivo antes de escribir; si la línea ya no corresponde a la
    tarea (se editó por fuera), lanza ``ValueError`` para que la UI recargue.

    Returns:
        El roadmap releído tras el cambio.
    """
    raw = roadmap.path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(newline)
    match = _TASK_RE.match(lines[task.line_no]) if task.line_no < len(lines) else None
    if not match or match.group(4) != task.text:
        raise ValueError("El roadmap cambió en disco; se recargará.")
    lines[task.line_no] = f"{match.group(1)}{'x' if done else ' '}{match.group(3)}{match.group(4)}"
    roadmap.path.write_bytes(newline.join(lines).encode("utf-8"))
    return parse_roadmap(roadmap.path.read_text(encoding="utf-8"), roadmap.path)


def sync_goals(roadmap: Roadmap, db) -> bool:  # db: database.Database (evita import circular)
    """Copia las metas ``Meta: N h/día`` del roadmap a ``daily_goals``.

    Solo actúa si el contenido relevante cambió desde la última sincronización.
    Dentro del rango del roadmap se reemplazan las metas existentes; el día
    siguiente al final se restaura la meta que había antes del roadmap.

    Returns:
        ``True`` si se escribieron metas.
    """
    span = roadmap.span()
    goal_weeks = [w for w in roadmap.weeks if w.start and w.goal_hours is not None]
    signature = "|".join(f"{w.start}:{w.end}:{w.goal_hours}" for w in goal_weeks)
    key = hashlib.sha1(signature.encode()).hexdigest()
    if not span or not goal_weeks or db.get_meta("roadmap_goals_sig") == key:
        return False
    first, last = span
    previous = db.get_meta("roadmap_base_goal")
    if previous is None:
        previous = str(db.get_goal(first - timedelta(days=1)))
        db.set_meta("roadmap_base_goal", previous)
    db.delete_goals_between(first, last + timedelta(days=1))
    for week in sorted(goal_weeks, key=lambda w: w.start):
        db.set_goal(week.start, round(week.goal_hours * 3600))  # type: ignore[operator]
        if week.end and not any(w.contains(week.end + timedelta(days=1)) for w in goal_weeks):
            db.set_goal(week.end + timedelta(days=1), int(previous))
    db.set_meta("roadmap_goals_sig", key)
    return True


# ------------------------------------------------------------ metas vinculadas
def get_focus_title(db, state_code: str) -> Optional[str]:
    """Título de la tarea vinculada a ``state_code`` (o ``None``)."""
    return db.get_meta(FOCUS_META_PREFIX + state_code) or None


def set_focus(db, state_code: str, task: Optional[Task]) -> None:
    """Vincula ``task`` a ``state_code``; ``None`` desvincula."""
    db.set_meta(FOCUS_META_PREFIX + state_code, task.title if task else "")


def resolve_focus(roadmap: Roadmap, db, state_code: str) -> Optional[Task]:
    """Tarea vinculada a ``state_code`` si sigue pendiente.

    Si la tarea ya se completó o desapareció del roadmap, el vínculo se borra
    (se desactiva solo al completar la meta).
    """
    title = get_focus_title(db, state_code)
    if not title:
        return None
    task = roadmap.find_task(title)
    if task is None or task.done:
        set_focus(db, state_code, None)
        return None
    return task


def is_focused(db, task: Task) -> bool:
    """``True`` si ``task`` es la tarea vinculada de su estado."""
    return get_focus_title(db, task.state_code) == task.title
