"""Ventana del roadmap: checklist editable cruzado con el tiempo registrado."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from tkinter import messagebox
from typing import TYPE_CHECKING, Optional

import customtkinter as ctk

from roadmap import (TASK_NOTE_PREFIX, Roadmap, Task, Week, ensure_roadmap, is_focused,
                     load_roadmap, set_focus, set_task_done)
from states import get_state

if TYPE_CHECKING:
    from main import FocusTrackApp

MUTED = "#9A9A9A"
STATUS_COLORS = {"actual": "#3498DB", "pasada": "#5A5A5A", "futura": "#3A3A3A", "sin fechas": "#3A3A3A"}
PACE_COLORS = {"al día": "#2ECC71", "completa": "#2ECC71", "atrasado": "#E67E22"}
REFRESH_MS = 3000
TIMES_EVERY_REFRESHES = 10


def format_hm(seconds: float) -> str:
    """Formatea segundos como ``Xh YYm``."""
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"


def open_in_editor(path: Path) -> None:
    """Abre ``path`` con la aplicación predeterminada del sistema."""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def week_dates_text(week: Week) -> str:
    """Texto corto con fechas y meta de una semana."""
    parts = []
    if week.start and week.end:
        parts.append(f"{week.start:%d/%m} – {week.end:%d/%m/%Y}")
    if week.is_rest:
        parts.append("descanso (sin meta)")
    elif week.goal_hours is not None:
        parts.append(f"meta {week.goal_hours:g} h/día")
    return " · ".join(parts)


class RoadmapWindow(ctk.CTkToplevel):
    """Checklist del roadmap con progreso, ritmo y horas invertidas."""

    def __init__(self, app: "FocusTrackApp") -> None:
        """Construye la ventana a partir de ``roadmap.md``."""
        super().__init__(app)
        self.app = app
        self.path = ensure_roadmap()
        self.roadmap: Optional[Roadmap] = None
        self._mtime = 0.0
        self._refreshes = 0
        self._task_vars: dict[int, ctk.BooleanVar] = {}
        self._task_time_labels: dict[int, ctk.CTkLabel] = {}
        self._task_buttons: dict[int, ctk.CTkButton] = {}
        self._week_widgets: list[tuple[ctk.CTkLabel, ctk.CTkProgressBar, ctk.CTkLabel]] = []

        self.title("FocusTrack Pro · Roadmap")
        scale = ctk.ScalingTracker.get_window_scaling(self)
        height = min(int(820 * scale), self.winfo_screenheight() - 90)
        self.geometry(f"760x{int(height / scale)}+20+10")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(12, 4))
        self.title_label = ctk.CTkLabel(top, text="", font=ctk.CTkFont(size=17, weight="bold"),
                                        anchor="w", justify="left", wraplength=470)
        self.title_label.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(top, text="Recargar", width=90, command=self.rebuild).pack(side="left", padx=4)
        ctk.CTkButton(top, text="Editar .md", width=90, command=lambda: open_in_editor(self.path)
                      ).pack(side="left", padx=4)

        summary = ctk.CTkFrame(self)
        summary.pack(fill="x", padx=14, pady=6)
        self.summary_label = ctk.CTkLabel(summary, text="", anchor="w", justify="left")
        self.summary_label.pack(fill="x", padx=12, pady=(8, 2))
        self.summary_bar = ctk.CTkProgressBar(summary, height=10)
        self.summary_bar.pack(fill="x", padx=12, pady=(2, 4))
        self.current_label = ctk.CTkLabel(summary, text="", anchor="w", justify="left", text_color=MUTED)
        self.current_label.pack(fill="x", padx=12, pady=(0, 8))

        self.listing = ctk.CTkScrollableFrame(self)
        self.listing.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.rebuild(scroll_to_current=True)
        self.after(REFRESH_MS, self._poll)
        self.attributes("-topmost", True)
        self.after(400, lambda: self.attributes("-topmost", False))

    # ---------------------------------------------------------- construcción
    def rebuild(self, scroll_to_current: bool = False) -> None:
        """Relee el archivo y vuelve a dibujar toda la lista."""
        self.roadmap = load_roadmap(self.path)
        self._mtime = self.path.stat().st_mtime if self.path.exists() else 0.0
        for child in self.listing.winfo_children():
            child.destroy()
        self._task_vars.clear()
        self._task_time_labels.clear()
        self._task_buttons.clear()
        self._week_widgets.clear()
        if self.roadmap is None or not self.roadmap.weeks:
            ctk.CTkLabel(self.listing, text=f"No hay semanas en\n{self.path}\n\nUsa 'Editar .md' para crearlas.",
                         text_color=MUTED).pack(pady=30)
            self.title_label.configure(text="Roadmap")
            return
        self.title_label.configure(text=self.roadmap.title)
        today = date.today()
        task_seconds = self.app.db.seconds_by_note(TASK_NOTE_PREFIX)
        current_card: Optional[ctk.CTkFrame] = None
        last_phase: Optional[str] = None
        for index, week in enumerate(self.roadmap.weeks):
            if week.phase and week.phase != last_phase:
                ctk.CTkLabel(self.listing, text=week.phase.upper(), text_color=MUTED,
                             font=ctk.CTkFont(size=11, weight="bold"), anchor="w"
                             ).pack(fill="x", padx=4, pady=(12, 2))
                last_phase = week.phase
            card = self._build_week(index, week, today, task_seconds)
            if week.status(today) == "actual":
                current_card = card
        self.app.refresh_all()
        self._update_summary()
        if scroll_to_current and current_card is not None:
            self.after(200, lambda c=current_card: self._scroll_to(c))

    def _build_week(self, index: int, week: Week, today: date, task_seconds: dict[str, int]) -> ctk.CTkFrame:
        status = week.status(today)
        card = ctk.CTkFrame(self.listing, border_width=2 if status == "actual" else 0,
                            border_color=STATUS_COLORS["actual"])
        card.pack(fill="x", pady=4, padx=2)
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(10, 0))
        prefix = "🎄 " if week.is_rest else ""
        ctk.CTkLabel(head, text=prefix + week.title, font=ctk.CTkFont(size=14, weight="bold"),
                     anchor="w", justify="left", wraplength=480).pack(side="left")
        badge = ctk.CTkLabel(head, text=f" {status.upper()} ", fg_color=STATUS_COLORS[status],
                             corner_radius=6, font=ctk.CTkFont(size=10, weight="bold"))
        badge.pack(side="right")
        pace = ctk.CTkLabel(head, text="", font=ctk.CTkFont(size=12))
        pace.pack(side="right", padx=8)
        info = ctk.CTkLabel(card, text="", text_color=MUTED, anchor="w", justify="left")
        info.pack(fill="x", padx=12)
        bar = ctk.CTkProgressBar(card, height=6)
        if week.tasks:
            bar.pack(fill="x", padx=12, pady=(4, 2))
        self._week_widgets.append((info, bar, pace))
        for note in week.notes:
            ctk.CTkLabel(card, text=note, text_color=MUTED, anchor="w", justify="left",
                         wraplength=640).pack(fill="x", padx=12)
        for task in week.tasks:
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=8, pady=1)
            var = ctk.BooleanVar(value=task.done)
            self._task_vars[task.line_no] = var
            ctk.CTkCheckBox(row, text=task.title, variable=var, checkbox_width=18, checkbox_height=18,
                            command=lambda t=task: self._toggle(t)).pack(side="left", padx=4, pady=2)
            state = get_state(task.state_code)
            button = ctk.CTkButton(row, text="▶", width=28, height=24, fg_color=state.color,
                                   hover_color=state.color, text_color="#111111", border_color="#FFFFFF",
                                   command=lambda t=task: self._start(t))
            button.pack(side="right", padx=4)
            self._task_buttons[task.line_no] = button
            seconds = task_seconds.get(task.note, 0)
            time_label = ctk.CTkLabel(row, text=format_hm(seconds) if seconds else "", text_color=MUTED, width=60)
            time_label.pack(side="right")
            self._task_time_labels[task.line_no] = time_label
        ctk.CTkFrame(card, height=4, fg_color="transparent").pack(fill="x", padx=6, pady=(0, 4))
        self._update_week(index)
        self._update_task_buttons()
        return card

    # ------------------------------------------------------------ refresco
    def _update_week(self, index: int) -> None:
        assert self.roadmap is not None
        week = self.roadmap.weeks[index]
        info, bar, pace_label = self._week_widgets[index]
        today = date.today()
        parts = [week_dates_text(week)]
        if week.tasks:
            parts.append(f"{week.done_count}/{len(week.tasks)} tareas")
        if week.start and week.end and week.start <= today and not week.is_rest:
            seconds = self.app.db.net_seconds_between(week.start, min(week.end, today))
            parts.append(f"{format_hm(seconds)} netas registradas")
        info.configure(text=" · ".join(p for p in parts if p))
        bar.set(week.progress)
        pace = week.pace(today)
        pace_label.configure(text=f"● {pace}" if pace else "",
                             text_color=PACE_COLORS.get(pace or "", MUTED))

    def _update_summary(self) -> None:
        assert self.roadmap is not None
        roadmap, today = self.roadmap, date.today()
        total = len(roadmap.tasks)
        text = f"{roadmap.done_count}/{total} tareas completadas ({roadmap.progress * 100:.0f}%)"
        span = roadmap.span()
        if span:
            first, last = span
            if today < first:
                text += f" · empieza en {(first - today).days} días"
            elif today <= last:
                text += f" · día {(today - first).days + 1} de {(last - first).days + 1}"
                text += f" · {format_hm(self.app.db.net_seconds_between(first, today))} netas desde el inicio"
            else:
                text += " · roadmap terminado"
        self.summary_label.configure(text=text)
        self.summary_bar.set(roadmap.progress)
        current = roadmap.week_for(today)
        if current is None:
            self.current_label.configure(text="Hoy no cae dentro de ninguna semana del roadmap.")
        elif current.is_rest:
            self.current_label.configure(text=f"Ahora: 🎄 {current.title}. Sin meta: descansa sin culpa.")
        else:
            pending = [t.title for t in current.tasks if not t.done]
            nxt = f" Siguiente: {pending[0]}" if pending else " ¡Semana completa!"
            self.current_label.configure(text=f"Ahora: {current.title}.{nxt}")

    def _update_task_buttons(self) -> None:
        """▶ = vincular y arrancar · ■ = tarea vinculada (clic para desvincular)."""
        if self.roadmap is None:
            return
        for task in self.roadmap.tasks:
            button = self._task_buttons.get(task.line_no)
            if button is None:
                continue
            linked = not task.done and is_focused(self.app.db, task)
            button.configure(text="■" if linked else "▶", border_width=2 if linked else 0,
                             state="disabled" if task.done else "normal")

    def _refresh_times(self) -> None:
        if self.roadmap is None:
            return
        task_seconds = self.app.db.seconds_by_note(TASK_NOTE_PREFIX)
        for task in self.roadmap.tasks:
            seconds = task_seconds.get(task.note, 0)
            label = self._task_time_labels.get(task.line_no)
            if label is not None:
                label.configure(text=format_hm(seconds) if seconds else "")
        for index in range(len(self.roadmap.weeks)):
            self._update_week(index)
        self._update_summary()

    def _poll(self) -> None:
        if not self.winfo_exists():
            return
        self._refreshes += 1
        mtime = self.path.stat().st_mtime if self.path.exists() else 0.0
        if mtime != self._mtime:
            self.rebuild()
        elif self._refreshes % TIMES_EVERY_REFRESHES == 0:
            self._refresh_times()
        self.after(REFRESH_MS, self._poll)

    def _scroll_to(self, widget: ctk.CTkFrame) -> None:
        canvas = self.listing._parent_canvas  # noqa: SLF001 (API interna de CTk)
        self.listing.update_idletasks()
        total = max(1, self.listing.winfo_height())
        canvas.yview_moveto(max(0.0, (widget.winfo_y() - 30) / total))

    # ------------------------------------------------------------- acciones
    def _toggle(self, task: Task) -> None:
        assert self.roadmap is not None
        done = self._task_vars[task.line_no].get()
        try:
            self.roadmap = set_task_done(self.roadmap, task, done)
        except (OSError, ValueError) as exc:
            messagebox.showwarning("Roadmap", str(exc), parent=self)
            self.rebuild()
            return
        self._mtime = self.path.stat().st_mtime
        if done and is_focused(self.app.db, task):
            set_focus(self.app.db, task.state_code, None)  # meta completada: se desvincula
            active = self.app.db.get_active()
            if active and active.notes == task.note:
                # El tiempo desde ahora ya no es de la tarea terminada.
                self.app.db.start_state(active.state_code)
        self._update_task_buttons()
        for index, week in enumerate(self.roadmap.weeks):
            if any(t.line_no == task.line_no for t in week.tasks):
                self._update_week(index)
        self._update_summary()
        self.app.refresh_all()

    def _start(self, task: Task) -> None:
        """▶ vincula la tarea a su estado y arranca el cronómetro; ■ la desvincula.

        Mientras esté vinculada, cada vez que se elija ese estado en el widget
        el tiempo se anota en esta tarea, hasta completarla o desvincularla.
        """
        db = self.app.db
        if is_focused(db, task):
            set_focus(db, task.state_code, None)
        else:
            set_focus(db, task.state_code, task)
            db.start_state(task.state_code, notes=task.note)
        self._update_task_buttons()
        self.app.refresh_all()
        self._refresh_times()
