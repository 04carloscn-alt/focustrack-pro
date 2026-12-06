"""Pruebas del roadmap en Markdown (``python -m unittest discover tests``)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import database  # noqa: E402
import roadmap  # noqa: E402
from database import Database  # noqa: E402

SAMPLE = """# Mi plan

## Fase 1

### Semana 1: SQL
> Fechas: 2026-12-02 → 2026-12-08 · Meta: 5 h/día

Nota libre de la semana.
- [ ] Aprender JOINs
- [x] **Window** functions
- [ ] Entregables #tesis

### Pausa
> Fechas: 2026-12-09 -> 2026-12-15 · Descanso

## Fase 2

### Semana 2
> Fechas: 2026-12-16 → 2026-12-22 · Meta: 4,5 h/día
* [ ] Proyecto
"""


class RoadmapTests(unittest.TestCase):
    """Parser, reescritura de casillas, ritmo y sincronización de metas."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "roadmap.md"
        self.path.write_bytes(SAMPLE.replace("\n", "\r\n").encode("utf-8"))

    def test_parse(self) -> None:
        rm = roadmap.load_roadmap(self.path)
        assert rm is not None
        self.assertEqual(rm.title, "Mi plan")
        self.assertEqual([w.title for w in rm.weeks], ["Semana 1: SQL", "Pausa", "Semana 2"])
        week1, pause, week2 = rm.weeks
        self.assertEqual((week1.start, week1.end, week1.goal_hours), (date(2026, 12, 2), date(2026, 12, 8), 5.0))
        self.assertEqual(week1.notes, ["Nota libre de la semana."])
        self.assertEqual([t.done for t in week1.tasks], [False, True, False])
        self.assertEqual(week1.tasks[1].title, "Window functions")
        self.assertEqual(week1.tasks[2].state_code, "THESIS")
        self.assertEqual(week1.tasks[2].title, "Entregables")
        self.assertTrue(pause.is_rest)
        self.assertEqual(pause.goal_hours, 0.0)
        self.assertEqual(week2.goal_hours, 4.5)
        self.assertEqual(week2.phase, "Fase 2")
        self.assertEqual((rm.done_count, len(rm.tasks)), (1, 4))
        self.assertIs(rm.week_for(date(2026, 12, 10)), pause)

    def test_toggle_preserves_file(self) -> None:
        rm = roadmap.load_roadmap(self.path)
        assert rm is not None
        rm = roadmap.set_task_done(rm, rm.weeks[0].tasks[0], True)
        expected = SAMPLE.replace("- [ ] Aprender JOINs", "- [x] Aprender JOINs").replace("\n", "\r\n")
        self.assertEqual(self.path.read_bytes().decode("utf-8"), expected)
        self.assertTrue(rm.weeks[0].tasks[0].done)

    def test_toggle_detects_external_edit(self) -> None:
        rm = roadmap.load_roadmap(self.path)
        assert rm is not None
        self.path.write_text("# Otro\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            roadmap.set_task_done(rm, rm.weeks[0].tasks[0], True)

    def test_pace(self) -> None:
        rm = roadmap.load_roadmap(self.path)
        assert rm is not None
        week1 = rm.weeks[0]  # 1/3 hecho
        self.assertEqual(week1.pace(date(2026, 12, 3)), "al día")
        self.assertEqual(week1.pace(date(2026, 12, 8)), "atrasado")
        self.assertIsNone(week1.pace(date(2026, 12, 1)))
        self.assertIsNone(rm.weeks[1].pace(date(2026, 12, 10)))

    def test_sync_goals(self) -> None:
        with mock.patch.object(database, "now", lambda: datetime(2026, 12, 1, 9)):
            db = Database(":memory:")
            self.addCleanup(db.close)
            db.set_goal(date(2026, 1, 1), 3 * 3600)
            rm = roadmap.load_roadmap(self.path)
            assert rm is not None
            self.assertTrue(roadmap.sync_goals(rm, db))
            self.assertFalse(roadmap.sync_goals(rm, db))  # sin cambios, no reescribe
            self.assertEqual(db.get_goal(date(2026, 12, 1)), 3 * 3600)
            self.assertEqual(db.get_goal(date(2026, 12, 5)), 5 * 3600)
            self.assertEqual(db.get_goal(date(2026, 12, 12)), 0)
            self.assertEqual(db.get_goal(date(2026, 12, 20)), int(4.5 * 3600))
            self.assertEqual(db.get_goal(date(2026, 12, 23)), 3 * 3600)

    def test_tags_choose_state(self) -> None:
        make = lambda text: roadmap.Task(0, text, False)  # noqa: E731
        self.assertEqual(make("SQL JOINs").state_code, "STUDY_DEV")
        self.assertEqual(make("Capítulo 2 #tesis").state_code, "THESIS")
        self.assertEqual(make("Meet con mi asesora #escuela").state_code, "SCHOOL")
        self.assertEqual(make("Ir al mandado #hogar").state_code, "HOUSEHOLD")
        self.assertEqual(make("Ir al mandado #hogar").title, "Ir al mandado")

    def test_focus_link_until_done(self) -> None:
        db = Database(":memory:")
        self.addCleanup(db.close)
        rm = roadmap.load_roadmap(self.path)
        assert rm is not None
        joins = rm.weeks[0].tasks[0]
        roadmap.set_focus(db, joins.state_code, joins)
        self.assertTrue(roadmap.is_focused(db, joins))
        self.assertIs(roadmap.resolve_focus(rm, db, "STUDY_DEV"), joins)
        self.assertIsNone(roadmap.resolve_focus(rm, db, "THESIS"))
        rm = roadmap.set_task_done(rm, joins, True)
        self.assertIsNone(roadmap.resolve_focus(rm, db, "STUDY_DEV"))
        self.assertIsNone(roadmap.get_focus_title(db, "STUDY_DEV"))  # el vínculo se borró

    def test_seconds_by_note(self) -> None:
        clock = [datetime(2026, 12, 2, 9)]
        with mock.patch.object(database, "now", lambda: clock[0]):
            db = Database(":memory:")
            self.addCleanup(db.close)
            db.start_state("STUDY_DEV", notes="Roadmap · Aprender JOINs")
            clock[0] += timedelta(minutes=30)
            db.start_state("MEAL", notes="50%_comida")
            clock[0] += timedelta(minutes=10)
            db.start_state("STUDY_DEV", notes="Roadmap · Aprender JOINs")
            clock[0] += timedelta(minutes=15)
            self.assertEqual(db.seconds_by_note(roadmap.TASK_NOTE_PREFIX), {"Roadmap · Aprender JOINs": 45 * 60})


if __name__ == "__main__":
    unittest.main()
