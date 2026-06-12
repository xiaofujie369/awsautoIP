import unittest

from app.state import StateInput, Thresholds, apply_thresholds, sample_is_healthy


class StateTests(unittest.TestCase):
    def test_sample_healthy_until_configured_thresholds_are_crossed(self):
        thresholds = Thresholds(loss_threshold=60, latency_threshold_ms=1000, failure_threshold=3, recovery_threshold=2)
        self.assertIs(sample_is_healthy(True, 120, 33.3, thresholds), True)
        self.assertIs(sample_is_healthy(True, 1200, 0, thresholds), False)
        self.assertIs(sample_is_healthy(True, 120, 60, thresholds), False)

    def test_failure_threshold_promotes_warning_to_critical(self):
        thresholds = Thresholds(loss_threshold=60, latency_threshold_ms=1000, failure_threshold=3, recovery_threshold=2)
        result = apply_thresholds(
            StateInput(
                ok=False,
                latency_ms=None,
                packet_loss=100,
                consecutive_failures=2,
                consecutive_successes=0,
                current_status="warning",
            ),
            thresholds,
        )
        self.assertEqual(result.status, "critical")
        self.assertIs(result.threshold_reached, True)
        self.assertEqual(result.consecutive_failures, 3)

    def test_recovery_requires_configured_success_count(self):
        thresholds = Thresholds(loss_threshold=60, latency_threshold_ms=1000, failure_threshold=3, recovery_threshold=2)
        first = apply_thresholds(
            StateInput(True, 90, 0, consecutive_failures=3, consecutive_successes=0, current_status="critical"),
            thresholds,
        )
        self.assertEqual(first.status, "critical")
        self.assertIs(first.recovered, False)

        second = apply_thresholds(
            StateInput(True, 90, 0, consecutive_failures=0, consecutive_successes=1, current_status="critical"),
            thresholds,
        )
        self.assertEqual(second.status, "healthy")
        self.assertIs(second.recovered, True)


if __name__ == "__main__":
    unittest.main()
