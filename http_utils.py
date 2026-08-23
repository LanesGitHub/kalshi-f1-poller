"""
http_utils.py

Shared HTTP helper for talking to Kalshi's API with basic rate-limit
handling. Used by both kalshi_client.py and trades_client.py so retry
behavior lives in one place instead of being duplicated.
"""

import sys
import time

import requests

MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 2  # doubles each retry: 2s, 4s, 8s


def get_with_retry(
    session: requests.Session,
    url: str,
    params: dict = None,
    headers: dict = None,
    timeout: int = 10,
    max_retries: int = MAX_RETRIES,
) -> requests.Response:
    """
    GET request with backoff-and-retry on HTTP 429 (rate limited).

    Honors a Retry-After header if Kalshi sends one; otherwise falls back
    to exponential backoff (2s, 4s, 8s). Raises the underlying
    requests exception (via raise_for_status) if retries are exhausted
    or a non-429 error occurs — callers already wrap these in their own
    *ClientError types, so this stays plain requests underneath.
    """
    attempt = 0
    while True:
        resp = session.get(url, params=params, headers=headers, timeout=timeout)

        if resp.status_code == 429:
            if attempt >= max_retries:
                resp.raise_for_status()  # give up, let the caller handle it

            retry_after = resp.headers.get("Retry-After")
            wait = float(retry_after) if retry_after else BACKOFF_BASE_SECONDS * (2 ** attempt)
            print(f"  [rate limited] 429 from {url} — retrying in {wait:.0f}s "
                  f"(attempt {attempt + 1}/{max_retries})", file=sys.stderr)
            time.sleep(wait)
            attempt += 1
            continue

        resp.raise_for_status()
        return resp
