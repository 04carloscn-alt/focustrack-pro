"""FocusTrack Pro: widget flotante de estados tipo Call Center (RF-02).

Ejecuta ``python main.py``. La ventana queda siempre visible en la esquina
superior derecha; el botón ▾/▴ alterna entre modo compacto y expandido.
"""

from __future__ import annotations

import sys
import tkinter as tk
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox
from typing import Callable, Optional

try:
    import customtkinter as ctk
except ImportError:  # Python sin las dependencias (p. ej. doble clic con el Python del sistema)
    _root = tk.Tk()
    _root.withdraw()
    messagebox.showerror(
        "FocusTrack Pro",
        "Faltan las dependencias (customtkinter, matplotlib) en este Python:\n"
        f"{sys.executable}\n\n"
        "Abre la app con FocusTrack.bat (Windows) o focustrack.sh (Linux),\n"
        "o instala las dependencias con:  pip install -r requirements.txt",
    )
    raise SystemExit(1)

import roadmap as roadmap_mod
from activity_monitor import DISTRACTION, PRODUCTIVE, ActivityMonitor
from database import Database, Gap, LogEntry, day_bounds, now
from states import (CATEGORY_LABELS, NET_WORK_CODES, OFFLINE_COLOR, STATES, State,
                    get_state)

APP_TITLE = "FocusTrack Pro"
TICK_MS = 1000
HEARTBEAT_EVERY_TICKS = 30
NET_RESYNC_EVERY_TICKS = 300
SCREEN_MARGIN = 16
MONO_FAMILY = "Consolas" if sys.platform.startswith("win") else "DejaVu Sans Mono"
DARK_TEXT = "#111111"
MUTED_TEXT = "#9A9A9A"


# ------------------------------------------------------------------ helpers
def format_hms(seconds: float) -> str:
    """Formatea segundos como ``HH:MM:SS``."""
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def darken(hex_color: str, factor: float = 0.8) -> str:
    """Oscurece un color hexadecimal (para el *hover* de los botones)."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(int(r * factor), int(g * factor), int(b * factor))


def parse_time(text: str, day: date) -> datetime:
    """Convierte ``HH:MM`` o ``HH:MM:SS`` en un ``datetime`` del día ``day``.

    Raises:
        ValueError: Si el texto no tiene un formato válido.
    """
    text = text.strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(text, fmt).time()
            return datetime.combine(day, parsed)
        except ValueError:
            continue
    raise ValueError(f"Hora inválida: '{text}' (usa HH:MM)")


def make_modal(window: ctk.CTkToplevel, parent: tk.Misc) -> None:
    """Deja un diálogo encima del widget (que es *always-on-top*) y modal."""
    window.transient(parent.winfo_toplevel())
    window.attributes("-topmost", True)
    window.after(150, lambda: (window.lift(), window.focus_force(), window.grab_set()))


def bring_to_front(window: tk.Misc) -> None:
    """Trae una ventana al frente aunque el SO bloquee el robo de foco."""
    window.attributes("-topmost", True)
    window.lift()
    window.after(400, lambda: window.attributes("-topmost", False))


def state_option_values() -> list[str]:
    """Etiquetas para los menús desplegables de estado."""
    return [f"{s.label} ({s.code})" for s in STATES]


def code_from_option(value: str) -> str:
    """Extrae el código de una etiqueta de :func:`state_option_values`."""
    return value.rsplit("(", 1)[1].rstrip(")")


def option_from_code(code: str) -> str:
    """Etiqueta de menú desplegable para ``code``."""
    state = get_state(code)
    return f"{state.label} ({state.code})"


# ------------------------------------------------------------------ dialogs
class GapDialog(ctk.CTkToplevel):
    """Pregunta qué se hizo mientras la app estuvo cerrada (RF-03)."""

    def __init__(self, master: "FocusTrackApp", gap: Gap, on_done: Callable[[Optional[str]], None]) -> None:
        """Construye el diálogo.

        Args:
            master: Ventana principal.
            gap: Hueco detectado.
            on_done: Callback con el estado elegido o ``None``.
        """
        super().__init__(master)
        self.title("¿Qué pasó mientras estuvo cerrado?")
        self.resizable(False, False)
        self._on_done = on_done
        hours, minutes = divmod(gap.seconds // 60, 60)
        reason = "se cerró inesperadamente" if gap.crashed else "estuvo cerrada"
        ctk.CTkLabel(
            self,
            text=(f"La aplicación {reason} desde\n{gap.start:%d/%m %H:%M} hasta {gap.end:%d/%m %H:%M}"
                  f"  ({hours} h {minutes:02d} min).\n\n¿Cómo registro ese tiempo?"),
            justify="left",
        ).pack(padx=20, pady=(18, 10), anchor="w")
        options: list[tuple[str, Optional[str], str]] = [
            ("Dormir", "SLEEP", get_state("SLEEP").color),
            ("Ocio / Tiempo muerto", "IDLE_LEISURE", get_state("IDLE_LEISURE").color),
        ]
        if gap.previous_code and gap.previous_code not in ("SLEEP", "IDLE_LEISURE"):
            prev = get_state(gap.previous_code)
            options.append((f"Seguí en: {prev.label}", prev.code, prev.color))
        for text, code, color in options:
            ctk.CTkButton(self, text=text, fg_color=color, hover_color=darken(color),
                          text_color=DARK_TEXT, command=lambda c=code: self._finish(c)
                          ).pack(fill="x", padx=20, pady=4)
        ctk.CTkButton(self, text="No registrar (dejar vacío)", fg_color="transparent",
                      border_width=1, command=lambda: self._finish(None)
                      ).pack(fill="x", padx=20, pady=(4, 18))
        self.protocol("WM_DELETE_WINDOW", lambda: self._finish(None))
        make_modal(self, master)

    def _finish(self, code: Optional[str]) -> None:
        self.grab_release()
        self.destroy()
        self._on_done(code)


class RetroSwitchDialog(ctk.CTkToplevel):
    """"Olvidé cambiar de estado hace N minutos" (RF-03, edición manual)."""

    def __init__(self, master: "FocusTrackApp") -> None:
        """Construye el diálogo de cambio retroactivo."""
        super().__init__(master)
        self.app = master
        self.title("Corregir cambio olvidado")
        self.resizable(False, False)
        ctk.CTkLabel(self, text="Debí cambiar a:").grid(row=0, column=0, padx=16, pady=(16, 6), sticky="w")
        self.state_menu = ctk.CTkOptionMenu(self, values=state_option_values(), width=230)
        self.state_menu.grid(row=0, column=1, padx=16, pady=(16, 6))
        ctk.CTkLabel(self, text="Hace (minutos) o a las HH:MM:").grid(row=1, column=0, padx=16, pady=6, sticky="w")
        self.when_entry = ctk.CTkEntry(self, placeholder_text="20  ó  14:35", width=230)
        self.when_entry.grid(row=1, column=1, padx=16, pady=6)
        ctk.CTkLabel(self, text="Nota (opcional):").grid(row=2, column=0, padx=16, pady=6, sticky="w")
        self.note_entry = ctk.CTkEntry(self, width=230)
        self.note_entry.grid(row=2, column=1, padx=16, pady=6)
        ctk.CTkLabel(self, text="Todo lo registrado desde ese momento se reemplaza.",
                     text_color=MUTED_TEXT, font=ctk.CTkFont(size=11)
                     ).grid(row=3, column=0, columnspan=2, padx=16, sticky="w")
        ctk.CTkButton(self, text="Aplicar", command=self._apply).grid(
            row=4, column=0, columnspan=2, padx=16, pady=16, sticky="ew")
        self.bind("<Return>", lambda _e: self._apply())
        make_modal(self, master)

    def _apply(self) -> None:
        raw = self.when_entry.get().strip()
        try:
            if ":" in raw:
                at = parse_time(raw, date.today())
            else:
                at = now() - timedelta(minutes=float(raw))
            code = code_from_option(self.state_menu.get())
            self.app.db.start_state(code, at, self.note_entry.get().strip() or None)
        except ValueError as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        self.grab_release()
        self.destroy()
        self.app.refresh_all()


class BlockDialog(ctk.CTkToplevel):
    """Formulario para insertar o editar un bloque de tiempo."""

    def __init__(self, master: tk.Misc, app: "FocusTrackApp", day: date,
                 entry: Optional[LogEntry] = None, on_saved: Optional[Callable[[], None]] = None) -> None:
        """Construye el formulario.

        Args:
            master: Ventana padre.
            app: Aplicación principal (para acceder a la base de datos).
            day: Día al que pertenece el bloque.
            entry: Bloque a editar; ``None`` para insertar uno nuevo.
            on_saved: Callback tras guardar.
        """
        super().__init__(master)
        self.app, self.entry, self.on_saved = app, entry, on_saved
        self.title("Editar bloque" if entry else "Insertar bloque")
        self.resizable(False, False)
        rows = [("Estado", None), ("Fecha (YYYY-MM-DD)", None), ("Inicio (HH:MM)", None),
                ("Fin (HH:MM) — vacío = activo hasta ahora", None), ("Nota", None)]
        for i, (label, _) in enumerate(rows):
            ctk.CTkLabel(self, text=label).grid(row=i, column=0, padx=16, pady=6, sticky="w")
        self.state_menu = ctk.CTkOptionMenu(self, values=state_option_values(), width=220)
        self.date_entry = ctk.CTkEntry(self, width=220)
        self.start_entry = ctk.CTkEntry(self, width=220)
        self.end_entry = ctk.CTkEntry(self, width=220)
        self.note_entry = ctk.CTkEntry(self, width=220)
        for i, widget in enumerate((self.state_menu, self.date_entry, self.start_entry,
                                    self.end_entry, self.note_entry)):
            widget.grid(row=i, column=1, padx=16, pady=6)
        if entry:
            self.state_menu.set(option_from_code(entry.state_code))
            self.date_entry.insert(0, entry.start.date().isoformat())
            self.start_entry.insert(0, entry.start.strftime("%H:%M:%S"))
            if entry.end:
                self.end_entry.insert(0, entry.end.strftime("%H:%M:%S"))
            self.note_entry.insert(0, entry.notes or "")
        else:
            self.date_entry.insert(0, day.isoformat())
        ctk.CTkLabel(self, text="Si el fin es anterior al inicio, se asume el día siguiente.\n"
                                "Los bloques que se solapen se recortan automáticamente.",
                     text_color=MUTED_TEXT, font=ctk.CTkFont(size=11), justify="left"
                     ).grid(row=5, column=0, columnspan=2, padx=16, sticky="w")
        ctk.CTkButton(self, text="Guardar", command=self._save).grid(
            row=6, column=0, columnspan=2, padx=16, pady=16, sticky="ew")
        self.bind("<Return>", lambda _e: self._save())
        make_modal(self, master)

    def _save(self) -> None:
        db = self.app.db
        try:
            day = date.fromisoformat(self.date_entry.get().strip())
            start = parse_time(self.start_entry.get(), day)
            end_text = self.end_entry.get().strip()
            end: Optional[datetime] = None
            if end_text:
                end = parse_time(end_text, day)
                if end <= start:
                    end += timedelta(days=1)
            code = code_from_option(self.state_menu.get())
            note = self.note_entry.get().strip() or None
            if self.entry is None:
                if end is None:
                    db.start_state(code, start, note)
                else:
                    db.insert_block(code, start, end, note)
            else:
                if end is None and not self.entry.is_active:
                    raise ValueError("Indica la hora de fin (solo el bloque activo puede quedar abierto).")
                db.update_block(self.entry.id, code, start, end, note)
        except ValueError as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        self.grab_release()
        self.destroy()
        self.app.refresh_all()
        if self.on_saved:
            self.on_saved()


class DayNavigator(ctk.CTkFrame):
    """Barra ◀ fecha ▶ reutilizada por las ventanas de registros y dashboard."""

    def __init__(self, master: tk.Misc, on_change: Callable[[date], None]) -> None:
        """Construye la barra de navegación."""
        super().__init__(master, fg_color="transparent")
        self.day = date.today()
        self._on_change = on_change
        ctk.CTkButton(self, text="◀", width=32, command=lambda: self.shift(-1)).pack(side="left")
        self.label = ctk.CTkLabel(self, width=150, font=ctk.CTkFont(weight="bold"))
        self.label.pack(side="left", padx=6)
        ctk.CTkButton(self, text="▶", width=32, command=lambda: self.shift(1)).pack(side="left")
        ctk.CTkButton(self, text="Hoy", width=48, command=self.today).pack(side="left", padx=(6, 0))
        self._update_label()

    def _update_label(self) -> None:
        weekday = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")[self.day.weekday()]
        self.label.configure(text=f"{weekday} {self.day:%d/%m/%Y}")

    def shift(self, days: int) -> None:
        """Mueve la fecha ``days`` días (sin pasar de hoy)."""
        self.day = min(self.day + timedelta(days=days), date.today())
        self._update_label()
        self._on_change(self.day)

    def today(self) -> None:
        """Vuelve al día actual."""
        self.day = date.today()
        self._update_label()
        self._on_change(self.day)


class LogsWindow(ctk.CTkToplevel):
    """Lista editable de los bloques de un día."""

    def __init__(self, app: "FocusTrackApp") -> None:
        """Construye la ventana de registros."""
        super().__init__(app)
        self.app = app
        self.title("Registros del día")
        self.geometry("620x520")
        self.attributes("-topmost", True)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(12, 6))
        self.nav = DayNavigator(top, lambda _d: self.reload())
        self.nav.pack(side="left")
        ctk.CTkButton(top, text="+ Insertar bloque", width=130,
                      command=lambda: BlockDialog(self, self.app, self.nav.day, on_saved=self.reload)
                      ).pack(side="right")
        self.listing = ctk.CTkScrollableFrame(self)
        self.listing.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.reload()

    def reload(self) -> None:
        """Vuelve a dibujar la lista de bloques."""
        for child in self.listing.winfo_children():
            child.destroy()
        start, end = day_bounds(self.nav.day)
        entries = self.app.db.get_logs_between(start, end)
        if not entries:
            ctk.CTkLabel(self.listing, text="Sin registros este día.", text_color=MUTED_TEXT).pack(pady=20)
        current = now()
        for entry in entries:
            state = get_state(entry.state_code)
            row = ctk.CTkFrame(self.listing)
            row.pack(fill="x", pady=3)
            ctk.CTkFrame(row, width=8, height=34, fg_color=state.color, corner_radius=3).pack(side="left", padx=(6, 8), pady=4)
            span_end = entry.end.strftime("%H:%M") if entry.end else "en curso"
            seconds = ((entry.end or current) - entry.start).total_seconds()
            text = f"{entry.start:%H:%M} – {span_end}   {state.label}   ({format_hms(seconds)})"
            if entry.start.date() != self.nav.day:
                text = f"{entry.start:%d/%m} " + text
            if entry.notes:
                text += f"\n{entry.notes}"
            ctk.CTkLabel(row, text=text, justify="left", anchor="w").pack(side="left", fill="x", expand=True)
            ctk.CTkButton(row, text="Borrar", width=60, fg_color="transparent", border_width=1,
                          command=lambda e=entry: self._delete(e)).pack(side="right", padx=4)
            ctk.CTkButton(row, text="Editar", width=60,
                          command=lambda e=entry: BlockDialog(self, self.app, self.nav.day, e, self.reload)
                          ).pack(side="right", padx=4)

    def _delete(self, entry: LogEntry) -> None:
        state = get_state(entry.state_code)
        if messagebox.askyesno(APP_TITLE, f"¿Borrar el bloque '{state.label}' de las {entry.start:%H:%M}?", parent=self):
            self.app.db.delete_block(entry.id)
            self.app.refresh_all()
            self.reload()


class DashboardWindow(ctk.CTkToplevel):
    """Timeline, KPIs y exportación CSV (RF-04)."""

    def __init__(self, app: "FocusTrackApp") -> None:
        """Construye el dashboard (importa Matplotlib solo al abrirlo)."""
        super().__init__(app)
        import analytics
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        from matplotlib.figure import Figure

        self.app, self.analytics = app, analytics
        self.title("FocusTrack Pro · Dashboard")
        scale = ctk.ScalingTracker.get_window_scaling(self)
        width = min(int(1180 * scale), self.winfo_screenwidth() - 40)
        height = min(int(860 * scale), self.winfo_screenheight() - 90)
        tk.Toplevel.geometry(self, f"{width}x{height}+20+10")
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(12, 4))
        self.nav = DayNavigator(top, lambda _d: self.reload())
        self.nav.pack(side="left")
        # A la izquierda: la esquina derecha la ocupa el widget flotante.
        ctk.CTkButton(top, text="Actualizar", width=100, command=self.reload).pack(side="left", padx=(24, 0))
        ctk.CTkButton(top, text="Guardar PNG", width=110, command=self._save_png).pack(side="left", padx=6)
        ctk.CTkButton(top, text="Exportar CSV", width=120, command=app.export_csv).pack(side="left")

        self.kpi_frame = ctk.CTkFrame(self)
        self.kpi_frame.pack(fill="x", padx=12, pady=6)
        self.figure = Figure(figsize=(11, 7.5), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.reload()
        bring_to_front(self)

    def reload(self) -> None:
        """Recalcula KPIs y redibuja las gráficas."""
        db, day = self.app.db, self.nav.day
        for child in self.kpi_frame.winfo_children():
            child.destroy()
        lines = self.analytics.kpi_lines(db.day_kpis(day), self.analytics.weekly_summary(db, day))
        activity = db.window_activity(day)
        if activity:
            prod = sum(s for c, _k, s in activity if c == PRODUCTIVE)
            dist = sum(s for c, _k, s in activity if c == DISTRACTION)
            lines.append(("Ventanas (monitor)", f"productivo {format_hms(prod)} · distracción {format_hms(dist)}"))
        for i, (label, value) in enumerate(lines):
            col = (i % 2) * 2
            ctk.CTkLabel(self.kpi_frame, text=label, text_color=MUTED_TEXT).grid(
                row=i // 2, column=col, padx=(12, 6), pady=2, sticky="w")
            ctk.CTkLabel(self.kpi_frame, text=value, font=ctk.CTkFont(weight="bold")).grid(
                row=i // 2, column=col + 1, padx=(0, 24), pady=2, sticky="w")
        self.analytics.build_dashboard_figure(db, day, self.figure)
        self.canvas.draw_idle()

    def _save_png(self) -> None:
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".png",
                                            initialfile=f"focustrack_{self.nav.day}.png",
                                            filetypes=[("PNG", "*.png")])
        if path:
            self.figure.savefig(path, facecolor=self.analytics.BG)


# --------------------------------------------------------------- main app
class FocusTrackApp(ctk.CTk):
    """Widget flotante principal."""

    def __init__(self, db: Optional[Database] = None) -> None:
        """Construye la ventana, recupera el estado y arranca el reloj.

        Args:
            db: Base de datos a usar (por defecto ``timetracker.db``).
        """
        super().__init__()
        self.db = db or Database()
        self.monitor = ActivityMonitor(self.db)
        self.active: Optional[LogEntry] = None
        self.expanded = True
        self._tick_count = 0
        self._today = date.today()
        self._net_cache = 0
        self._net_cache_at = now()
        self._goal_seconds = self.db.get_goal(self._today)
        self._last_texts: dict[str, str] = {}
        self._dashboard: Optional[DashboardWindow] = None
        self._logs: Optional[LogsWindow] = None
        self._anchor: tuple[int, int] = (0, 0)
        self._roadmap_win: Optional[ctk.CTkToplevel] = None
        self._roadmap_mtime = -1.0
        self._roadmap: Optional[roadmap_mod.Roadmap] = None

        self.title(APP_TITLE)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build_ui()
        self.refresh_all()
        self._place_window(initial=True)

        gap = self.db.detect_gap()
        if gap is not None:
            self.after(300, lambda: GapDialog(self, gap, lambda c: self._resolve_gap(gap, c)))
        else:
            self.db.heartbeat()
        if self.db.get_meta("monitor_enabled") == "1" and self.monitor.available:
            self.monitor_switch.select()
            self.monitor.start()
        self.after(TICK_MS, self._tick)

    # ----------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        mono_big = ctk.CTkFont(family=MONO_FAMILY, size=30, weight="bold")
        mono_small = ctk.CTkFont(family=MONO_FAMILY, size=14)

        self.header = ctk.CTkFrame(self, corner_radius=0, fg_color=OFFLINE_COLOR)
        self.header.pack(fill="x")
        self.state_label = ctk.CTkLabel(self.header, text="SIN ESTADO", text_color=DARK_TEXT,
                                        font=ctk.CTkFont(size=14, weight="bold"))
        self.state_label.pack(side="left", padx=12, pady=6)
        self.toggle_btn = ctk.CTkButton(self.header, text="▴", width=28, height=24, fg_color="transparent",
                                        text_color=DARK_TEXT, hover_color=darken(OFFLINE_COLOR),
                                        command=self.toggle_mode)
        self.toggle_btn.pack(side="right", padx=6)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="x", padx=12, pady=(8, 4))
        self.session_label = ctk.CTkLabel(body, text="00:00:00", font=mono_big)
        self.session_label.pack(anchor="w")
        net_row = ctk.CTkFrame(body, fg_color="transparent")
        net_row.pack(fill="x", pady=(2, 0))
        ctk.CTkLabel(net_row, text="Neto hoy", text_color=MUTED_TEXT).pack(side="left")
        self.net_label = ctk.CTkLabel(net_row, text="00:00:00", font=mono_small)
        self.net_label.pack(side="left", padx=8)
        self.goal_label = ctk.CTkLabel(net_row, text="", text_color=MUTED_TEXT)
        self.goal_label.pack(side="right")
        self.progress = ctk.CTkProgressBar(body, height=10, progress_color=get_state("STUDY_DEV").color)
        self.progress.pack(fill="x", pady=(4, 2))
        self.roadmap_label = ctk.CTkLabel(body, text="", text_color=MUTED_TEXT, anchor="w", justify="left",
                                          font=ctk.CTkFont(size=11), cursor="hand2", wraplength=270)
        self.roadmap_label.pack(fill="x", pady=(0, 4))
        self.roadmap_label.bind("<Button-1>", lambda _e: self.open_roadmap())

        # --- sección expandida -------------------------------------------
        self.expanded_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.expanded_frame.pack(fill="x", padx=12, pady=(0, 10))
        self.state_buttons: dict[str, ctk.CTkButton] = {}
        row = 0
        for category, label in CATEGORY_LABELS.items():
            members = [s for s in STATES if s.category == category]
            ctk.CTkLabel(self.expanded_frame, text=label.upper(), text_color=MUTED_TEXT,
                         font=ctk.CTkFont(size=10, weight="bold")
                         ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 0))
            row += 1
            for i, state in enumerate(members):
                btn = ctk.CTkButton(self.expanded_frame, text=state.label, width=130, height=30,
                                    fg_color=state.color, hover_color=darken(state.color),
                                    text_color=DARK_TEXT, border_color="#FFFFFF",
                                    font=ctk.CTkFont(weight="bold"),
                                    command=lambda c=state.code: self.switch_state(c))
                btn.grid(row=row + i // 2, column=i % 2, padx=3, pady=3, sticky="ew")
                self.state_buttons[state.code] = btn
            row += (len(members) + 1) // 2
        self.expanded_frame.grid_columnconfigure((0, 1), weight=1)

        self.note_entry = ctk.CTkEntry(self.expanded_frame, placeholder_text="Nota para el próximo bloque (opcional)")
        self.note_entry.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 4))
        row += 1
        tools = [("Corregir…", lambda: RetroSwitchDialog(self)), ("Registros", self.open_logs),
                 ("Dashboard", self.open_dashboard), ("Roadmap", self.open_roadmap),
                 ("Meta…", self.ask_goal), ("Exportar CSV", self.export_csv),
                 ("Detener", self.go_offline)]
        for i, (text, command) in enumerate(tools):
            ctk.CTkButton(self.expanded_frame, text=text, height=26, fg_color="#3A3A3A",
                          hover_color="#4A4A4A", command=command
                          ).grid(row=row + i // 2, column=i % 2, padx=3, pady=2, sticky="ew")
        row += (len(tools) + 1) // 2
        self.monitor_switch = ctk.CTkSwitch(self.expanded_frame, text="Monitor de ventanas",
                                            command=self._toggle_monitor)
        self.monitor_switch.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        if not self.monitor.available:
            self.monitor_switch.configure(state="disabled", text="Monitor de ventanas (no disponible)")
        row += 1
        self.monitor_label = ctk.CTkLabel(self.expanded_frame, text="", text_color=MUTED_TEXT,
                                          font=ctk.CTkFont(size=11))
        self.monitor_label.grid(row=row, column=0, columnspan=2, sticky="w")

    def _place_window(self, initial: bool = False) -> None:
        """Ajusta el tamaño al contenido manteniendo el borde derecho fijo."""
        self.update_idletasks()
        width, height = self.winfo_reqwidth(), self.winfo_reqheight()
        if initial:
            self._anchor = (self.winfo_screenwidth() - SCREEN_MARGIN, SCREEN_MARGIN + 24)
        elif self.winfo_ismapped():
            self._anchor = (self.winfo_x() + self.winfo_width(), self.winfo_y())
        right, top = self._anchor
        tk.Tk.geometry(self, f"{width}x{height}+{max(0, right - width)}+{top}")

    def toggle_mode(self) -> None:
        """Alterna entre modo compacto y expandido (RF-02)."""
        self.expanded = not self.expanded
        if self.expanded:
            self.expanded_frame.pack(fill="x", padx=12, pady=(0, 10))
        else:
            self.expanded_frame.pack_forget()
        self.toggle_btn.configure(text="▴" if self.expanded else "▾")
        self._place_window()

    # ------------------------------------------------------------ acciones
    def switch_state(self, code: str) -> None:
        """Cambia al estado ``code`` (un clic, RF-01)."""
        if self.active and self.active.state_code == code:
            return
        note = self.note_entry.get().strip() or None
        if note is None:
            # Meta del roadmap vinculada a este estado (▶ en la ventana Roadmap).
            roadmap = self._load_roadmap()
            task = roadmap_mod.resolve_focus(roadmap, self.db, code) if roadmap else None
            note = task.note if task else None
        self.db.start_state(code, notes=note)
        self.note_entry.delete(0, "end")
        self.focus()
        self.refresh_all()

    def go_offline(self) -> None:
        """Cierra el estado activo sin abrir otro."""
        self.db.stop_active()
        self.refresh_all()

    def ask_goal(self) -> None:
        """Pide la meta diaria en horas."""
        dialog = ctk.CTkInputDialog(title="Meta diaria",
                                    text=f"Horas netas por día (actual: {self._goal_seconds / 3600:.2f}):")
        dialog.attributes("-topmost", True)
        value = dialog.get_input()
        if not value:
            return
        try:
            hours = float(value.replace(",", "."))
            if not 0 < hours <= 24:
                raise ValueError
        except ValueError:
            messagebox.showerror(APP_TITLE, "Introduce un número de horas entre 0 y 24.", parent=self)
            return
        self.db.set_goal(date.today(), round(hours * 3600))
        self.refresh_all()

    def export_csv(self) -> None:
        """Exporta todos los bloques a un archivo CSV."""
        import analytics

        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv",
                                            initialfile=f"focustrack_{date.today()}.csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            rows = analytics.export_csv(self.db, path)
            messagebox.showinfo(APP_TITLE, f"{rows} bloques exportados a\n{path}", parent=self)

    def open_logs(self) -> None:
        """Abre (o trae al frente) la ventana de registros."""
        if self._logs is None or not self._logs.winfo_exists():
            self._logs = LogsWindow(self)
        else:
            self._logs.reload()
            self._logs.lift()

    def open_dashboard(self) -> None:
        """Abre (o trae al frente) el dashboard."""
        if self._dashboard is None or not self._dashboard.winfo_exists():
            self._dashboard = DashboardWindow(self)
        else:
            self._dashboard.reload()
            bring_to_front(self._dashboard)

    def open_roadmap(self) -> None:
        """Abre (o trae al frente) el checklist del roadmap."""
        if self._roadmap_win is None or not self._roadmap_win.winfo_exists():
            from roadmap_ui import RoadmapWindow

            self._roadmap_win = RoadmapWindow(self)
        else:
            bring_to_front(self._roadmap_win)

    def _load_roadmap(self) -> Optional[roadmap_mod.Roadmap]:
        """Devuelve el roadmap, releyéndolo y sincronizando metas si cambió en disco."""
        path = roadmap_mod.default_roadmap_path()
        mtime = path.stat().st_mtime if path.exists() else 0.0
        if mtime != self._roadmap_mtime:
            self._roadmap_mtime = mtime
            try:
                self._roadmap = roadmap_mod.load_roadmap(path)
            except (OSError, ValueError):
                self._roadmap = None
            if self._roadmap is not None:
                roadmap_mod.sync_goals(self._roadmap, self.db)
        return self._roadmap

    def _refresh_roadmap(self) -> None:
        """Actualiza la línea del roadmap y las marcas 🎯 de los estados con meta vinculada."""
        roadmap = self._load_roadmap()
        linked: set[str] = set()
        if roadmap is not None:
            linked = {c for c in self.state_buttons if roadmap_mod.resolve_focus(roadmap, self.db, c)}
        for code, button in self.state_buttons.items():
            label = get_state(code).label
            button.configure(text=f"{label} 🎯" if code in linked else label)

        def short(text: str, limit: int = 40) -> str:
            return text if len(text) <= limit else text[:limit - 1] + "…"

        active_task = None
        if self.active and self.active.notes and self.active.notes.startswith(roadmap_mod.TASK_NOTE_PREFIX):
            active_task = self.active.notes[len(roadmap_mod.TASK_NOTE_PREFIX):]
        week = roadmap.week_for(self._today) if roadmap else None
        if week is None:
            text = "Roadmap: abre 'Roadmap' para definir tus objetivos" if roadmap is None else ""
        elif week.is_rest:
            text = f"🎄 {week.title} · sin meta, descansa"
        else:
            pending = next((t.title for t in week.tasks if not t.done), None)
            short_title = week.title.split(":", 1)[0]
            text = f"{short_title} · {week.done_count}/{len(week.tasks)} tareas ✓"
            if pending and not active_task:
                text += f"\n→ {short(pending)}"
        if active_task:
            text = f"{text}\n🎯 {short(active_task)}".strip()
        if text:
            self.roadmap_label.configure(text=text)
            if not self.roadmap_label.winfo_manager():
                self.roadmap_label.pack(fill="x", pady=(0, 4))
        elif self.roadmap_label.winfo_manager():
            self.roadmap_label.pack_forget()

    def _toggle_monitor(self) -> None:
        if self.monitor_switch.get():
            self.monitor.start()
            self.db.set_meta("monitor_enabled", "1")
        else:
            self.monitor.stop()
            self.monitor_label.configure(text="")
            self.db.set_meta("monitor_enabled", "0")
        self._place_window()

    def _resolve_gap(self, gap: Gap, choice: Optional[str]) -> None:
        self.db.resolve_gap(gap, choice)
        self.db.heartbeat()
        self.refresh_all()

    # ------------------------------------------------------- actualización
    def refresh_all(self) -> None:
        """Relee el estado activo y el acumulado neto desde la base de datos."""
        self.active = self.db.get_active()
        self._today = date.today()
        self._net_cache_at = now()
        self._net_cache = self.db.net_seconds(self._today, self._net_cache_at)
        self._refresh_roadmap()
        self._goal_seconds = self.db.get_goal(self._today)
        state: Optional[State] = get_state(self.active.state_code) if self.active else None
        color = state.color if state else OFFLINE_COLOR
        self.header.configure(fg_color=color)
        self.toggle_btn.configure(hover_color=darken(color))
        self.state_label.configure(text=state.description.upper() if state else "SIN ESTADO",
                                   text_color=DARK_TEXT if state else "#DDDDDD")
        for code, button in self.state_buttons.items():
            button.configure(border_width=3 if state and code == state.code else 0)
        self._last_texts.clear()
        self._render_counters()

    def _set_text(self, widget: ctk.CTkLabel, key: str, text: str) -> None:
        """Solo reconfigura un label si su texto cambió (ahorra CPU)."""
        if self._last_texts.get(key) != text:
            self._last_texts[key] = text
            widget.configure(text=text)

    def _render_counters(self) -> None:
        current = now()
        session = (current - self.active.start).total_seconds() if self.active else 0
        net = self._net_cache
        if self.active and self.active.state_code in NET_WORK_CODES:
            net += (current - self._net_cache_at).total_seconds()
        self._set_text(self.session_label, "session", format_hms(session))
        self._set_text(self.net_label, "net", format_hms(net))
        ratio = min(1.0, net / self._goal_seconds) if self._goal_seconds else 0.0
        key = f"{ratio:.3f}"
        if self._last_texts.get("progress") != key:
            self._last_texts["progress"] = key
            self.progress.set(ratio)
            goal_text = f"meta {self._goal_seconds / 3600:g} h"
            if not self._goal_seconds:
                goal_text = "descanso · sin meta"
            elif ratio >= 1:
                goal_text = f"✓ {goal_text}"
            self.goal_label.configure(text=goal_text)
        if self.monitor.running:
            classification, keyword = self.monitor.current
            labels = {PRODUCTIVE: "productivo", DISTRACTION: "distracción"}
            text = f"Ventana activa: {labels.get(classification, 'neutral')}"
            if keyword != "-":
                text += f" · {keyword}"
            self._set_text(self.monitor_label, "monitor", text)

    def _tick(self) -> None:
        self._tick_count += 1
        if date.today() != self._today or self._tick_count % NET_RESYNC_EVERY_TICKS == 0:
            self.refresh_all()
        else:
            self._render_counters()
        if self._tick_count % HEARTBEAT_EVERY_TICKS == 0:
            self.db.heartbeat()
        self.after(TICK_MS, self._tick)

    def on_close(self) -> None:
        """Cierre ordenado: detiene el monitor y cierra el estado activo."""
        self.monitor.stop()
        self.db.mark_clean_shutdown()
        self.db.close()
        self.destroy()


def main() -> None:
    """Punto de entrada."""
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    app = FocusTrackApp()
    app.mainloop()


if __name__ == "__main__":
    main()
