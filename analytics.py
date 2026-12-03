"""Analítica, timeline y exportación de FocusTrack Pro (RF-04).

Se puede usar como módulo (la UI embebe :func:`build_dashboard_figure`) o
desde la terminal::

    python analytics.py                      # abre el dashboard de hoy
    python analytics.py --date 2026-03-10 --png reporte.png
    python analytics.py --csv export.csv     # exporta todos los bloques
"""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from matplotlib.figure import Figure
from matplotlib.patches import Patch

from database import Database, DayKPIs, Interval, day_bounds, now
from states import CATEGORY_LABELS, STATES, get_state

BG = "#1E1E1E"
PANEL = "#242424"
TEXT = "#E6E6E6"
MUTED = "#9A9A9A"
GRID = "#3A3A3A"
WEEKDAYS_ES = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")


def format_hms(seconds: float) -> str:
    """Formatea segundos como ``HH:MM:SS``."""
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def format_hm(seconds: float) -> str:
    """Formatea segundos como ``Xh YYm``."""
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"


# ------------------------------------------------------------------ KPIs
def week_days(end_day: date, days: int = 7) -> list[date]:
    """Los ``days`` días que terminan en ``end_day`` (inclusive)."""
    return [end_day - timedelta(days=offset) for offset in range(days - 1, -1, -1)]


def weekly_summary(db: Database, end_day: date) -> dict[str, float]:
    """Agrega los KPIs de los últimos 7 días.

    Returns:
        Diccionario con ``net_seconds``, ``avg_net_seconds``, ``days_goal_met``,
        ``efficiency`` y ``deep_work_avg_seconds``.
    """
    kpis = [db.day_kpis(d) for d in week_days(end_day)]
    net = sum(k.net_seconds for k in kpis)
    awake = sum(k.awake_seconds for k in kpis)
    blocks = [b for k in kpis for b in k.deep_work_blocks]
    return {
        "net_seconds": net,
        "avg_net_seconds": net / len(kpis),
        "days_goal_met": sum(k.goal_met for k in kpis),
        "efficiency": 100.0 * net / awake if awake else 0.0,
        "deep_work_avg_seconds": sum(blocks) / len(blocks) if blocks else 0.0,
    }


def kpi_lines(day_kpis: DayKPIs, week: dict[str, float]) -> list[tuple[str, str]]:
    """Pares ``(etiqueta, valor)`` listos para mostrar en la UI o en consola."""
    goal_pct = 100 * day_kpis.net_seconds / day_kpis.goal_seconds if day_kpis.goal_seconds else 0
    return [
        ("Horas netas hoy", f"{format_hm(day_kpis.net_seconds)}  ({goal_pct:.0f}% de {format_hm(day_kpis.goal_seconds)})"),
        ("Eficiencia hoy", f"{day_kpis.efficiency:.1f}%  (netas / despierto {format_hm(day_kpis.awake_seconds)})"),
        ("Deep Work promedio", f"{format_hm(day_kpis.deep_work_avg_seconds)}  (máx. {format_hm(day_kpis.deep_work_max_seconds)}, {len(day_kpis.deep_work_blocks)} bloques)"),
        ("Horas netas 7 días", f"{format_hm(week['net_seconds'])}  (prom. {format_hm(week['avg_net_seconds'])}/día)"),
        ("Días con meta cumplida", f"{int(week['days_goal_met'])} / 7"),
        ("Eficiencia 7 días", f"{week['efficiency']:.1f}%"),
        ("Deep Work prom. 7 días", format_hm(week["deep_work_avg_seconds"])),
    ]


# -------------------------------------------------------------- gráficas
def _hours(moment: datetime, day_start: datetime) -> float:
    return (moment - day_start).total_seconds() / 3600


def _draw_row(ax, intervals: list[Interval], day_start: datetime, y: float, height: float, label_min_h: float) -> None:
    """Dibuja una fila de bloques coloreados (separados por 1 px de fondo)."""
    for interval in intervals:
        state = get_state(interval.state_code)
        x0 = _hours(interval.start, day_start)
        width = interval.seconds / 3600
        ax.barh(y, width, left=x0, height=height, color=state.color,
                edgecolor=PANEL, linewidth=1.0)
        if width >= label_min_h:
            ax.text(x0 + width / 2, y, state.label, ha="center", va="center",
                    fontsize=7.5, color="#111111", clip_on=True)


def _style_axes(ax) -> None:
    ax.set_facecolor(PANEL)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8, length=0)
    ax.title.set_color(TEXT)


def build_dashboard_figure(db: Database, day: date, figure: Optional[Figure] = None) -> Figure:
    """Construye el dashboard: timeline del día, timeline semanal y horas netas.

    Args:
        db: Base de datos.
        day: Día de referencia (la semana son los 7 días que terminan en él).
        figure: Figura existente a reutilizar (la UI la redibuja en sitio).

    Returns:
        La figura de Matplotlib.
    """
    fig = figure or Figure(figsize=(11, 7.5), dpi=100)
    fig.clear()
    fig.set_facecolor(BG)
    grid = fig.add_gridspec(3, 1, height_ratios=[1.0, 3.2, 2.2], hspace=0.65,
                            left=0.08, right=0.98, top=0.93, bottom=0.12)
    at = now()

    # 1) Timeline de 24 h del día seleccionado ---------------------------
    ax_day = fig.add_subplot(grid[0])
    day_start, _ = day_bounds(day)
    _draw_row(ax_day, db.day_intervals(day, at), day_start, 0, 0.8, label_min_h=0.9)
    if day == at.date():
        ax_day.axvline(_hours(at, day_start), color=TEXT, linewidth=1, linestyle=":")
    ax_day.set_xlim(0, 24)
    ax_day.set_ylim(-0.5, 0.5)
    ax_day.set_yticks([])
    ax_day.set_xticks(range(0, 25, 2), [f"{h:02d}:00" for h in range(0, 25, 2)])
    ax_day.grid(axis="x", color=GRID, linewidth=0.5)
    ax_day.set_axisbelow(True)
    ax_day.set_title(f"Línea de tiempo · {day.strftime('%d/%m/%Y')}", loc="left", fontsize=11)
    _style_axes(ax_day)

    # 2) Timeline semanal (una fila por día) ------------------------------
    ax_week = fig.add_subplot(grid[1])
    days = week_days(day)
    for row, current in enumerate(reversed(days)):
        start, _ = day_bounds(current)
        _draw_row(ax_week, db.day_intervals(current, at), start, row, 0.72, label_min_h=99)
    ax_week.set_xlim(0, 24)
    ax_week.set_ylim(-0.6, len(days) - 0.4)
    ax_week.set_yticks(range(len(days)),
                       [f"{WEEKDAYS_ES[d.weekday()]} {d.day:02d}" for d in reversed(days)])
    ax_week.set_xticks(range(0, 25, 3), [f"{h:02d}h" for h in range(0, 25, 3)])
    ax_week.grid(axis="x", color=GRID, linewidth=0.5)
    ax_week.set_axisbelow(True)
    ax_week.set_title("Últimos 7 días", loc="left", fontsize=11)
    _style_axes(ax_week)

    # 3) Horas netas por día vs. meta ------------------------------------
    ax_net = fig.add_subplot(grid[2])
    kpis = [db.day_kpis(d, at) for d in days]
    x = range(len(days))
    study = [k.seconds_by_state.get("STUDY_DEV", 0) / 3600 for k in kpis]
    thesis = [k.seconds_by_state.get("THESIS", 0) / 3600 for k in kpis]
    ax_net.bar(x, study, width=0.55, color=get_state("STUDY_DEV").color, edgecolor=PANEL, linewidth=1.5)
    ax_net.bar(x, thesis, width=0.55, bottom=study, color=get_state("THESIS").color, edgecolor=PANEL, linewidth=1.5)
    goals = [k.goal_seconds / 3600 for k in kpis]
    ax_net.step([i - 0.5 for i in x] + [len(days) - 0.5], goals + [goals[-1]], where="post",
                color=TEXT, linewidth=1.2, linestyle="--")
    ax_net.text(len(days) - 0.5, goals[-1], f"Meta {goals[-1]:.1f} h ", color=MUTED,
                fontsize=8, va="bottom", ha="right")
    for i, k in enumerate(kpis):
        total = k.net_seconds / 3600
        if total > 0:
            ax_net.text(i, total + 0.1, f"{total:.1f}", ha="center", va="bottom", fontsize=8, color=TEXT)
    ax_net.set_xticks(list(x), [f"{WEEKDAYS_ES[d.weekday()]} {d.day:02d}" for d in days])
    ax_net.set_ylim(0, max([*goals, *(k.net_seconds / 3600 for k in kpis)]) * 1.25)
    ax_net.set_ylabel("horas", color=MUTED, fontsize=8)
    ax_net.grid(axis="y", color=GRID, linewidth=0.5)
    ax_net.set_axisbelow(True)
    ax_net.set_title("Horas netas por día (Estudio/Dev + Tesis)", loc="left", fontsize=11)
    _style_axes(ax_net)

    handles = [Patch(facecolor=s.color, label=f"{s.label} · {CATEGORY_LABELS[s.category]}") for s in STATES]
    legend = fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False, fontsize=8)
    for text in legend.get_texts():
        text.set_color(TEXT)
    return fig


# ------------------------------------------------------------- exportación
CSV_COLUMNS = ("id", "date", "state_code", "state_label", "category", "start_time",
               "end_time", "duration_seconds", "duration_hours", "is_net_work", "notes")


def export_csv(db: Database, path: Path | str, start_day: Optional[date] = None,
               end_day: Optional[date] = None) -> int:
    """Exporta los bloques a CSV (UTF-8 con BOM para que Excel lo abra bien).

    Los bloques activos se exportan con ``end_time`` vacío. El rango de
    fechas, si se indica, filtra por fecha de inicio del bloque.

    Args:
        db: Base de datos.
        path: Archivo destino.
        start_day: Primer día a incluir (opcional).
        end_day: Último día a incluir (opcional).

    Returns:
        Número de filas exportadas.
    """
    rows = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for entry in db.iter_all_logs():
            day = entry.start.date()
            if (start_day and day < start_day) or (end_day and day > end_day):
                continue
            state = get_state(entry.state_code)
            duration = entry.duration_seconds
            writer.writerow([
                entry.id, day.isoformat(), entry.state_code, state.label, entry.category,
                entry.start.strftime("%Y-%m-%d %H:%M:%S"),
                entry.end.strftime("%Y-%m-%d %H:%M:%S") if entry.end else "",
                duration if duration is not None else "",
                f"{duration / 3600:.4f}" if duration is not None else "",
                int(state.is_net_work), entry.notes or "",
            ])
            rows += 1
    return rows


# --------------------------------------------------------------------- CLI
def main() -> None:
    """Punto de entrada de línea de comandos."""
    parser = argparse.ArgumentParser(description="Reportes de FocusTrack Pro")
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(),
                        help="Día del reporte (YYYY-MM-DD). Por defecto, hoy.")
    parser.add_argument("--png", type=Path, help="Guarda el dashboard como imagen.")
    parser.add_argument("--csv", type=Path, help="Exporta todos los bloques a CSV.")
    parser.add_argument("--db", type=Path, help="Ruta alternativa a timetracker.db.")
    args = parser.parse_args()

    db = Database(args.db)
    try:
        day_kpis = db.day_kpis(args.date)
        for label, value in kpi_lines(day_kpis, weekly_summary(db, args.date)):
            print(f"{label:<24} {value}")
        if args.csv:
            print(f"CSV: {export_csv(db, args.csv)} filas -> {args.csv}")
        if args.png:
            build_dashboard_figure(db, args.date).savefig(args.png, facecolor=BG)
            print(f"PNG -> {args.png}")
        if not args.csv and not args.png:
            import matplotlib.pyplot as plt

            fig = build_dashboard_figure(db, args.date, plt.figure(figsize=(11, 7.5)))
            fig.canvas.manager.set_window_title("FocusTrack Pro · Dashboard")
            plt.show()
    finally:
        db.close()


if __name__ == "__main__":
    main()
