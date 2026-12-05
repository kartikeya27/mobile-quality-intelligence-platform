"""Bounded retries for read-only GitHub operations."""

import random
import re
import subprocess
import sys
import time

MAX_ATTEMPTS = 4

TRANSIENT_ERRORS = (
    "tls handshake timeout",
    "connection reset",
    "connection refused",
    "connection timed out",
    "i/o timeout",
    "temporary failure in name resolution",
    "context deadline exceeded",
    "unexpected eof",
    "network is unreachable",
)

TRANSIENT_HTTP = {500, 502, 503, 504}


def retryable(error):
    if isinstance(error, subprocess.TimeoutExpired):
        return True

    if not isinstance(error, subprocess.CalledProcessError):
        return False

    message = error.stderr or ""

    if isinstance(message, bytes):
        message = message.decode("utf-8", errors="replace")

    message = message.lower()

    # Do not retry authentication, permissions or rate limits.
    # Rate-limited requests are deferred to the next scheduled sync.
    if re.search(r"\b(?:401|403|404|429)\b", message):
        return False

    if any(word in message for word in (
        "rate limit",
        "bad credentials",
        "authentication failed",
        "certificate verify failed",
        "certificate signed by unknown authority",
    )):
        return False

    if any(word in message for word in TRANSIENT_ERRORS):
        return True

    statuses = {
        int(code) for code in re.findall(
            r"\bhttp(?:/[\d.]+)?\s+(\d{3})\b",
            message
        )
    }

    return bool(statuses & TRANSIENT_HTTP)


def retry_read(operation, *, sleep=time.sleep,
               jitter=random.uniform):
    """Retry an idempotent read operation, never a database write."""

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return operation()

        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired
        ) as error:

            if attempt == MAX_ATTEMPTS or not retryable(error):
                raise

            delay = 2 ** attempt + jitter(0, 1)

            print(
                f"WARNING: Transient GitHub failure; "
                f"attempt {attempt}/{MAX_ATTEMPTS}; "
                f"retry in {delay:.1f}s",
                file=sys.stderr,
                flush=True
            )

            sleep(delay)
