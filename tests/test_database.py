"""Pruebas de la capa de persistencia (``python -m unittest discover tests``)."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import database  # noqa: E402
from database import Database  # noqa: E402

T0 = datetime(2026, 3, 10, 9, 0, 0)


class FakeClock:
    """Reloj controlable que sustituye a :func:`database.now`."""

    def __init__(self, start: datetime) -> None:
        self.value = start

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **kwargs: float) -> datetime:
        self.value += timedelta(**kwargs)
        return self.value


class DatabaseTests(unittest.TestCase):
    """Casos de uso principales: cambios, correcciones, métricas y recuperación."""

    def setUp(self) -> None:
        self.clock = FakeClock(T0)
        patcher = mock.patch.object(database, "now", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)

    def blocks(self) -> list[tuple[str, str, str | None]]:
        return [
            (e.state_code, e.start.strftime("%H:%M"), e.end.strftime("%H:%M") if e.end else None)
            for e in self.db.iter_all_logs()
        ]

    def test_switch_closes_previous(self) -> None:
        self.db.start_state("STUDY_DEV")
        self.clock.advance(hours=1)
        self.db.start_state("MEAL")
        self.assertEqual(self.blocks(), [("STUDY_DEV", "09:00", "10:00"), ("MEAL", "10:00", None)])
        first = next(self.db.iter_all_logs())
        self.assertEqual(first.duration_seconds, 3600)

    def test_retroactive_switch(self) -> None:
        self.db.start_state("STUDY_DEV")
        self.clock.advance(hours=1)
        self.db.start_state("MEAL", at=self.clock.value - timedelta(minutes=20))
        self.assertEqual(self.blocks(), [("STUDY_DEV", "09:00", "09:40"), ("MEAL", "09:40", None)])

    def test_insert_block_splits_active(self) -> None:
        self.db.start_state("THESIS")
        self.clock.advance(hours=2)
        self.db.insert_block("BIO_BREAK", T0 + timedelta(minutes=30), T0 + timedelta(minutes=40))
        self.assertEqual(
            self.blocks(),
            [("THESIS", "09:00", "09:30"), ("BIO_BREAK", "09:30", "09:40"), ("THESIS", "09:40", None)],
        )

    def test_insert_block_splits_closed_and_trims(self) -> None:
        self.clock.advance(hours=4)
        self.db.insert_block("STUDY_DEV", T0, T0 + timedelta(hours=2))
        self.db.insert_block("MEAL", T0 + timedelta(hours=2), T0 + timedelta(hours=3))
        self.db.insert_block("EXERCISE", T0 + timedelta(hours=1), T0 + timedelta(hours=2, minutes=30))
        self.assertEqual(
            self.blocks(),
            [("STUDY_DEV", "09:00", "10:00"), ("EXERCISE", "10:00", "11:30"), ("MEAL", "11:30", "12:00")],
        )

    def test_future_block_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.db.insert_block("MEAL", T0, T0 + timedelta(hours=1))

    def test_kpis_and_deep_work(self) -> None:
        self.db.start_state("STUDY_DEV")
        self.clock.advance(minutes=50)
        self.db.start_state("THESIS")
        self.clock.advance(minutes=40)  # bloque profundo de 90 min
        self.db.start_state("BIO_BREAK")
        self.clock.advance(minutes=10)
        self.db.start_state("THESIS")
        self.clock.advance(minutes=30)  # bloque profundo de 30 min (activo)
        kpis = self.db.day_kpis(T0.date())
        self.assertEqual(kpis.net_seconds, 120 * 60)
        self.assertEqual(kpis.deep_work_blocks, [90 * 60, 30 * 60])
        self.assertAlmostEqual(kpis.efficiency, 100 * 120 / 130)
        self.assertFalse(kpis.goal_met)

    def test_midnight_clipping(self) -> None:
        self.clock.value = datetime(2026, 3, 10, 23, 0)
        self.db.start_state("SLEEP")
        self.clock.value = datetime(2026, 3, 11, 7, 0)
        self.db.start_state("STUDY_DEV")
        self.assertEqual(self.db.day_kpis(datetime(2026, 3, 10).date()).seconds_by_state, {"SLEEP": 3600})
        self.assertEqual(
            self.db.day_kpis(datetime(2026, 3, 11).date()).seconds_by_state,
            {"SLEEP": 7 * 3600},
        )

    def test_crash_gap_filled_with_sleep(self) -> None:
        self.db.start_state("STUDY_DEV")
        self.clock.advance(minutes=30)
        self.db.heartbeat()
        self.clock.advance(hours=8)
        gap = self.db.detect_gap()
        assert gap is not None
        self.assertTrue(gap.crashed)
        self.db.resolve_gap(gap, "SLEEP")
        self.assertEqual(self.blocks(), [("STUDY_DEV", "09:00", "09:30"), ("SLEEP", "09:30", "17:30")])
        self.assertIsNone(self.db.get_active())

    def test_clean_shutdown_gap(self) -> None:
        self.db.start_state("THESIS")
        self.clock.advance(hours=1)
        self.db.mark_clean_shutdown()
        self.clock.advance(hours=1)
        gap = self.db.detect_gap()
        assert gap is not None
        self.assertFalse(gap.crashed)
        self.db.resolve_gap(gap, "THESIS")  # "seguí trabajando"
        self.assertEqual(
            self.blocks(),
            [("THESIS", "09:00", "10:00"), ("THESIS", "10:00", "11:00"), ("THESIS", "11:00", None)],
        )

    def test_goal(self) -> None:
        self.assertEqual(self.db.get_goal(T0.date()), 18000)
        self.db.set_goal(T0.date(), 6 * 3600)
        self.assertEqual(self.db.get_goal(T0.date() + timedelta(days=3)), 6 * 3600)


if __name__ == "__main__":
    unittest.main()
