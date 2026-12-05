import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import sync_github
from scripts.github_retry import retry_read


def failure(message):
    return subprocess.CalledProcessError(
        1, ["gh", "api"], stderr=message.encode()
    )


class GitHubRetryIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.sleep = Mock()

        retry_patch = patch(
            "scripts.github_retry.retry_read",
            side_effect=lambda operation: retry_read(
                operation,
                sleep=self.sleep,
                jitter=lambda a, b: 0
            )
        )

        retry_patch.start()
        self.addCleanup(retry_patch.stop)

    def test_metadata_retry(self):
        with patch(
            "scripts.sync_github.subprocess.check_output",
            side_effect=[
                failure("TLS handshake timeout"),
                b'{"artifacts": []}'
            ]
        ) as command:

            result = sync_github.gh_json(
                ["api", "test-endpoint"]
            )

            self.assertEqual(result, {"artifacts": []})
            self.assertEqual(command.call_count, 2)

            self.assertEqual(
                command.call_args.kwargs["stderr"],
                subprocess.PIPE
            )

    def test_authentication_failure_not_retried(self):
        with patch(
            "scripts.sync_github.subprocess.check_output",
            side_effect=failure("HTTP 401")
        ) as command:

            with self.assertRaises(
                subprocess.CalledProcessError
            ):
                sync_github.gh_json(
                    ["api", "test-endpoint"]
                )

            command.assert_called_once()
            self.sleep.assert_not_called()

    def test_download_retry_discards_partial_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "artifact.zip"

            attempts = []

            def fetch(*args, **kwargs):
                attempts.append(1)

                if len(attempts) == 1:
                    kwargs["stdout"].write(b"partial")
                    raise failure("connection reset by peer")

                kwargs["stdout"].write(b"complete")

            with patch(
                "scripts.sync_github.subprocess.run",
                side_effect=fetch
            ):
                sync_github.download("repo", "123", dest)

            self.assertEqual(len(attempts), 2)
            self.assertEqual(dest.read_bytes(), b"complete")
            self.assertEqual(list(Path(tmp).iterdir()), [dest])

    def test_exhausted_retries_preserve_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "artifact.zip"
            dest.write_bytes(b"previous-valid-artifact")

            def fetch(*args, **kwargs):
                kwargs["stdout"].write(b"incomplete")
                raise failure("TLS handshake timeout")

            with patch(
                "scripts.sync_github.subprocess.run",
                side_effect=fetch
            ) as command:

                with self.assertRaises(
                    subprocess.CalledProcessError
                ):
                    sync_github.download("repo", "123", dest)

                self.assertEqual(command.call_count, 4)

            self.assertEqual(
                dest.read_bytes(),
                b"previous-valid-artifact"
            )

            self.assertEqual(list(Path(tmp).iterdir()), [dest])

    def test_oversized_artifact_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "artifact.zip"

            def fetch(*args, **kwargs):
                kwargs["stdout"].write(b"123456")

            with patch(
                "scripts.sync_github.MAX_ARCHIVE", 5
            ), patch(
                "scripts.sync_github.subprocess.run",
                side_effect=fetch
            ) as command:

                with self.assertRaises(ValueError):
                    sync_github.download("repo", "123", dest)

                command.assert_called_once()

            self.assertFalse(dest.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
