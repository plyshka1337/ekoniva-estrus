import unittest

from ekoniva.detector import Alert
from ekoniva.windows import rank_windows
from reference.evaluate import H, dt


class WindowPriorityTests(unittest.TestCase):
    def test_orders_current_windows_and_ignores_future_alerts(self):
        day = dt("2026-12-01T00:00:00Z")
        now = day + 10 * H
        cows = ("F", "E", "D", "C", "B", "A", "G")
        alerts = (
            Alert("F", day + 9 * H, None),
            Alert("D", day - 4 * H, day - 6 * H),
            Alert("C", day + 2 * H, day),
            Alert("B", day, day - 2 * H),
            Alert("A", day, day - 2 * H),
            Alert("G", day + 12 * H, day + 10 * H),
        )
        rows = rank_windows(cows, (alert.as_message() for alert in alerts), now)
        self.assertEqual([row["cow_id"] for row in rows], ["A", "B", "C", "F", "D", "E", "G"])
        self.assertEqual([row["window_status"] for row in rows],
                         ["open", "open", "open", "upcoming", "expired", "no_window", "no_window"])
        self.assertEqual([row["rank"] for row in rows], list(range(1, 8)))
