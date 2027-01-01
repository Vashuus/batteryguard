import unittest

from guardia_energia.core.process_history import ProcessHistory
from guardia_energia.core.processes import ProcessSample


class TestProcessHistory(unittest.TestCase):
    def test_history_keeps_only_last_five_minutes(self):
        history = ProcessHistory()
        process = ProcessSample(42, "worker", 10.0, 2.0, started_at=100.0)
        history.add(process, 55.0, timestamp=0.0)
        history.add(process, 3.0, timestamp=10.0)
        history.add(process, 4.0, timestamp=301.0)

        points = history.get(process.identity, now=301.0)
        self.assertEqual([point.timestamp for point in points], [10.0, 301.0])

    def test_reused_pid_has_separate_history(self):
        history = ProcessHistory()
        first = ProcessSample(42, "worker", 10.0, 2.0, started_at=100.0)
        restarted = ProcessSample(42, "worker", 20.0, 3.0, started_at=200.0)
        history.add(first, 55.0, timestamp=1.0)
        history.add(restarted, 60.0, timestamp=2.0)

        self.assertEqual(len(history.get(first.identity, now=2.0)), 1)
        self.assertEqual(len(history.get(restarted.identity, now=2.0)), 1)


if __name__ == "__main__":
    unittest.main()
