"""Capa de persistencia y métricas de FocusTrack Pro (RF-03, sección 5).

Todas las marcas de tiempo se guardan en hora local con formato ISO 8601
``YYYY-MM-DD HH:MM:SS``. Ese formato es ordenable como texto, lo que permite
filtrar rangos directamente en SQL.

Invariantes que mantiene esta clase:

* Hay como máximo un registro activo (``end_time IS NULL``).
* Los bloques no se solapan: cualquier inserción o edición manual recorta,
  divide o elimina los bloques existentes que ocupen el mismo intervalo.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional

from states import DEFAULT_GOAL_SECONDS, NET_WORK_CODES, get_state

TS_FORMAT = "%Y-%m-%d %H:%M:%S"
DATE_FORMAT = "%Y-%m-%d"

#: Tiempo sin latido a partir del cual se considera que la app estuvo cerrada.
GAP_THRESHOLD = timedelta(minutes=2)
#: Separación máxima entre dos bloques netos para considerarlos un mismo bloque
#: de Deep Work.
DEEP_WORK_JOIN_TOLERANCE = timedelta(seconds=60)

SCHEMA = """
CREATE TABLE IF NOT EXISTS state_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    state_code TEXT NOT NULL,
    category TEXT NOT NULL,
    start_time TIMESTAMP NOT NULL,
    end_time TIMESTAMP,
    duration_seconds INTEGER,
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_state_logs_start ON state_logs(start_time);

CREATE TABLE IF NOT EXISTS daily_goals (
    date TEXT PRIMARY KEY,
    target_net_seconds INTEGER DEFAULT 18000
);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS window_activity (
    date TEXT NOT NULL,
    classification TEXT NOT NULL,
    keyword TEXT NOT NULL,
    seconds INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (date, classification, keyword)
);
"""


def default_db_path() -> Path:
    """Ruta por defecto de ``timetracker.db``.

    Se puede sobreescribir con la variable de entorno ``FOCUSTRACK_DB``; si no
    existe, la base de datos vive junto al código fuente (sin rutas absolutas
    hardcodeadas, RNF-03).

    Returns:
        Ruta al archivo SQLite.
    """
    env = os.environ.get("FOCUSTRACK_DB")
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parent / "timetracker.db"


def now() -> datetime:
    """Hora local actual truncada a segundos."""
    return datetime.now().replace(microsecond=0)


def to_ts(value: datetime) -> str:
    """Serializa un ``datetime`` al formato de la base de datos."""
    return value.strftime(TS_FORMAT)


def from_ts(value: Optional[str]) -> Optional[datetime]:
    """Convierte un texto de la base de datos en ``datetime`` (o ``None``)."""
    return datetime.strptime(value, TS_FORMAT) if value else None


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Devuelve el intervalo ``[00:00, 00:00 del día siguiente)`` de ``day``."""
    start = datetime(day.year, day.month, day.day)
    return start, start + timedelta(days=1)


@dataclass
class LogEntry:
    """Fila de ``state_logs``.

    Attributes:
        id: Clave primaria.
        state_code: Código del estado.
        category: Categoría del estado.
        start: Inicio del bloque.
        end: Fin del bloque, ``None`` si sigue activo.
        duration_seconds: Duración total (solo bloques cerrados).
        notes: Nota libre opcional.
    """

    id: int
    state_code: str
    category: str
    start: datetime
    end: Optional[datetime]
    duration_seconds: Optional[int]
    notes: Optional[str]

    @property
    def is_active(self) -> bool:
        """``True`` si el bloque sigue abierto."""
        return self.end is None


@dataclass
class Interval:
    """Bloque recortado a una ventana de tiempo (p. ej. un día)."""

    state_code: str
    start: datetime
    end: datetime
    log_id: int

    @property
    def seconds(self) -> int:
        """Duración del intervalo en segundos."""
        return int((self.end - self.start).total_seconds())


@dataclass
class Gap:
    """Periodo en el que la aplicación estuvo cerrada.

    Attributes:
        start: Último instante conocido con la app abierta.
        end: Momento de reapertura.
        previous_code: Estado activo (o último estado) antes del cierre.
        crashed: ``True`` si el cierre fue inesperado y el estado quedó abierto.
    """

    start: datetime
    end: datetime
    previous_code: Optional[str]
    crashed: bool

    @property
    def seconds(self) -> int:
        """Duración del hueco en segundos."""
        return int((self.end - self.start).total_seconds())


@dataclass
class DayKPIs:
    """Indicadores diarios (RF-04)."""

    day: date
    goal_seconds: int
    net_seconds: int
    awake_seconds: int
    tracked_seconds: int
    seconds_by_state: dict[str, int]
    deep_work_blocks: list[int]

    @property
    def efficiency(self) -> float:
        """Horas netas / horas despierto × 100."""
        return 100.0 * self.net_seconds / self.awake_seconds if self.awake_seconds else 0.0

    @property
    def goal_met(self) -> bool:
        """``True`` si se alcanzó la meta diaria."""
        return self.net_seconds >= self.goal_seconds

    @property
    def deep_work_avg_seconds(self) -> float:
        """Duración media de los bloques de concentración continua."""
        blocks = self.deep_work_blocks
        return sum(blocks) / len(blocks) if blocks else 0.0

    @property
    def deep_work_max_seconds(self) -> int:
        """Bloque de concentración más largo del día."""
        return max(self.deep_work_blocks, default=0)


class Database:
    """Manejador de la base de datos SQLite.

    Es seguro usar la misma instancia desde varios hilos: las operaciones se
    serializan con un candado interno.
    """

    def __init__(self, path: Optional[Path | str] = None) -> None:
        """Abre (o crea) la base de datos.

        Args:
            path: Ruta al archivo SQLite. ``":memory:"`` sirve para pruebas.
        """
        self.path = str(path) if path is not None else str(default_db_path())
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # ------------------------------------------------------------------ util
    def close(self) -> None:
        """Cierra la conexión."""
        with self._lock:
            self._conn.close()

    def _tx(self) -> sqlite3.Connection:
        """Devuelve la conexión para usarla como contexto transaccional."""
        return self._conn

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> LogEntry:
        return LogEntry(
            id=row["id"],
            state_code=row["state_code"],
            category=row["category"],
            start=from_ts(row["start_time"]),  # type: ignore[arg-type]
            end=from_ts(row["end_time"]),
            duration_seconds=row["duration_seconds"],
            notes=row["notes"],
        )

    def _insert(
        self,
        code: str,
        start: datetime,
        end: Optional[datetime],
        notes: Optional[str] = None,
    ) -> int:
        state = get_state(code)
        duration = int((end - start).total_seconds()) if end else None
        cur = self._conn.execute(
            "INSERT INTO state_logs (state_code, category, start_time, end_time,"
            " duration_seconds, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (code, state.category, to_ts(start), to_ts(end) if end else None, duration, notes),
        )
        return int(cur.lastrowid)  # type: ignore[arg-type]

    def _set_bounds(self, log_id: int, start: datetime, end: Optional[datetime]) -> None:
        duration = int((end - start).total_seconds()) if end else None
        self._conn.execute(
            "UPDATE state_logs SET start_time=?, end_time=?, duration_seconds=? WHERE id=?",
            (to_ts(start), to_ts(end) if end else None, duration, log_id),
        )

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str) -> Optional[str]:
        """Lee un valor de la tabla ``app_meta``."""
        with self._lock:
            row = self._conn.execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        """Escribe un valor en la tabla ``app_meta``."""
        with self._lock, self._tx():
            self._conn.execute(
                "INSERT INTO app_meta(key, value) VALUES(?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def heartbeat(self, at: Optional[datetime] = None) -> None:
        """Registra que la aplicación sigue viva (para detectar cierres bruscos)."""
        self.set_meta("last_heartbeat", to_ts(at or now()))

    def mark_clean_shutdown(self, at: Optional[datetime] = None) -> None:
        """Cierra el estado activo y registra un apagado ordenado."""
        at = at or now()
        active = self.get_active()
        self.stop_active(at)
        self.set_meta("last_shutdown", to_ts(at))
        self.set_meta("last_state", active.state_code if active else "")
        self.heartbeat(at)

    # ---------------------------------------------------------------- lectura
    def get_active(self) -> Optional[LogEntry]:
        """Devuelve el bloque activo, si existe."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM state_logs WHERE end_time IS NULL ORDER BY start_time DESC LIMIT 1"
            ).fetchone()
            return self._row_to_entry(row) if row else None

    def get_entry(self, log_id: int) -> Optional[LogEntry]:
        """Devuelve un bloque por id."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM state_logs WHERE id=?", (log_id,)).fetchone()
            return self._row_to_entry(row) if row else None

    def get_logs_between(self, start: datetime, end: datetime) -> list[LogEntry]:
        """Bloques que se solapan con ``[start, end)``, ordenados por inicio."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM state_logs WHERE start_time < ?"
                " AND (end_time IS NULL OR end_time > ?) ORDER BY start_time",
                (to_ts(end), to_ts(start)),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def iter_all_logs(self) -> Iterator[LogEntry]:
        """Itera sobre todos los bloques en orden cronológico."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM state_logs ORDER BY start_time").fetchall()
        for row in rows:
            yield self._row_to_entry(row)

    # -------------------------------------------------------------- escritura
    def _clear_range(self, start: datetime, end: datetime, resume_active: bool) -> None:
        """Libera ``[start, end)`` recortando, dividiendo o borrando bloques.

        Args:
            start: Inicio del rango a liberar.
            end: Fin del rango a liberar.
            resume_active: Si el bloque activo empieza antes de ``start``, al
                cerrarlo se crea un nuevo bloque activo del mismo estado desde
                ``end`` (inserción de un bloque pasado). Si es ``False`` el
                estado activo simplemente se cierra en ``start``.
        """
        rows = self._conn.execute(
            "SELECT * FROM state_logs WHERE start_time < ?"
            " AND (end_time IS NULL OR end_time > ?)",
            (to_ts(end), to_ts(start)),
        ).fetchall()
        for row in rows:
            entry = self._row_to_entry(row)
            if entry.is_active:
                if entry.start < start:
                    self._set_bounds(entry.id, entry.start, start)
                    if resume_active:
                        self._insert(entry.state_code, end, None, entry.notes)
                elif resume_active:
                    self._set_bounds(entry.id, end, None)
                else:
                    self._conn.execute("DELETE FROM state_logs WHERE id=?", (entry.id,))
                continue
            assert entry.end is not None
            if entry.start >= start and entry.end <= end:
                self._conn.execute("DELETE FROM state_logs WHERE id=?", (entry.id,))
            elif entry.start < start and entry.end > end:
                self._set_bounds(entry.id, entry.start, start)
                self._insert(entry.state_code, end, entry.end, entry.notes)
            elif entry.start < start:
                self._set_bounds(entry.id, entry.start, start)
            else:
                self._set_bounds(entry.id, end, entry.end)

    def start_state(
        self, code: str, at: Optional[datetime] = None, notes: Optional[str] = None
    ) -> LogEntry:
        """Cambia al estado ``code`` cerrando el anterior (RF-01).

        Con ``at`` en el pasado se corrige un cambio olvidado ("debí cambiar a
        Comida hace 20 minutos"): todo lo registrado desde ``at`` se reemplaza.

        Args:
            code: Código del nuevo estado.
            at: Momento del cambio; por defecto, ahora.
            notes: Nota opcional del nuevo bloque.

        Returns:
            El nuevo bloque activo.

        Raises:
            ValueError: Si ``at`` está en el futuro.
        """
        get_state(code)
        current = now()
        at = at or current
        if at > current:
            raise ValueError("El cambio de estado no puede estar en el futuro.")
        with self._lock, self._tx():
            self._clear_range(at, current + timedelta(seconds=1), resume_active=False)
            new_id = self._insert(code, at, None, notes)
        entry = self.get_entry(new_id)
        assert entry is not None
        return entry

    def stop_active(self, at: Optional[datetime] = None) -> Optional[LogEntry]:
        """Cierra el bloque activo en ``at`` (por defecto, ahora)."""
        at = at or now()
        with self._lock, self._tx():
            active = self.get_active()
            if active is None:
                return None
            end = max(at, active.start)
            self._set_bounds(active.id, active.start, end)
        return self.get_entry(active.id)

    def insert_block(
        self, code: str, start: datetime, end: datetime, notes: Optional[str] = None
    ) -> int:
        """Inserta un bloque manual cerrado, reemplazando lo que hubiera debajo.

        Args:
            code: Código del estado.
            start: Inicio del bloque.
            end: Fin del bloque (no puede ser futuro).
            notes: Nota opcional.

        Returns:
            El id del bloque insertado.

        Raises:
            ValueError: Si el intervalo es inválido.
        """
        get_state(code)
        if end <= start:
            raise ValueError("El fin debe ser posterior al inicio.")
        if end > now() + timedelta(seconds=1):
            raise ValueError("No se pueden registrar bloques en el futuro.")
        with self._lock, self._tx():
            self._clear_range(start, end, resume_active=True)
            return self._insert(code, start, end, notes)

    def update_block(
        self,
        log_id: int,
        code: str,
        start: datetime,
        end: Optional[datetime],
        notes: Optional[str] = None,
    ) -> int:
        """Edita un bloque existente manteniendo la no-superposición.

        Args:
            log_id: Bloque a editar.
            code: Nuevo estado.
            start: Nuevo inicio.
            end: Nuevo fin (``None`` solo si el bloque es el activo).
            notes: Nueva nota.

        Returns:
            El id resultante del bloque editado.
        """
        entry = self.get_entry(log_id)
        if entry is None:
            raise ValueError("El bloque no existe.")
        if end is None:
            if not entry.is_active:
                raise ValueError("Solo el bloque activo puede quedar sin fin.")
            with self._lock, self._tx():
                self._conn.execute("DELETE FROM state_logs WHERE id=?", (log_id,))
            return self.start_state(code, start, notes).id
        with self._lock, self._tx():
            self._conn.execute("DELETE FROM state_logs WHERE id=?", (log_id,))
            if entry.is_active:
                # El bloque activo pasa a ser un bloque cerrado: no se reanuda.
                self._clear_range(start, end, resume_active=False)
                return self._insert(code, start, end, notes)
        return self.insert_block(code, start, end, notes)

    def delete_block(self, log_id: int) -> None:
        """Elimina un bloque (el hueco queda como tiempo no registrado)."""
        with self._lock, self._tx():
            self._conn.execute("DELETE FROM state_logs WHERE id=?", (log_id,))

    # ---------------------------------------------------------- recuperación
    def detect_gap(self, at: Optional[datetime] = None) -> Optional[Gap]:
        """Detecta si la app estuvo cerrada más de :data:`GAP_THRESHOLD`.

        No modifica la base de datos; la UI decide cómo resolver el hueco con
        :meth:`resolve_gap`.

        Returns:
            El hueco detectado o ``None``.
        """
        at = at or now()
        active = self.get_active()
        heartbeat = from_ts(self.get_meta("last_heartbeat"))
        if active is not None:
            last_alive = max(heartbeat or active.start, active.start)
            if at - last_alive > GAP_THRESHOLD:
                return Gap(last_alive, at, active.state_code, crashed=True)
            return None
        shutdown = from_ts(self.get_meta("last_shutdown"))
        if shutdown and at - shutdown > GAP_THRESHOLD:
            return Gap(shutdown, at, self.get_meta("last_state") or None, crashed=False)
        return None

    def resolve_gap(self, gap: Gap, choice: Optional[str]) -> None:
        """Rellena el hueco en el que la app estuvo cerrada.

        Args:
            gap: Hueco devuelto por :meth:`detect_gap`.
            choice: Estado con el que rellenar el hueco (``SLEEP``,
                ``IDLE_LEISURE``, el estado previo para "continuar"…) o
                ``None`` para dejarlo sin registrar.
        """
        if gap.crashed and choice == gap.previous_code:
            return  # El bloque activo simplemente continúa.
        if gap.crashed:
            self.stop_active(gap.start)
        if choice:
            self.insert_block(choice, gap.start, gap.end)
            if choice == gap.previous_code and not gap.crashed:
                self.start_state(choice, gap.end)

    # ------------------------------------------------------------------ metas
    def get_goal(self, day: date) -> int:
        """Meta neta del día en segundos (la más reciente definida o 5 h)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT target_net_seconds FROM daily_goals WHERE date<=?"
                " ORDER BY date DESC LIMIT 1",
                (day.strftime(DATE_FORMAT),),
            ).fetchone()
            return int(row["target_net_seconds"]) if row else DEFAULT_GOAL_SECONDS

    def set_goal(self, day: date, seconds: int) -> None:
        """Define la meta neta a partir de ``day``."""
        with self._lock, self._tx():
            self._conn.execute(
                "INSERT INTO daily_goals(date, target_net_seconds) VALUES(?, ?)"
                " ON CONFLICT(date) DO UPDATE SET target_net_seconds=excluded.target_net_seconds",
                (day.strftime(DATE_FORMAT), int(seconds)),
            )

    def delete_goals_between(self, start: date, end: date) -> None:
        """Borra las metas definidas en ``[start, end]`` (usado por el roadmap)."""
        with self._lock, self._tx():
            self._conn.execute(
                "DELETE FROM daily_goals WHERE date BETWEEN ? AND ?",
                (start.strftime(DATE_FORMAT), end.strftime(DATE_FORMAT)),
            )

    # --------------------------------------------------------------- métricas
    def seconds_by_note(self, prefix: str, at: Optional[datetime] = None) -> dict[str, int]:
        """Segundos totales por nota, para notas que empiezan por ``prefix``.

        El bloque activo cuenta hasta ``at`` (por defecto, ahora).
        """
        at = at or now()
        with self._lock:
            rows = self._conn.execute(
                "SELECT notes, start_time, end_time, duration_seconds FROM state_logs"
                " WHERE notes LIKE ? ESCAPE '\\'",
                (prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",),
            ).fetchall()
        totals: dict[str, int] = {}
        for row in rows:
            seconds = row["duration_seconds"]
            if seconds is None:
                seconds = int((at - from_ts(row["start_time"])).total_seconds())  # type: ignore[operator]
            totals[row["notes"]] = totals.get(row["notes"], 0) + max(0, seconds)
        return totals

    def net_seconds_between(self, first: date, last: date, at: Optional[datetime] = None) -> int:
        """Segundos netos acumulados entre ``first`` y ``last`` (inclusive)."""
        start, _ = day_bounds(first)
        _, end = day_bounds(last)
        return sum(i.seconds for i in self.intervals_between(start, end, at) if i.state_code in NET_WORK_CODES)

    def intervals_between(
        self, start: datetime, end: datetime, at: Optional[datetime] = None
    ) -> list[Interval]:
        """Bloques recortados a ``[start, end)``; el activo se cuenta hasta ``at``."""
        at = at or now()
        result: list[Interval] = []
        for entry in self.get_logs_between(start, end):
            block_end = entry.end or at
            s, e = max(entry.start, start), min(block_end, end)
            if e > s:
                result.append(Interval(entry.state_code, s, e, entry.id))
        return result

    def day_intervals(self, day: date, at: Optional[datetime] = None) -> list[Interval]:
        """Bloques del día ``day`` recortados a 00:00–24:00."""
        return self.intervals_between(*day_bounds(day), at=at)

    def net_seconds(self, day: date, at: Optional[datetime] = None) -> int:
        """Segundos netos (``STUDY_DEV`` + ``THESIS``) del día."""
        return sum(i.seconds for i in self.day_intervals(day, at) if i.state_code in NET_WORK_CODES)

    def day_kpis(self, day: date, at: Optional[datetime] = None) -> DayKPIs:
        """Calcula los KPIs del día (RF-04).

        Un bloque de *Deep Work* es una secuencia continua de estados netos
        (``STUDY_DEV``/``THESIS``, pueden alternarse) que termina en cuanto se
        cambia a cualquier otro estado o hay un hueco sin registrar mayor a
        :data:`DEEP_WORK_JOIN_TOLERANCE`.
        """
        intervals = self.day_intervals(day, at)
        by_state: dict[str, int] = {}
        for i in intervals:
            by_state[i.state_code] = by_state.get(i.state_code, 0) + i.seconds
        tracked = sum(by_state.values())
        net = sum(v for k, v in by_state.items() if k in NET_WORK_CODES)
        awake = tracked - by_state.get("SLEEP", 0)

        blocks: list[int] = []
        streak = 0
        prev_end: Optional[datetime] = None
        for i in intervals:
            if i.state_code in NET_WORK_CODES:
                contiguous = prev_end is not None and i.start - prev_end <= DEEP_WORK_JOIN_TOLERANCE
                if streak and not contiguous:
                    blocks.append(streak)
                    streak = 0
                streak += i.seconds
            elif streak:
                blocks.append(streak)
                streak = 0
            prev_end = i.end
        if streak:
            blocks.append(streak)

        return DayKPIs(
            day=day,
            goal_seconds=self.get_goal(day),
            net_seconds=net,
            awake_seconds=awake,
            tracked_seconds=tracked,
            seconds_by_state=by_state,
            deep_work_blocks=blocks,
        )

    # ------------------------------------------------------- monitor ventanas
    def add_window_activity(self, day: date, classification: str, keyword: str, seconds: int) -> None:
        """Acumula segundos del monitor de ventanas activas (Fase 2)."""
        with self._lock, self._tx():
            self._conn.execute(
                "INSERT INTO window_activity(date, classification, keyword, seconds)"
                " VALUES(?, ?, ?, ?) ON CONFLICT(date, classification, keyword)"
                " DO UPDATE SET seconds = seconds + excluded.seconds",
                (day.strftime(DATE_FORMAT), classification, keyword, int(seconds)),
            )

    def window_activity(self, day: date) -> list[tuple[str, str, int]]:
        """Resumen ``(clasificación, palabra clave, segundos)`` de un día."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT classification, keyword, seconds FROM window_activity"
                " WHERE date=? ORDER BY seconds DESC",
                (day.strftime(DATE_FORMAT),),
            ).fetchall()
            return [(r["classification"], r["keyword"], int(r["seconds"])) for r in rows]
