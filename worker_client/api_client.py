"""
Authenticated HTTP Client for Server A with Retry, Backoff, and Dead-Letter Queue.
Uses Python standard library (urllib) so it works without extra HTTP dependencies.
"""

import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class ApiRequestError(RuntimeError):
    """Raised when an API call fails permanently after retries."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class ServerAClient:
    """HTTP client for Server A REST APIs with Bearer auth and exponential backoff."""

    RETRYABLE_STATUSES = {429, 500, 502, 503, 504}

    def __init__(
        self,
        base_url: str,
        api_token: str,
        timeout_sec: int = 20,
        max_retries: int = 3,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.timeout_sec = timeout_sec
        self.max_retries = max(1, max_retries)

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "User-Agent": "KeywordRanker-ServerB/1.0",
        }
        if extra:
            headers.update(extra)
        return headers

    def _request_with_retry(
        self,
        method: str,
        path: str,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        data_bytes = None
        extra_headers: Dict[str, str] = {}

        if json_body is not None:
            data_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            extra_headers["Content-Type"] = "application/json; charset=utf-8"

        last_err: Optional[Exception] = None

        for attempt in range(self.max_retries):
            req = urllib.request.Request(
                url,
                data=data_bytes,
                headers=self._headers(extra_headers),
                method=method.upper(),
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    status = resp.getcode()
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    body = resp.read()
                    return status, resp_headers, body
            except urllib.error.HTTPError as e:
                body_text = ""
                try:
                    body_text = e.read().decode("utf-8", errors="replace")
                except Exception:
                    pass
                if e.code in self.RETRYABLE_STATUSES and attempt < self.max_retries - 1:
                    last_err = ApiRequestError(f"HTTP {e.code}: {body_text}", status_code=e.code)
                else:
                    raise ApiRequestError(f"HTTP {e.code} on {path}: {body_text}", status_code=e.code) from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_err = ApiRequestError(f"Network error on {path}: {e}")
                if attempt >= self.max_retries - 1:
                    raise last_err from e

            # Exponential backoff with jitter
            delay = (0.5 * (2 ** attempt)) + random.uniform(0.05, 0.35)
            time.sleep(delay)

        raise last_err or ApiRequestError(f"Request failed: {path}")

    def get_json(self, path: str) -> Dict[str, Any]:
        _, _, body = self._request_with_retry("GET", path)
        payload = json.loads(body.decode("utf-8"))
        if not payload.get("ok"):
            raise ApiRequestError(payload.get("error", "Unknown API error"))
        return payload

    def post_json(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        _, _, resp_body = self._request_with_retry("POST", path, json_body=body)
        payload = json.loads(resp_body.decode("utf-8"))
        if not payload.get("ok"):
            raise ApiRequestError(payload.get("error", "Unknown API error"))
        return payload

    def download_bytes(self, path: str) -> Tuple[bytes, Dict[str, str]]:
        _, headers, body = self._request_with_retry("GET", path)
        return body, headers

    def submit_result(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.post_json("results/submit.php", payload)

    def claim_next_keyword(
        self,
        process_type: str = "current",
        project: Optional[str] = None,
        worker_id: Optional[str] = None,
        stale_minutes: int = 15,
    ) -> Optional[Dict[str, Any]]:
        body: Dict[str, Any] = {
            "process_type": process_type,
            "stale_minutes": stale_minutes,
        }
        if project:
            body["project"] = project
        if worker_id:
            body["worker_id"] = worker_id
        resp = self.post_json("keywords/next.php", body)
        if not resp.get("has_keyword"):
            return None
        return resp.get("keyword_item")

    def reset_keywords(
        self,
        process_type: Optional[str] = None,
        project: Optional[str] = None,
        only_failed: bool = False,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"only_failed": only_failed}
        if process_type:
            body["process_type"] = process_type
        if project:
            body["project"] = project
        return self.post_json("keywords/reset.php", body)

    def release_keyword(
        self,
        keyword_id: int,
        process_type: str = "current",
    ) -> Dict[str, Any]:
        return self.post_json(
            "keywords/release.php",
            {"keyword_id": keyword_id, "process_type": process_type},
        )

    def get_previous_rank(self, project: str, keyword: str) -> Optional[int]:
        qs = urllib.parse.urlencode({"project": project, "keyword": keyword})
        resp = self.get_json(f"results/previous.php?{qs}")
        if resp.get("has_previous") and resp.get("previous_rank") is not None:
            return int(resp["previous_rank"])
        return None

    def submit_or_queue(self, payload: Dict[str, Any], queue_path: Path) -> bool:
        """Submit immediately; on transient/network failure, append to local JSONL queue."""
        try:
            self.submit_result(payload)
            return True
        except ApiRequestError as e:
            # Do not queue permanent 400/401/403 payload/auth errors unless server unreachable
            if e.status_code in (400, 401, 403):
                print(f"  [API ERROR {e.status_code}] Not queued: {e}", flush=True)
                return False
            print(f"  [API RETRY QUEUED] Server unreachable/busy ({e}); saving to {queue_path.name}", flush=True)
            queue_path.parent.mkdir(parents=True, exist_ok=True)
            with open(queue_path, "a", encoding="utf-8") as qf:
                qf.write(json.dumps(payload, ensure_ascii=False) + "\n")
            return False

    def flush_queue(self, queue_path: Path) -> Tuple[int, int]:
        """Flush previously queued submissions. Returns (sent_count, remaining_count)."""
        if not queue_path.exists():
            return 0, 0

        lines = [ln.strip() for ln in queue_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not lines:
            return 0, 0

        sent = 0
        remaining: List[str] = []
        for idx, line in enumerate(lines):
            try:
                payload = json.loads(line)
                self.submit_result(payload)
                sent += 1
            except ApiRequestError as e:
                if e.status_code in (400, 401, 403):
                    print(f"  [QUEUE DROP] Invalid queued record ({e.status_code}): {e}", flush=True)
                else:
                    remaining.extend(lines[idx:])
                    break
            except Exception:
                remaining.extend(lines[idx:])
                break

        if remaining:
            tmp_path = queue_path.with_suffix(".tmp")
            tmp_path.write_text("\n".join(remaining) + "\n", encoding="utf-8")
            tmp_path.replace(queue_path)
        else:
            queue_path.unlink(missing_ok=True)

        return sent, len(remaining)
