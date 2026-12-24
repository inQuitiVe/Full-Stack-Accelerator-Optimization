"""
eda_client.py — polling client of the EDA server.

  - Submits a parameter set and gets a job id from the server.
  - Polls the job every POLL_INTERVAL_S seconds.
  - Limits the time a job may RUN (JOB_TIMEOUT_S). Waiting in the server's queue
    behind other jobs does not count: it says nothing about this job.
  - Gives up when the server does not answer for UNREACHABLE_TIMEOUT_S.

A job that failed is returned as a result with `status` and `reason`;
EDAClientError is raised only when the server cannot be reached.
"""

from __future__ import annotations

import hashlib
import json
import logging
import socket
import time
from typing import Any, Dict

logger = logging.getLogger(__name__)

# ── Configuration (override via constructor kwargs) ───────────────────────────
DEFAULT_HOST = "EDA_SERVER_IP"       # Set to actual EDA server hostname or IP
DEFAULT_PORT = 5000
POLL_INTERVAL_S = 15.0               # Seconds between status polls
JOB_TIMEOUT_S = 5400.0               # Running time: a Path 3 job may synthesize, simulate and measure power
UNREACHABLE_TIMEOUT_S = 600.0        # No answer from the server for this long: give up
SOCKET_CONNECT_TIMEOUT_S = 30.0      # Per-connection TCP timeout


class EDAClientError(RuntimeError):
    """Raised when the EDA Client encounters an unrecoverable error."""


# ── Low-level socket communication ───────────────────────────────────────────

def _send_and_receive(
    host: str, port: int, payload: Dict[str, Any], connect_timeout: float
) -> Dict[str, Any]:
    """
    Open a TCP connection, send a newline-terminated JSON payload, receive the
    newline-terminated JSON response, and close the connection.
    """
    message = (json.dumps(payload) + "\n").encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(connect_timeout)
    try:
        sock.connect((host, port))
        sock.sendall(message)

        # Receive until newline
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
            if data.endswith(b"\n"):
                break
        return json.loads(data.decode("utf-8").strip())
    finally:
        sock.close()


# ── Public client function ────────────────────────────────────────────────────

def evaluate_remote(
    params: Dict[str, Any],
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    poll_interval: float = POLL_INTERVAL_S,
    timeout: float = JOB_TIMEOUT_S,
    run_path3: bool = False,
    unreachable_timeout: float = UNREACHABLE_TIMEOUT_S,
) -> Dict[str, Any]:
    """
    Run one hardware evaluation on the EDA server and wait for the result.

    Args:
        params:        hardware parameters (docs/reference.md lists them).
        poll_interval: seconds between two status requests.
        timeout:       seconds the job may be in the state "running".
        run_path3:     False: synthesis (Path 2). True: gate-level simulation and power
                       from its activity (Path 3); the server reuses the netlist of the
                       same design if it is the last one it synthesized and synthesizes
                       it otherwise.
        unreachable_timeout: seconds without any answer after which the server counts as lost.

    Returns:
        {"status": "success", "metrics": {...}, "provenance": {...}} or
        {"status": "error" | "timeout" | "timing_violated", "reason": "...", ...}

    Raises:
        EDAClientError: the server cannot be reached or does not speak the protocol.
    """
    payload: Dict[str, Any] = {"action": "submit", "params": params, "run_path3": bool(run_path3)}
    try:
        submitted = _send_and_receive(host, port, payload, connect_timeout=SOCKET_CONNECT_TIMEOUT_S)
    except OSError as exc:
        raise EDAClientError(f"Cannot connect to EDA Server at {host}:{port}: {exc}") from exc
    except ValueError as exc:
        raise EDAClientError(f"Malformed response from EDA Server on submit: {exc}") from exc

    if submitted.get("status") != "accepted" or "job_id" not in submitted:
        return {"status": "error", "reason": f"Server rejected submit: {submitted}"}

    job = submitted["job_id"]
    logger.info(f"[EDA job {job}] accepted ({'Path 3' if run_path3 else 'Path 2'}); polling every {poll_interval}s.")

    running_since = None
    last_answer = time.monotonic()
    while True:
        time.sleep(poll_interval)
        try:
            answer = _send_and_receive(host, port, {"action": "status", "job_id": job},
                                       connect_timeout=SOCKET_CONNECT_TIMEOUT_S)
        except (OSError, ValueError) as exc:
            silent = time.monotonic() - last_answer
            if silent > unreachable_timeout:
                raise EDAClientError(f"EDA Server at {host}:{port} has not answered for {silent:.0f}s: {exc}") from exc
            logger.warning(f"[EDA job {job}] no answer (retrying): {exc}")
            continue

        last_answer = time.monotonic()
        status = answer.get("status")
        if status == "queued":
            continue
        if status == "running":
            running_since = running_since or last_answer
            if last_answer - running_since > timeout:
                logger.error(f"[EDA job {job}] still running after {timeout}s.")
                return {"status": "timeout", "reason": f"the job was still running after {timeout}s (client limit)"}
            continue
        if status == "success":
            sent = hashlib.sha256(json.dumps(params, sort_keys=True).encode("utf-8")).hexdigest()
            if (answer.get("provenance") or {}).get("params_sha256") != sent:
                return {"status": "error", "reason": f"the reply to job {job} is about another design"}
            logger.info(f"[EDA job {job}] completed.")
        else:
            logger.warning(f"[EDA job {job}] {status}: {answer.get('reason', '')}")
        return answer
