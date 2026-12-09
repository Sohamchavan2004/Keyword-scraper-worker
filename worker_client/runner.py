"""
Server B — Localhost Execution Runner (Dual Process Track: `current` & `serpbear_modified`)
1. Flushes any pending queued results to Server A.
2. Downloads, verifies (SHA-256), and caches the selected Python package from Server A.
3. Installs dependencies from requirements.txt automatically if needed.
4. Fetches keywords one-by-one from Server A's `project_keywords` table (`keywords/next.php`).
5. For `serpbear_modified`, fetches previous successful rank from Server A (`results/previous.php`).
6. Executes using localhost resources, times each keyword, and submits immediately.
"""

import argparse
import datetime
import importlib
import json
import re
import signal
import socket
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

SERVER_B_DIR = Path(__file__).resolve().parent
if str(SERVER_B_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_B_DIR))

from api_client import ServerAClient
from package_manager import PACKAGE_DIR_MAP, ensure_dependencies, sync_and_verify_code


def load_config(config_path: Path) -> Dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {config_path}. Copy config.example.json to config.json and set your API token."
        )
    return json.loads(config_path.read_text(encoding="utf-8"))


def resolve_path(base_dir: Path, raw_path: str) -> Path:
    p = Path(raw_path)
    return p if p.is_absolute() else (base_dir / p).resolve()


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)

    parser = argparse.ArgumentParser(description="Server B — Cloud-Hosted Keyword Ranker Runner")
    parser.add_argument("--config", default=str(SERVER_B_DIR / "config.json"), help="Path to config.json")
    parser.add_argument(
        "--process-type",
        default=None,
        choices=["current", "serpbear_modified"],
        help="Process track to download and execute (default: config.json process_type or 'current')",
    )
    parser.add_argument("--worker-id", default=None, help="Unique worker/VPS identifier (default: hostname)")
    parser.add_argument("--project", default=None, help="Only fetch keywords for this project code")
    parser.add_argument("--limit", type=int, default=0, help="Max keywords to process in this run (0 = unlimited)")
    parser.add_argument("--reset", action="store_true", help="Reset pending queue on Server A before starting")
    parser.add_argument("--version", default=None, help="Pin a specific code version from Server A")
    parser.add_argument("--headless", action="store_true", help="Force headless Chrome mode")
    parser.add_argument("--no-serp-cache", action="store_true", help="Bypass local SERP disk cache")
    parser.add_argument("--offline-cache", action="store_true", help="Allow cached package if Server A is unreachable")
    parser.add_argument("--reinstall-deps", action="store_true", help="Force reinstall of package requirements.txt")
    args = parser.parse_args()

    cfg = load_config(Path(args.config))

    client = ServerAClient(
        base_url=cfg.get("api_base_url") or cfg["server_a_base_url"],
        api_token=cfg["api_token"],
        timeout_sec=int(cfg.get("request_timeout_sec", 20)),
        max_retries=int(cfg.get("max_retries", 3)),
    )

    cache_dir = resolve_path(SERVER_B_DIR, cfg.get("cache_dir", "./.code_cache"))
    queue_path = resolve_path(SERVER_B_DIR, cfg.get("queue_file", "./pending_submissions.jsonl"))
    process_type = str(args.process_type or cfg.get("process_type", "current"))
    raw_worker = str(args.worker_id or cfg.get("worker_id") or socket.gethostname() or "worker")
    worker_id = re.sub(r"[^a-zA-Z0-9._-]", "-", raw_worker)[:100] or "worker"
    max_pages = int(cfg.get("max_pages", 10))
    match_type = str(cfg.get("match_type", "auto"))
    headless = bool(args.headless or cfg.get("headless", False))
    use_serp_cache = False if args.no_serp_cache else bool(cfg.get("use_serp_cache", True))
    stale_minutes = int(cfg.get("stale_claim_minutes", 15))

    # 1. Flush any previously queued submissions
    sent, remaining = client.flush_queue(queue_path)
    if sent or remaining:
        print(f"[Queue] Flushed {sent} pending result(s); {remaining} remaining.", flush=True)

    # 2. Download / verify / unzip Python code package from Server A
    code_version, package_dir = sync_and_verify_code(
        client=client,
        cache_dir=cache_dir,
        process_type=process_type,
        requested_version=args.version,
        allow_offline_cache=args.offline_cache,
    )

    # 3. Install dependencies from the verified package's requirements.txt
    ensure_dependencies(package_dir, force=args.reinstall_deps)

    if args.reset:
        reset_info = client.reset_keywords(process_type=process_type, project=args.project)
        print(f"[Queue] Reset {reset_info.get('reset_count', 0)} keyword(s) for '{process_type}'.", flush=True)

    # Load selected package from the verified cached directory
    if str(package_dir) not in sys.path:
        sys.path.insert(0, str(package_dir))

    pkg_name = PACKAGE_DIR_MAP[process_type]
    rank_checker_mod = importlib.import_module(f"{pkg_name}.rank_checker")
    driver_mod = importlib.import_module(f"{pkg_name}.driver")
    shutdown_mod = importlib.import_module(f"{pkg_name}._shutdown")

    KeywordRankChecker = rank_checker_mod.KeywordRankChecker
    cleanup_all_chrome_sessions = driver_mod.cleanup_all_chrome_sessions

    force_exit = False
    active_keyword_id: Optional[int] = None
    active_submitted = False

    def _release_active_if_unsubmitted():
        nonlocal active_keyword_id, active_submitted
        if active_keyword_id is not None and not active_submitted:
            kw_id = active_keyword_id
            active_keyword_id = None
            try:
                client.release_keyword(keyword_id=kw_id, process_type=process_type)
                print(f"[Queue] Released interrupted keyword id={kw_id} back to pending.", flush=True)
            except Exception as exc:
                print(f"[Queue] Warning: could not release id={kw_id}: {exc}", flush=True)

    def _sigint_handler(sig, frame):
        nonlocal force_exit
        if force_exit:
            print("\n[!] Force exit!", flush=True)
            _release_active_if_unsubmitted()
            cleanup_all_chrome_sessions()
            sys.exit(1)
        force_exit = True
        print("\n\n[!] Ctrl+C detected — will stop after current keyword finishes.", flush=True)
        print("[!] Press Ctrl+C again to force quit immediately.\n", flush=True)
        shutdown_mod.request()

    signal.signal(signal.SIGINT, _sigint_handler)
    cleanup_all_chrome_sessions()

    print(
        f"\n[Runner] Fetching keywords one-by-one from Server A | worker={worker_id} | pkg={pkg_name} v{code_version} | process_type={process_type}",
        flush=True,
    )

    checker: Optional[Any] = None
    active_locale: Optional[Tuple[str, str]] = None
    processed_count = 0

    try:
        while not shutdown_mod.is_requested():
            if args.limit > 0 and processed_count >= args.limit:
                print(f"[Runner] Reached --limit={args.limit}. Stopping.", flush=True)
                break

            item = client.claim_next_keyword(
                process_type=process_type,
                project=args.project,
                worker_id=worker_id,
                stale_minutes=stale_minutes,
            )
            if not item:
                print("[Runner] No more pending keywords on Server A.", flush=True)
                break

            keyword_id = int(item["id"])
            active_keyword_id = keyword_id
            active_submitted = False
            project_code = str(item["project"])
            target_url = str(item["target_url"])
            kw = str(item["keyword"])
            country = str(item.get("country") or "in")
            language = str(item.get("language") or "en")
            today_date = datetime.datetime.now().strftime("%Y-%m-%d")

            previous_rank: Optional[int] = None
            if process_type == "serpbear_modified":
                try:
                    previous_rank = client.get_previous_rank(project_code, kw)
                except Exception as exc:
                    print(f"  [PrevRank] Lookup failed ({exc}); using standard scan.", flush=True)

            if checker is None or active_locale != (country, language):
                if checker is not None:
                    checker.close()
                checker = KeywordRankChecker(
                    max_pages=max_pages,
                    match_type=match_type,
                    country=country,
                    language=language,
                    headless=headless,
                    use_cache=use_serp_cache,
                )
                active_locale = (country, language)

            processed_count += 1
            prev_info = f" prev_rank={previous_rank}" if previous_rank is not None else ""
            print(f"[{project_code}] (#{processed_count}, id={keyword_id}{prev_info}) Checking '{kw}'...", flush=True)
            t0 = time.perf_counter()
            exec_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

            try:
                if process_type == "serpbear_modified":
                    res = checker.check_keyword_rank(
                        kw, target_url, today_date=today_date, previous_rank=previous_rank
                    )
                else:
                    res = checker.check_keyword_rank(kw, target_url, today_date=today_date)

                elapsed = round(time.perf_counter() - t0, 3)

                if shutdown_mod.is_requested():
                    print(f"[{project_code}] Interrupted mid-keyword '{kw}'; skipping submission.", flush=True)
                    break

                found = bool(res.get("found"))
                if found and use_serp_cache and elapsed < 0.05:
                    status = "cached"
                elif found:
                    status = "success"
                else:
                    status = "not_found"

                payload = {
                    "keyword_id": keyword_id,
                    "worker_id": worker_id,
                    "project": project_code,
                    "keyword": kw,
                    "rank": res.get("position") if found else None,
                    "url": res.get("url") if found else None,
                    "time_taken_sec": elapsed,
                    "process_type": process_type,
                    "execution_status": status,
                    "execution_timestamp": exec_ts,
                    "code_version": code_version,
                    "page_number": res.get("page"),
                    "position_on_page": res.get("position_on_page"),
                }
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                elapsed = round(time.perf_counter() - t0, 3)
                payload = {
                    "keyword_id": keyword_id,
                    "worker_id": worker_id,
                    "project": project_code,
                    "keyword": kw,
                    "rank": None,
                    "url": None,
                    "time_taken_sec": elapsed,
                    "process_type": process_type,
                    "execution_status": "error",
                    "execution_timestamp": exec_ts,
                    "code_version": code_version,
                    "error_message": str(exc)[:500],
                }

            ok = client.submit_or_queue(payload, queue_path)
            active_submitted = True
            active_keyword_id = None
            tag = "SUBMITTED" if ok else "QUEUED/FAILED"
            print(
                f"  -> [{tag}] status={payload['execution_status']} rank={payload['rank']} time={payload['time_taken_sec']}s",
                flush=True,
            )
    finally:
        _release_active_if_unsubmitted()
        if checker is not None:
            try:
                checker.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
