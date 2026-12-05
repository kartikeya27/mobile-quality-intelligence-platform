import subprocess
import unittest
from unittest.mock import Mock

from scripts.github_retry import retry_read, retryable


def failure(message):
    return subprocess.CalledProcessError(
        1, ["gh", "api"], stderr=message
    )


class GitHubRetryTests(unittest.TestCase):

    def execute(self, operation, sleep):
        return retry_read(
            operation,
            sleep=sleep,
            jitter=lambda a, b: 0
        )

    def test_success_without_retry(self):
        operation = Mock(return_value="success")
        sleep = Mock()

        self.assertEqual(
            self.execute(operation, sleep), "success"
        )

        operation.assert_called_once()
        sleep.assert_not_called()

    def test_tls_timeout_recovers(self):
        operation = Mock(side_effect=[
            failure("TLS handshake timeout"),
            "success"
        ])

        sleep = Mock()

        self.assertEqual(
            self.execute(operation, sleep), "success"
        )

        self.assertEqual(operation.call_count, 2)
        sleep.assert_called_once_with(2)

    def test_connection_reset_recovers(self):
        operation = Mock(side_effect=[
            failure("connection reset by peer"),
            "success"
        ])

        self.assertEqual(
            self.execute(operation, Mock()), "success"
        )

    def test_server_errors_recover(self):
        for status in (500, 502, 503, 504):
            with self.subTest(status=status):
                self.assertTrue(
                    retryable(failure(f"HTTP {status}"))
                )

    def test_permanent_http_errors(self):
        for status in (401, 403, 404, 429):
            with self.subTest(status=status):
                operation = Mock(
                    side_effect=failure(f"HTTP {status}")
                )
                sleep = Mock()

                with self.assertRaises(
                    subprocess.CalledProcessError
                ):
                    self.execute(operation, sleep)

                operation.assert_called_once()
                sleep.assert_not_called()

    def test_rate_limit_not_retried(self):
        self.assertFalse(
            retryable(failure("API rate limit exceeded"))
        )

    def test_certificate_failure_not_retried(self):
        self.assertFalse(
            retryable(
                failure("certificate verify failed")
            )
        )

    def test_exponential_backoff_and_exhaustion(self):
        operation = Mock(
            side_effect=failure("TLS handshake timeout")
        )

        sleep = Mock()

        with self.assertRaises(
            subprocess.CalledProcessError
        ):
            self.execute(operation, sleep)

        self.assertEqual(operation.call_count, 4)

        self.assertEqual(
            [c.args[0] for c in sleep.call_args_list],
            [2, 4, 8]
        )

    def test_subprocess_timeout_recovers(self):
        operation = Mock(side_effect=[
            subprocess.TimeoutExpired(["gh", "api"], 30),
            "success"
        ])

        self.assertEqual(
            self.execute(operation, Mock()), "success"
        )

    def test_unknown_failure_not_retried(self):
        self.assertFalse(
            retryable(failure("Unknown error"))
        )


if __name__ == "__main__":
    unittest.main()
