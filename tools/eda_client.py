"""Bounded transports for fixed, reviewed LCEDA Pro actions.

No method accepts JavaScript source. Runtime responses are untrusted data and
transport success never implies that a board, netlist, or DRC passed.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
ACTION_DIR = ROOT / "tools" / "eda_actions"
BRIDGE_PORTS = tuple(range(49620, 49630))
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_SCRIPT_BYTES = 256 * 1024
MAX_ARGS_BYTES = 32 * 1024
CLI_CODE_ARGUMENT_LIMIT = 12 * 1024
MAX_ACTION_TIMEOUT_SECONDS = 600
MAX_JSON_DEPTH = 64
READ_ONLY_ACTIONS = frozenset({
                             "inspect_environment", "inspect_project", "inspect_project_by_slug", "inspect_copper", "inspect_component_physical_pads", "capture_target_mounting_holes", "open_project_by_uuid", "open_project_schematic_page", "inspect_reference_library_items", "inspect_project_library_item", "verify_component_library_bindings", "capture_device_library_sources", "probe_device_package_by_uuid", "search_device_library_exact_names", "capture_library_mapping_sources", "capture_pcb_component_snapshot", "capture_schematic_pin_snapshot", "capture_native_netlist", "capture_pcb_live_model", "capture_schematic_live_pins", "export_connectivity", "inspect_drc", "inspect_source_stability", "inspect_ratlines",
                             "inspect_import_diagnostics", "verify_board_outline",
})
DRAWING_ACTIONS = frozenset({"focus_working_copy", "drawing_state", "apply_drawing_batch", "export_drawing_copy",
                             "start_auto_route", "auto_route_status", "cancel_auto_route", "open_project_pcb",
                             "auto_layout_board",
                             "start_native_auto_layout", "native_auto_layout_status",
                             "start_auto_layout_job", "auto_layout_job_status",
                             "set_test_board_copper_layers",
                             "copy_test_board_outline",
                             "create_empty_pcb_for_schematic_only_board",
                             "mark_rp2040_source_no_connect",
                             "create_exact_project_device",
                             "rebuild_copper_regions",
                             "rebuild_one_copper_pour",
                             "create_gui_pcb_copy", "delete_gui_pcb_copy", "export_manufacturing",
                             "import_reference_project", "create_board_from_schematic", "initialize_layout_board",
                              "associate_reference_layout_board", "register_visual_layout_target", "verify_imported_board",
                              "import_local_epro2", "import_local_kicad_zip", "import_cloud_epro2"})
RP2040_LOCAL_KICAD_ARCHIVE_RELATIVE = Path(
    "local/board-challenges/sources/rp2040-minimal-pro-global-label-compat-v3.zip"
)
RP2040_LOCAL_KICAD_ARCHIVE_SHA256 = "a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c"

ACTION_ARGUMENTS = {
    "focus_working_copy": {"pcb_uuid": str, "expected_project_uuid": str},
    "drawing_state": {"pcb_uuid": str, "expected_project_uuid": str},
    "verify_board_outline":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,
        "outline_primitive_id":str,"outline_points_mil":list,"outline_width_mil":float},
    "auto_layout_board":{"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"attempt_id":str},
    "start_native_auto_layout":{"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"attempt_id":str},
    "native_auto_layout_status":{"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"job_id":str},
    "start_auto_layout_job":{"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"attempt_id":str},
    "auto_layout_job_status":{"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"job_id":str},
    "set_test_board_copper_layers":{"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"attempt_id":str},
    "copy_test_board_outline":{"source_pcb_uuid":str,"source_schematic_uuid":str,"pcb_uuid":str,
                                "target_schematic_uuid":str,"expected_project_uuid":str,
                                "expected_target_source_sha256":str,"attempt_id":str},
    "create_empty_pcb_for_schematic_only_board":{"expected_project_uuid":str,"board_name":str,
                                "schematic_uuid":str,"page_uuid":str,"attempt_id":str},
    "mark_rp2040_source_no_connect":{"expected_project_uuid":str,"board_name":str,"pcb_uuid":str,
                                "schematic_uuid":str,"page_uuid":str,"source_sha256":str,"attempt_id":str},
    "rebuild_copper_regions": {"pcb_uuid": str, "expected_project_uuid": str,
                               "expected_source_sha256": str, "attempt_id": str},
    "rebuild_one_copper_pour": {"pcb_uuid": str, "expected_project_uuid": str,
                                "expected_source_sha256": str, "expected_non_pour_sha256": str,
                                "pour_id": str, "expected_layer": int, "expected_net": str, "attempt_id": str},
    "apply_drawing_batch": {"pcb_uuid": str, "expected_project_uuid": str, "expected_source_sha256": str,
                            "plan_id": str, "operations": list, "constraints": dict,
                            "operation_profile": str, "placement_candidate_id": str,
                            "expected_component_ids": list},
    "export_drawing_copy": {"pcb_uuid": str, "expected_project_uuid": str, "expected_source_sha256": str,"artifact_path":str},
    "export_manufacturing": {"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"artifact_directory":str},
    "import_reference_project": {"source_path":str,"project_slug":str,"project_friendly_name":str,"file_type":str,"destination":str},
    "import_local_epro2":{"source_path":str,"project_directory":str,"expected_source_sha256":str},
    "import_local_kicad_zip":{"source_path":str,"project_directory":str,"expected_source_sha256":str},
    "import_cloud_epro2":{"source_path":str,"expected_source_sha256":str,"project_slug":str,"project_friendly_name":str},
    "create_board_from_schematic": {"expected_project_uuid":str,"source_board_name":str,"source_pcb_uuid":str,"schematic_uuid":str,
                                     "expected_component_count":int,"expected_schematic_component_count":int,
                                     "expected_pin_count":int,"expected_connectivity_signature_sha256":str},
    "verify_imported_board": {"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,
                              "source_board_name":str,"source_pcb_uuid":str,"source_schematic_uuid":str,
                              "layout_board_name":str,"layout_schematic_uuid":str,
                              "expected_enabled_signal_layer_ids":list},
    "initialize_layout_board": {"expected_project_uuid":str,"source_board_name":str,"source_pcb_uuid":str,"source_schematic_uuid":str,
                                "layout_board_name":str,"layout_pcb_uuid":str,"layout_schematic_uuid":str,
                                "expected_component_count":int,"expected_pin_count":int,"expected_connectivity_signature_sha256":str},
    "associate_reference_layout_board":{"expected_project_uuid":str,"source_board_name":str,"source_pcb_uuid":str,
                                "source_schematic_uuid":str,"layout_pcb_uuid":str,"layout_schematic_uuid":str},
    "register_visual_layout_target":{"expected_project_uuid":str,"source_board_name":str,"source_pcb_uuid":str,
                                "layout_board_name":str,"layout_pcb_uuid":str},
    "start_auto_route": {"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"routing_nets":list,"layers":list},
    "auto_route_status": {"pcb_uuid":str,"expected_project_uuid":str,"expected_source_sha256":str,"job_id":str},
    "cancel_auto_route": {"pcb_uuid":str,"expected_project_uuid":str,"job_id":str},
    "open_project_pcb": {"pcb_uuid":str,"expected_project_uuid":str},
    "create_gui_pcb_copy":{"source_pcb_uuid":str,"expected_project_uuid":str},
    "delete_gui_pcb_copy":{"source_pcb_uuid":str,"source_schematic_uuid":str,"expected_project_uuid":str,
                            "copy_board_name":str,"copy_pcb_uuid":str,"copy_schematic_uuid":str,
                            "additional_test_documents":list},
    "inspect_environment": {"expected_document_uuid": str},
    "inspect_import_diagnostics": {},
    "inspect_copper": {"pcb_uuid": str, "expected_project_uuid": str, "pour_id": str},
    "inspect_component_physical_pads":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,"designators":list},
    "capture_target_mounting_holes":{"expected_project_uuid":str,"expected_document_uuid":str,
        "pcb_uuid":str,"board_name":str,"schematic_uuid":str},
    "open_project_by_uuid": {"expected_project_uuid": str},
    "inspect_project": {"expected_project_uuid": str, "expected_document_uuid": str},
    "inspect_project_by_slug": {"project_slug":str},
    "open_project_schematic_page":{"expected_project_uuid":str,"board_name":str,"pcb_uuid":str,"schematic_uuid":str,"page_uuid":str},
    "inspect_reference_library_items":{"device_uuid":str,"footprint_uuid":str},
    "inspect_project_library_item":{"library_uuid":str,"device_uuid":str,"footprint_uuid":str},
    "verify_component_library_bindings":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,"pairs":list},
    "capture_device_library_sources":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,
                                      "artifact_directory":str,"device_uuids":list},
    "probe_device_package_by_uuid":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,"device_uuid":str,
                                    "scope":str},
    "search_device_library_exact_names":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,
        "library_uuid":str,"queries":list},
    "create_exact_project_device":{"expected_project_uuid":str,"pcb_uuid":str,"source_device_uuid":str,
        "device_name":str,"symbol_uuid":str,"symbol_library_uuid":str,"symbol_lookup_library_uuid":str,
        "symbol_type":int,"footprints":list},
    "capture_pcb_component_snapshot":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,"artifact_path":str},
    "capture_schematic_pin_snapshot":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,
                                      "schematic_uuid":str,"page_uuid":str,"board_name":str,"artifact_path":str},
    "capture_native_netlist":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str},
    "capture_pcb_live_model":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str},
    "capture_schematic_live_pins":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,
                                   "board_name":str,"schematic_uuid":str,"page_uuid":str},
    "capture_library_mapping_sources":{"expected_project_uuid":str,"expected_document_uuid":str,"pcb_uuid":str,"pairs":list},
    "inspect_source_stability":{"expected_document_uuid":str,"expected_project_uuid":str},
    "inspect_ratlines":{"pcb_uuid":str,"expected_document_uuid":str,"expected_project_uuid":str},
    "export_connectivity": {
        "pcb_uuid": str, "expected_project_uuid": str, "expected_document_uuid": str,
        "component_offset": int, "limit": int, "pad_offset": int, "artifact_path": str,
    },
    "inspect_drc": {
        "pcb_uuid": str, "expected_project_uuid": str, "expected_document_uuid": str,
        "run": bool,
    },
}


class EdaClientError(ValueError):
    """Invalid client configuration or action arguments, without raw tool data."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_available_pipe_bytes(pipe, limit: int) -> bytes | None:
    """Read only bytes already available, returning None while a pipe is idle."""
    try:
        descriptor = pipe.fileno()
    except (AttributeError, OSError, ValueError):
        block = pipe.read(limit)
        return block
    if os.name == "nt":
        try:
            import ctypes
            import msvcrt
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            peek_named_pipe = kernel32.PeekNamedPipe
            peek_named_pipe.argtypes = [
                wintypes.HANDLE,
                wintypes.LPVOID,
                wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.DWORD),
            ]
            peek_named_pipe.restype = wintypes.BOOL
            available = wintypes.DWORD()
            success = peek_named_pipe(
                msvcrt.get_osfhandle(descriptor), None, 0, None,
                ctypes.byref(available), None,
            )
            if not success:
                return b""
            if available.value == 0:
                return None
            return os.read(descriptor, min(limit, available.value))
        except (AttributeError, OSError, ValueError):
            return b""
    try:
        readable, _, _ = select.select([descriptor], [], [], 0)
        if not readable:
            return None
        return os.read(descriptor, limit)
    except (OSError, ValueError):
        return b""


def _reject_constant(_token: str):
    raise EdaClientError("Non-finite JSON values are unsupported.")


def _strict_json(data: bytes) -> Any:
    try:
        value = json.loads(data.decode("utf-8-sig"), parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise EdaClientError("Response is not a complete UTF-8 JSON document.") from exc
    stack = [(value, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise EdaClientError("JSON response nesting exceeds the local limit.")
        if isinstance(node, float) and not math.isfinite(node):
            raise EdaClientError("Non-finite JSON values are unsupported.")
        if isinstance(node, dict):
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
    return value


def _safe_value(value: Any) -> Any:
    """Retain useful JSON data while suppressing credential-bearing fields/logs."""
    if isinstance(value, dict):
        output = {}
        for key, child in value.items():
            normalized = re.sub(r"[^a-z]", "", key.casefold())
            if normalized in {"logs", "stdout", "stderr", "stack", "stacktrace"}:
                continue
            if any(token in normalized for token in ("password", "secret", "token", "apikey", "authorization", "cookie", "credential")):
                output[key] = "[redacted]"
            else:
                output[key] = _safe_value(child)
        return output
    if isinstance(value, list):
        return [_safe_value(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"\b(?:sk|pk)-[A-Za-z0-9_-]{12,}", "[redacted]", value)
        value = re.sub(r"(?i)\bBearer\s+[^\s,;]+", "Bearer [redacted]", value)
        value = re.sub(r"(?i)(https?://)[^/@\s]+:[^/@\s]+@", r"\1[redacted]@", value)
        value = re.sub(r"(?i)\b(api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,;&]+", r"\1=[redacted]", value)
    return value


def _outcome(status: str, backend: str, *, transport_ok: bool = False,
             business_status: str = "unknown", value: Any = None, reason: str | None = None,
             evidence: dict | None = None) -> dict:
    result = {
        "status": status, "backend": backend, "transport_ok": transport_ok,
        "business_status": business_status, "value": _safe_value(value),
        "evidence": evidence or {},
    }
    if reason:
        result["reason"] = reason
    return result


def _business(value: Any) -> tuple[str, str]:
    """Interpret only explicit business markers; unknown objects remain unknown."""
    if not isinstance(value, dict):
        return "unknown", "unknown"
    status = value.get("status")
    if status == "started" and value.get("ok") is True:
        return "started", "in_progress"
    if isinstance(status, str) and status in {"unsupported", "unavailable", "mismatch", "target_mismatch", "rejected", "error", "failed"}:
        return ("error" if status == "failed" else status), ("failed" if status in {"error", "failed", "mismatch", "target_mismatch", "rejected"} else "unknown")
    if value.get("ok") is False or value.get("success") is False:
        return "error", "failed"
    if status is not None and (not isinstance(status, str) or status not in
            {"ok", "available", "completed", "observed", "fresh_board_ready", "reopen_verified", "imported_pending_validation"}):
        return "unknown", "unknown"
    if status == "observed" and value.get("ok") is True:
        return "observed", "observed"
    if status in {"fresh_board_ready", "reopen_verified"} and value.get("ok") is True:
        return status, "ok"
    if status=="imported_pending_validation" and value.get("ok") is True:
        return status,"in_progress"
    if isinstance(status, str) and status in {"ok", "available", "completed", "fresh_board_ready", "reopen_verified"} or value.get("ok") is True or value.get("success") is True:
        return "ok", "ok"
    return "unknown", "unknown"


def _loopback_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 300:
        raise EdaClientError("bridge_url must be a short loopback HTTP URL.")
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise EdaClientError("Invalid loopback bridge URL.") from exc
    if (parts.scheme not in {"http", "https"} or parts.username is not None or parts.password is not None
            or parts.path not in {"", "/"} or parts.query or parts.fragment or not host):
        raise EdaClientError("Bridge URL must be a loopback origin without credentials, path, or query.")
    if host.casefold() == "localhost":
        host = "127.0.0.1"  # Never rely on arbitrary name resolution for the bridge.
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise EdaClientError("Only literal loopback IP addresses are supported.") from exc
    if not address.is_loopback:
        raise EdaClientError("Non-loopback bridge URLs are not allowed.")
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    if not 1 <= port <= 65535:
        raise EdaClientError("Invalid loopback bridge port.")
    formatted_host = f"[{address}]" if address.version == 6 else str(address)
    return f"{parts.scheme}://{formatted_host}:{port}"


class EdaClient:
    def __init__(self, executable: str | Path | None = None, bridge_url: str | None = None,
                 timeout: float = 10, *, action_dir: str | Path | None = None,
                 allow_drc_run: bool = False, allow_drawing: bool = False):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= MAX_ACTION_TIMEOUT_SECONDS:
            raise EdaClientError(f"timeout must be a finite number between 0 and {MAX_ACTION_TIMEOUT_SECONDS} seconds.")
        self.timeout = float(timeout)
        self.executable = str(executable) if executable is not None else (shutil.which("lceda-pro") or shutil.which("easyeda-pro"))
        if self.executable is not None and (not self.executable or any(c in self.executable for c in "\x00\r\n")):
            raise EdaClientError("Invalid CLI executable argument.")
        if self.executable is not None and Path(self.executable).suffix.casefold() in {".cmd", ".bat", ".ps1"}:
            raise EdaClientError("Shell wrapper executables are not supported; use the official CLI executable.")
        self.bridge_url = _loopback_url(bridge_url) if bridge_url is not None else None
        self.action_dir = Path(action_dir) if action_dir is not None else ACTION_DIR
        self.allow_drc_run = allow_drc_run is True
        self.allow_drawing = allow_drawing is True
        self._selected_bridge: str | None = None
        self._known_sessions: dict[str, str] = {}
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _run_cli(self, arguments: list[str], operation: str, *, timeout_seconds: float | None = None) -> dict:
        evidence = {"operation": operation}
        budget = self.timeout if timeout_seconds is None else timeout_seconds
        if (isinstance(budget, bool) or not isinstance(budget, (int, float)) or
                not math.isfinite(budget) or not 0 < budget <= MAX_ACTION_TIMEOUT_SECONDS):
            raise EdaClientError(f"CLI action timeout must be finite and between 0 and {MAX_ACTION_TIMEOUT_SECONDS} seconds.")
        if self.executable is None:
            return _outcome("unavailable", "cli", reason="CLI executable was not found on PATH.", evidence=evidence)
        try:
            process = subprocess.Popen(
                [self.executable, *arguments], shell=False, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        except (OSError, ValueError):
            return _outcome("unavailable", "cli", reason="The configured CLI could not be executed.", evidence=evidence)
        buffers = {"stdout": bytearray(), "stderr": bytearray()}
        total = [0]
        lock = threading.Lock()
        overflow = threading.Event()
        process_done = threading.Event()

        def read_pipe(name, pipe):
            try:
                while True:
                    block = _read_available_pipe_bytes(pipe, 65536)
                    if block is None:
                        if process_done.is_set():
                            break
                        process_done.wait(0.01)
                        continue
                    if not block:
                        break
                    with lock:
                        total[0] += len(block)
                        if total[0] > MAX_OUTPUT_BYTES:
                            overflow.set()
                        else:
                            buffers[name].extend(block)
                    if overflow.is_set():
                        try:
                            process.kill()
                        except OSError:
                            pass
                        break
            except (OSError, ValueError):
                pass

        readers = [threading.Thread(target=read_pipe, args=(name, pipe), daemon=True)
                   for name, pipe in (("stdout", process.stdout), ("stderr", process.stderr))]
        for thread in readers:
            thread.start()
        try:
            exit_code = process.wait(timeout=budget)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
            process_done.set()
            for thread in readers:
                thread.join(timeout=0.2)
            return _outcome("timeout", "cli", reason="CLI exceeded the bounded execution timeout.", evidence=evidence)
        process_done.set()
        for thread in readers:
            thread.join(timeout=0.2)
        if any(thread.is_alive() for thread in readers):
            return _outcome("unsupported", "cli", reason="CLI output streams did not close within the local limit.", evidence=evidence)
        for pipe in (process.stdout, process.stderr):
            try:
                pipe.close()
            except OSError:
                pass
        evidence["exit_code"] = exit_code
        if overflow.is_set():
            return _outcome("rejected", "cli", reason="CLI output exceeded the local byte limit.", evidence=evidence)
        if exit_code != 0:
            return _outcome("error", "cli", reason="CLI returned a nonzero process exit code.", evidence=evidence)
        if not buffers["stdout"].strip():
            return _outcome("unsupported", "cli", reason="CLI exited without a JSON stdout result; execution is not confirmed.", evidence=evidence)
        try:
            envelope = _strict_json(bytes(buffers["stdout"]))
        except EdaClientError:
            return _outcome("unsupported", "cli", reason="CLI did not return one complete JSON result envelope.", evidence=evidence)
        if not isinstance(envelope, dict) or not isinstance(envelope.get("ok"), bool):
            return _outcome("unsupported", "cli", reason="CLI JSON did not match the official ok/value envelope.", evidence=evidence)
        if envelope["ok"] is False:
            return _outcome("error", "cli", transport_ok=True, business_status="failed",
                            reason="The CLI envelope reported failure.", evidence=evidence)
        if "value" not in envelope:
            return _outcome("unknown", "cli", transport_ok=True,
                            reason="CLI reported ok without a value; business result is unknown.", evidence=evidence)
        return _outcome("ok", "cli", transport_ok=True, value=envelope["value"], evidence=evidence)

    def _http_json(self, origin: str, path: str, *, payload: dict | None = None, timeout: float | None = None) -> dict:
        # Internal callers use only these known routes; do not expose URL/path/code input.
        if path not in {"/health", "/eda-windows", "/execute"}:
            raise EdaClientError("Unsupported bridge route.")
        origin = _loopback_url(origin)
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") if payload is not None else None
        request = Request(origin + path, data=encoded, method="POST" if encoded is not None else "GET",
                          headers={"Content-Type": "application/json", "Accept": "application/json"})
        evidence = {"route": path, "origin": origin}
        budget = timeout or self.timeout
        started = time.monotonic()
        try:
            with self._opener.open(request, timeout=budget) as response:
                if response.status != 200:
                    return _outcome("error", "bridge", reason="Bridge returned a non-success HTTP status.", evidence=evidence)
                chunks, received = [], 0
                while True:
                    remaining = budget - (time.monotonic() - started)
                    if remaining <= 0:
                        raise TimeoutError()
                    sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                    if sock is not None:
                        sock.settimeout(remaining)
                    block = response.read(min(65536, MAX_OUTPUT_BYTES + 1 - received))
                    if not block:
                        break
                    chunks.append(block)
                    received += len(block)
                    if received > MAX_OUTPUT_BYTES:
                        break
                raw = b"".join(chunks)
        except HTTPError as exc:
            status = "rejected" if 300 <= exc.code < 400 else "error"
            return _outcome(status, "bridge", reason="Bridge redirect refused." if status == "rejected" else "Bridge request failed.", evidence=evidence)
        except (TimeoutError, OSError, URLError):
            return _outcome("unavailable", "bridge", reason="The loopback bridge could not be reached.", evidence=evidence)
        if len(raw) > MAX_OUTPUT_BYTES:
            return _outcome("rejected", "bridge", reason="Bridge response exceeded the local byte limit.", evidence=evidence)
        try:
            value = _strict_json(raw)
        except EdaClientError:
            return _outcome("unsupported", "bridge", reason="Bridge returned an incomplete or unsupported JSON document.", evidence=evidence)
        return _outcome("ok", "bridge", transport_ok=True, value=value, evidence=evidence)

    def _bridge_probe(self, origin: str) -> dict:
        result = self._http_json(origin, "/health", timeout=min(self.timeout, 1))
        if result["status"] != "ok":
            return result
        value = result["value"]
        if not isinstance(value, dict) or value.get("service") != "easyeda-bridge":
            return _outcome("unsupported", "bridge", transport_ok=True,
                            reason="Loopback service identity did not match easyeda-bridge.", evidence=result["evidence"])
        connected = value.get("edaConnected")
        result["status"] = "available" if connected is True else "unavailable" if connected is False else "unknown"
        result["business_status"] = "ok" if connected is True else "unknown"
        result["value"] = {k: value.get(k) for k in ("service", "edaConnected", "edaWindowCount", "activeWindowId")}
        return result

    def probe(self) -> dict:
        """Probe only the official CLI doctor and known loopback bridge health routes."""
        cli = self._run_cli(["doctor"], "doctor")
        if cli["status"] == "ok":
            value = cli["value"]
            connected = value.get("connected") if isinstance(value, dict) else None
            cli["status"] = "available" if connected is True else "unavailable" if connected is False else "unknown"
            cli["business_status"] = "ok" if connected is True else "unknown"
        candidates = [self.bridge_url] if self.bridge_url else [f"http://127.0.0.1:{p}" for p in BRIDGE_PORTS]
        bridges = [self._bridge_probe(origin) for origin in candidates]
        connected_bridges = [b for b in bridges if b["status"] == "available"]
        if connected_bridges:
            self._selected_bridge = connected_bridges[0]["evidence"]["origin"]
        bridge = connected_bridges[0] if connected_bridges else next((b for b in bridges if b["transport_ok"]), bridges[0])
        return {
            "status": "available" if cli["status"] == "available" or bridge["status"] == "available" else "unavailable",
            "backends": {"cli": cli, "bridge": bridge},
            "capabilities": {
                "list_sessions": cli["status"] == "available" or bridge["status"] == "available",
                "fixed_scripts": sorted(READ_ONLY_ACTIONS) if cli["status"] == "available" or bridge["status"] == "available" else [],
                "arbitrary_code": False, "writes": self.allow_drawing, "drc_run_enabled": self.allow_drc_run,
                "runtime_apis_verified": False,
            },
            "policy": "No application startup, installation, project opening, selection or writes are performed.",
        }

    def list_sessions(self) -> dict:
        """Read CLI sessions and verified bridge windows without selecting a target."""
        # Session identities are ephemeral; discard mappings absent from a later
        # listing before rebuilding the transport routing table.
        self._known_sessions = {}
        sessions = []
        cli = self._run_cli(["session", "list"], "session.list")
        if (cli.get("status")=="unsupported" and
                cli.get("reason")=="CLI output streams did not close within the local limit."):
            cli = self._run_cli(["session", "list"], "session.list_retry")
        if cli["status"] == "ok":
            if isinstance(cli["value"], list) and all(isinstance(x, dict) and isinstance(x.get("sessionId"), str) for x in cli["value"]):
                for item in cli["value"]:
                    sid = item["sessionId"]
                    sessions.append({"session_id": sid, "backend": "cli", **{k: item.get(k) for k in ("title", "status", "origin", "headless")}})
                    self._known_sessions[sid] = "cli"
                cli["business_status"] = "ok"
            else:
                cli["status"] = "unknown"
                cli["reason"] = "CLI session value did not match the documented list schema."
        origins = [self._selected_bridge] if self._selected_bridge else ([self.bridge_url] if self.bridge_url else [])
        bridge = _outcome("unavailable", "bridge", reason="No verified loopback bridge was selected; run probe first.")
        for origin in origins:
            bridge = self._bridge_probe(origin)
            if bridge["status"] != "available":
                continue
            bridge = self._http_json(origin, "/eda-windows")
            windows = bridge["value"].get("windows") if isinstance(bridge.get("value"), dict) else None
            if bridge["status"] == "ok" and isinstance(windows, list) and all(isinstance(w, dict) and isinstance(w.get("windowId"), str) for w in windows):
                for window in windows:
                    sid = window["windowId"]
                    sessions.append({"session_id": sid, "backend": "bridge", "connected": window.get("connected"), "active": window.get("active")})
                    self._known_sessions[sid] = "bridge"
                bridge["business_status"] = "ok"
            elif bridge["status"] == "ok":
                bridge["status"] = "unknown"
                bridge["reason"] = "Bridge windows did not match the documented schema."
        return {"status": "ok" if cli["status"] == "ok" or bridge["status"] == "ok" else "unavailable",
                "sessions": sessions, "backends": {"cli": cli, "bridge": bridge}}

    def _action_script(self, action: str, args: Any) -> tuple[str, dict, str]:
        if not isinstance(action, str) or action not in READ_ONLY_ACTIONS | DRAWING_ACTIONS:
            raise EdaClientError("Action is not in the fixed read-only allowlist.")
        if action in DRAWING_ACTIONS and not self.allow_drawing:
            raise EdaClientError("Drawing actions require a managed working copy.")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise EdaClientError("Action arguments must be a JSON object.")
        schema = ACTION_ARGUMENTS[action]
        if set(args) - set(schema):
            raise EdaClientError("Action contains unsupported argument keys.")
        for key, value in args.items():
            if type(value) is not schema[key]:
                raise EdaClientError("Action argument types did not match the fixed schema.")
            if isinstance(value, str) and (not value or len(value) > 256 or any(ord(c) < 32 for c in value)):
                raise EdaClientError("Action identity arguments must be short nonempty strings.")
            if type(value) is int and (value < 0 or value > 1000000):
                raise EdaClientError("Action offset arguments must remain in 0..1000000.")
        if action == "focus_working_copy" and set(args) not in (
            set(), {"pcb_uuid", "expected_project_uuid"}
        ):
            raise EdaClientError(
                "Working-copy focus requires either no document target or an exact PCB/project pair."
            )
        if action in {"export_connectivity", "inspect_drc", "inspect_ratlines", "capture_pcb_component_snapshot", "capture_schematic_pin_snapshot"}:
            if any(not args.get(key) for key in ("pcb_uuid", "expected_project_uuid", "expected_document_uuid")):
                raise EdaClientError("This action requires explicit PCB, project and document UUIDs.")
        if action=="inspect_component_physical_pads":
            identities=args.get("designators")
            if (any(not args.get(key) for key in ("expected_project_uuid","expected_document_uuid","pcb_uuid")) or
                    args.get("expected_document_uuid")!=args.get("pcb_uuid") or not isinstance(identities,list) or
                    not 1<=len(identities)<=16 or len(set(identities))!=len(identities) or
                    any(not isinstance(ref,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*",ref) for ref in identities)):
                raise EdaClientError("Physical-pad inspection requires an exact focused PCB and 1..16 unique literal designators.")
        if action=="export_connectivity" and not args.get("artifact_path"):
            raise EdaClientError("Native netlist export requires a managed local path.")
        if action in {"capture_pcb_component_snapshot","capture_schematic_pin_snapshot"} and not args.get("artifact_path"):
            raise EdaClientError("EDA snapshot capture requires a managed local artifact path.")
        if action == "inspect_source_stability" and any(not args.get(k) for k in ("expected_document_uuid","expected_project_uuid")):
            raise EdaClientError("Source stability requires explicit project and document UUIDs.")
        if action in {"drawing_state", "apply_drawing_batch", "open_project_pcb", "export_manufacturing"} and any(not args.get(k) for k in ("pcb_uuid", "expected_project_uuid")):
            raise EdaClientError("Drawing requires PCB and project UUIDs.")
        if action=="open_project_schematic_page" and any(not args.get(k) for k in ACTION_ARGUMENTS[action]):
            raise EdaClientError("Opening a schematic page requires exact Board/project/document identities.")
        if action == "open_project_by_uuid" and not args.get("expected_project_uuid"):
            raise EdaClientError("Opening a project requires its exact project UUID.")
        if action == "create_empty_pcb_for_schematic_only_board":
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            if (not valid_uuid(args.get("expected_project_uuid")) or
                    not isinstance(args.get("board_name"),str) or not args["board_name"].strip() or
                    not valid_uuid(args.get("schematic_uuid")) or not valid_uuid(args.get("page_uuid")) or
                    not isinstance(args.get("attempt_id"),str) or
                    not re.fullmatch(r"[0-9a-f]{32}",args["attempt_id"],re.IGNORECASE)):
                raise EdaClientError("Schematic-only PCB creation requires exact project, Board, SCH, page, and attempt identities.")
        if action == "mark_rp2040_source_no_connect":
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            if (not valid_uuid(args.get("expected_project_uuid")) or
                    not valid_uuid(args.get("pcb_uuid")) or
                    not valid_uuid(args.get("schematic_uuid")) or
                    not valid_uuid(args.get("page_uuid")) or
                    not isinstance(args.get("board_name"),str) or not args["board_name"].strip() or
                    args.get("source_sha256")!="b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25" or
                    not isinstance(args.get("attempt_id"),str) or
                    not re.fullmatch(r"[0-9a-f]{32}",args["attempt_id"],re.IGNORECASE)):
                raise EdaClientError("Source No-Connect action requires the exact RP2040 source digest and bounded native identities.")
        if action=="probe_device_package_by_uuid":
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            if (not valid_uuid(args.get("expected_project_uuid")) or
                    not valid_uuid(args.get("expected_document_uuid")) or
                    args.get("expected_document_uuid")!=args.get("pcb_uuid") or
                    not valid_uuid(args.get("pcb_uuid")) or not valid_uuid(args.get("device_uuid"))):
                raise EdaClientError("Device package probe requires exact project, focused PCB, and Device UUIDs.")
            if args.get("scope") not in (None,"project_only"):
                raise EdaClientError("Device package probe scope must be project_only when specified.")
        if action=="create_exact_project_device":
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            footprints=args.get("footprints")
            if (not valid_uuid(args.get("expected_project_uuid")) or not valid_uuid(args.get("pcb_uuid")) or
                    not valid_uuid(args.get("source_device_uuid")) or not valid_uuid(args.get("symbol_uuid")) or
                    not (valid_uuid(args.get("symbol_library_uuid")) or args.get("symbol_library_uuid")=="project") or
                    not (valid_uuid(args.get("symbol_lookup_library_uuid")) or args.get("symbol_lookup_library_uuid")=="project") or
                    type(args.get("symbol_type")) is not int or
                    not isinstance(args.get("device_name"),str) or not re.fullmatch(r"G1_SOURCE_[A-Z0-9_]+",args["device_name"]) or
                    not isinstance(footprints,list) or not 1<=len(footprints)<=16 or
                    any(not isinstance(row,dict) or set(row)!={"uuid","library_uuid","lookup_library_uuid","is_primary"} or
                        not valid_uuid(row.get("uuid")) or not valid_uuid(row.get("library_uuid")) or
                        not (valid_uuid(row.get("lookup_library_uuid")) or row.get("lookup_library_uuid")=="project") or
                        type(row.get("is_primary")) is not bool for row in footprints) or
                    sum(row.get("is_primary") is True for row in footprints)!=1):
                raise EdaClientError("Project Device creation requires bounded exact source association identities and one primary footprint.")
        if action=="search_device_library_exact_names":
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            valid_property_keys={"supplierId","partCode","partNumber","value","name","symbolName","footprintName"}
            queries=args.get("queries")
            if (not all(valid_uuid(args.get(key)) for key in ("expected_project_uuid","expected_document_uuid","pcb_uuid")) or
                    not (valid_uuid(args.get("library_uuid")) or args.get("library_uuid")=="project") or
                    args.get("expected_document_uuid")!=args.get("pcb_uuid") or
                    not isinstance(queries,list) or not 1<=len(queries)<=24 or
                    any(not isinstance(query,dict) or set(query)-{"device_uuid","device_name","symbol_uuid","footprint_uuids","search_properties"} or
                        not valid_uuid(query.get("device_uuid")) or not valid_uuid(query.get("symbol_uuid")) or
                        not isinstance(query.get("device_name"),str) or not query["device_name"] or len(query["device_name"])>256 or
                        not isinstance(query.get("footprint_uuids"),list) or not 1<=len(query["footprint_uuids"])<=16 or
                        any(not valid_uuid(value) for value in query["footprint_uuids"]) or
                        ("search_properties" in query and (not isinstance(query["search_properties"],list) or
                            not 1<=len(query["search_properties"])<=5 or any(not isinstance(item,dict) or set(item)!={"key","value"} or
                                item.get("key") not in valid_property_keys or not isinstance(item.get("value"),str) or
                                not item["value"] or len(item["value"])>256 for item in query["search_properties"])))
                        for query in queries)):
                raise EdaClientError("Exact Device library search requires bounded source identities and one library UUID.")
        if action == "create_board_from_schematic" and any(not args.get(k) for k in ("expected_project_uuid","source_board_name","source_pcb_uuid","schematic_uuid")):
            raise EdaClientError("A source Board, PCB, schematic, and project identity are required.")
        if action=="create_board_from_schematic" and (
                type(args.get("expected_component_count")) is not int or not 1<=args["expected_component_count"]<=1000 or
                type(args.get("expected_schematic_component_count")) is not int or
                not args["expected_component_count"]<=args["expected_schematic_component_count"]<=1000 or
                type(args.get("expected_pin_count")) is not int or not 1<=args["expected_pin_count"]<=100000 or
                not re.fullmatch(r"[0-9a-f]{64}",args.get("expected_connectivity_signature_sha256",""))):
            raise EdaClientError("Schematic import requires separate physical Board and full SCH component counts, the exact pin count, and connectivity signature.")
        if action=="verify_imported_board" and (any(not args.get(key) for key in (
                "expected_project_uuid","expected_document_uuid","pcb_uuid","source_board_name","source_pcb_uuid",
                "source_schematic_uuid","layout_board_name","layout_schematic_uuid")) or
                args.get("expected_document_uuid")!=args.get("pcb_uuid")):
            raise EdaClientError("Reopen verification requires exact source/layout identities and the focused layout PCB.")
        if action=="verify_imported_board" and "expected_enabled_signal_layer_ids" in args:
            layer_ids=args["expected_enabled_signal_layer_ids"]
            if (not isinstance(layer_ids,list) or not 2<=len(layer_ids)<=8 or
                    any(type(layer_id) is not int or not 0<=layer_id<=1000000 for layer_id in layer_ids) or
                    len(set(layer_ids))!=len(layer_ids)):
                raise EdaClientError("Expected enabled SIGNAL layer IDs must be a unique bounded integer array.")
        if action=="verify_board_outline":
            points=args.get("outline_points_mil")
            if (any(not args.get(key) for key in ("expected_project_uuid","expected_document_uuid","pcb_uuid","outline_primitive_id")) or
                    args.get("expected_document_uuid")!=args.get("pcb_uuid") or
                    not re.fullmatch(r"[0-9a-f]{16,64}",args.get("outline_primitive_id",""),re.IGNORECASE) or
                    not isinstance(points,list) or not 5<=len(points)<=64 or
                    any(not isinstance(point,list) or len(point)!=2 or
                        any(type(value) not in {int,float} or not math.isfinite(value) or abs(value)>1_000_000 for value in point)
                        for point in points) or points[0]!=points[-1] or
                    type(args.get("outline_width_mil")) is not float or
                    not 0.1<=args["outline_width_mil"]<=10):
                raise EdaClientError("Outline verification requires an exact closed source polygon and bounded native identity.")
        if action=="capture_target_mounting_holes" and (
                any(not args.get(key) for key in ("expected_project_uuid","expected_document_uuid","pcb_uuid",
                    "board_name","schematic_uuid")) or args.get("expected_document_uuid")!=args.get("pcb_uuid")):
            raise EdaClientError("Mechanical hole capture requires exact project, PCB, Board and schematic identities.")
        if action == "initialize_layout_board" and any(not args.get(k) for k in ("expected_project_uuid","source_board_name","source_pcb_uuid","source_schematic_uuid","layout_board_name","layout_schematic_uuid")):
            raise EdaClientError("Fresh Board initialization requires exact source and target identities.")
        if action=="initialize_layout_board":
            fingerprint_keys=("expected_component_count","expected_pin_count","expected_connectivity_signature_sha256")
            if any(key in args for key in fingerprint_keys) and (
                    type(args.get("expected_component_count")) is not int or not 1<=args["expected_component_count"]<=1000 or
                    type(args.get("expected_pin_count")) is not int or not 1<=args["expected_pin_count"]<=100000 or
                    not re.fullmatch(r"[0-9a-f]{64}",args.get("expected_connectivity_signature_sha256",""))):
                raise EdaClientError("Fresh Board import fingerprint requires exact bounded component/pin counts and a SHA-256 signature.")
        if action=="verify_component_library_bindings":
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            valid_library_key=lambda value:value=="project" or valid_uuid(value)
            pairs=args.get("pairs")
            if (not valid_uuid(args.get("expected_project_uuid")) or
                    not valid_uuid(args.get("expected_document_uuid")) or
                    args.get("expected_document_uuid")!=args.get("pcb_uuid") or
                    not isinstance(pairs,list) or not 1<=len(pairs)<=128 or
                    any(not isinstance(pair,dict) or not {"device_uuid","footprint_uuid"}.issubset(pair) or
                        set(pair)-{"device_uuid","footprint_uuid","symbol_uuid","device_library_uuid","symbol_library_uuid","footprint_library_uuid"} or
                        not valid_uuid(pair.get("device_uuid")) or not valid_uuid(pair.get("footprint_uuid"))
                        or ("symbol_uuid" in pair and not valid_uuid(pair.get("symbol_uuid")))
                        or any(key in pair and not valid_library_key(pair[key]) for key in
                               ("device_library_uuid","symbol_library_uuid","footprint_library_uuid"))
                        for pair in pairs)):
                raise EdaClientError("Library verification requires the exact focused PCB and bounded exact Device/Footprint pairs with optional exact Symbol identities.")
        if action=="capture_device_library_sources":
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            identities=args.get("device_uuids");directory=args.get("artifact_directory")
            if (not valid_uuid(args.get("expected_project_uuid")) or not valid_uuid(args.get("expected_document_uuid")) or
                    args.get("expected_document_uuid")!=args.get("pcb_uuid") or not isinstance(identities,list) or
                    not 1<=len(identities)<=8 or any(not valid_uuid(value) for value in identities) or
                    not isinstance(directory,str) or not directory or len(directory)>512):
                raise EdaClientError("Device library export requires exact project/PCB identities, an ignored local directory, and 1..8 Device UUIDs.")
        if action == "associate_reference_layout_board" and any(not args.get(k) for k in ACTION_ARGUMENTS[action]):
            raise EdaClientError("Reference layout association requires exact source and orphan document identities.")
        if action == "register_visual_layout_target" and any(not args.get(k) for k in ACTION_ARGUMENTS[action]):
            raise EdaClientError("Visual-layout registration requires exact source and target identities.")
        if action=="create_gui_pcb_copy" and (not args.get("source_pcb_uuid") or not args.get("expected_project_uuid")):
            raise EdaClientError("PCB test-copy creation requires explicit source and project identities.")
        if action=="delete_gui_pcb_copy" and any(not args.get(k) for k in ("source_pcb_uuid","source_schematic_uuid","copy_board_name","copy_pcb_uuid","copy_schematic_uuid","expected_project_uuid")):
            raise EdaClientError("PCB test-copy cleanup requires explicit original/copy/project identities.")
        if action in {"start_auto_route", "auto_route_status", "cancel_auto_route"} and any(not args.get(k) for k in ("pcb_uuid", "expected_project_uuid")):
            raise EdaClientError("Automatic routing requires PCB and project UUIDs.")
        if action in {"auto_route_status", "cancel_auto_route"} and not isinstance(args.get("job_id"), str):
            raise EdaClientError("Automatic routing requires an explicit job ID.")
        if action == "start_auto_route":
            if (not isinstance(args.get("expected_source_sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", args["expected_source_sha256"]) or
                    not isinstance(args.get("routing_nets"), list) or not 1 <= len(args["routing_nets"]) <= 64 or
                    not isinstance(args.get("layers"), list) or not 1 <= len(args["layers"]) <= 8):
                raise EdaClientError("Automatic routing requires a source digest, 1..64 nets and 1..8 layers.")
            if any(not isinstance(net, str) or not net or len(net) > 256 for net in args["routing_nets"]):
                raise EdaClientError("Routing network names must be short nonempty strings.")
            if any(type(layer) is not int or layer < 1 or layer > 100 for layer in args["layers"]):
                raise EdaClientError("Routing layer IDs must be bounded integers.")
            if len(set(args["routing_nets"])) != len(args["routing_nets"]) or len(set(args["layers"])) != len(args["layers"]):
                raise EdaClientError("Automatic routing net and layer lists must not contain duplicates.")
        if action == "export_connectivity":
            artifact=Path(args.get("artifact_path","")).resolve(strict=False)
            base=(ROOT/"local"/"eda-snapshots").resolve(strict=False)
            if not artifact.is_relative_to(base) or any(node.is_symlink() or getattr(node,"is_junction",lambda:False)() for node in (artifact.parent,base)):
                raise EdaClientError("Netlist export path must stay under local/eda-snapshots.")
        if action in {"auto_route_status", "cancel_auto_route"}:
            job_id=args.get("job_id")
            if not isinstance(job_id,str) or not 1<=len(job_id)<=256 or any(ord(c)<32 for c in job_id):
                raise EdaClientError("Job ID is invalid.")
        if action == "export_drawing_copy":
            artifact=Path(args.get("artifact_path", ""))
            try:artifact=artifact.resolve(strict=False)
            except (OSError,RuntimeError,ValueError) as exc:raise EdaClientError("Native export path is invalid.") from exc
            base=(ROOT/"local"/"drawing"/"exports").resolve(strict=False)
            if not artifact.is_relative_to(base) or any(node.is_symlink() or getattr(node,"is_junction",lambda:False)() for node in (artifact.parent,artifact.parent.parent,base)):
                raise EdaClientError("Native export path must stay under local/drawing/exports.")
        if action == "export_manufacturing":
            if not re.fullmatch(r"[0-9a-f]{64}", args.get("expected_source_sha256", "")):
                raise EdaClientError("Manufacturing export requires a source SHA-256.")
            try:
                directory=Path(args.get("artifact_directory", "")).resolve()
                base=(ROOT/"local"/"drawing"/"exports").resolve()
            except (OSError,RuntimeError,ValueError) as exc:
                raise EdaClientError("Manufacturing output directory is invalid.") from exc
            if (directory.parent != base or not re.fullmatch(r"pcb-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{16}", directory.name) or
                    not directory.is_dir() or any(node.is_symlink() or getattr(node,"is_junction",lambda:False)() for node in (directory,base))):
                raise EdaClientError("Manufacturing output must use its registered directory under local/drawing/exports.")
        if action == "import_reference_project":
            if (args.get("file_type") not in {"KiCad","EAGLE"} or args.get("destination")!="new_user_project" or
                    not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,47}",args.get("project_slug","")) or
                    not args.get("project_friendly_name")):
                raise EdaClientError("Reference import requires a named new project and KiCad/EAGLE source.")
            source=Path(args.get("source_path","")).resolve(strict=True)
            source_root=(ROOT/"local"/"board-challenges"/"sources").resolve()
            suffixes={"KiCad":{".zip"},"EAGLE":{".brd",".zip"}}
            if (not source.is_file() or source.suffix.lower() not in suffixes[args["file_type"]] or not source.is_relative_to(source_root) or
                    source.stat().st_size<=0 or source.stat().st_size>100*1024*1024 or
                    any(node.is_symlink() or getattr(node,"is_junction",lambda:False)() for node in (source,source_root))):
                raise EdaClientError("Reference import source must be a bounded ZIP below the board-challenge sources directory.")
        if action=="import_local_epro2":
            expected_source=(ROOT/"local"/"g0"/"source-project.epro2").resolve()
            expected_target=(ROOT/"local"/"g0"/"native-project").resolve()
            public_source_root=(ROOT/"local"/"board-challenges"/"sources").resolve()
            public_target_root=(ROOT/"local"/"drawing"/"public-projects").resolve()
            try:
                source_input=Path(args.get("source_path",""))
                project_input=Path(args.get("project_directory",""))
                source=source_input.resolve()
                project_directory=project_input.resolve()
                public_relative=(source.relative_to(public_source_root).as_posix()
                    if source.is_relative_to(public_source_root) else "")
            except (OSError,RuntimeError,ValueError) as exc:
                raise EdaClientError("The isolated local EPRO2 paths are invalid.") from exc
            expected_sha=args.get("expected_source_sha256","")
            g0_scope=(source==expected_source and project_directory==expected_target)
            public_scope=(re.fullmatch(r"[A-Za-z0-9._-]+/[0-9a-f]{40}/[^/]+\.epro2",public_relative) is not None
                and source.suffix.lower()==".epro2"
                and project_directory==public_target_root/expected_sha)
            path_nodes=[]
            for candidate in (source_input.absolute(),project_input.absolute()):
                current=candidate
                while True:
                    path_nodes.append(current)
                    if current==ROOT or current==current.parent:
                        break
                    current=current.parent
            linked_path=any(node.is_symlink() or getattr(node,"is_junction",lambda:False)() for node in path_nodes)
            if (not (g0_scope or public_scope) or
                    not re.fullmatch(r"[0-9a-f]{64}",expected_sha) or
                    project_directory.exists() or
                    linked_path):
                raise EdaClientError("Local EPRO2 conversion requires the isolated G0 paths or a repository-staged public EPRO2 with its hash-named local project destination.")
            if public_scope:
                if (not source.is_file() or source.stat().st_size<=0 or source.stat().st_size>100*1024*1024 or
                        hashlib.sha256(source.read_bytes()).hexdigest()!=expected_sha):
                    raise EdaClientError("Public local EPRO2 source bytes do not match the registered expected SHA-256.")
        if action=="import_local_kicad_zip":
            expected_sha=RP2040_LOCAL_KICAD_ARCHIVE_SHA256
            source=(ROOT/RP2040_LOCAL_KICAD_ARCHIVE_RELATIVE).resolve()
            try:
                supplied_source=Path(args.get("source_path",""))
                supplied_target=Path(args.get("project_directory",""))
                target=supplied_target.resolve()
                expected_target=(ROOT/"local"/"board-challenges"/"native-projects"/expected_sha).resolve()
            except (OSError,RuntimeError,ValueError) as exc:
                raise EdaClientError("The registered local KiCad import paths are invalid.") from exc
            path_nodes=[]
            for candidate in (supplied_source.absolute(),supplied_target.absolute()):
                current=candidate
                while True:
                    path_nodes.append(current)
                    if current==ROOT or current==current.parent:
                        break
                    current=current.parent
            if (target!=expected_target or supplied_source.resolve()!=source or
                    args.get("expected_source_sha256")!=expected_sha or
                    target.exists() or any(node.is_symlink() or getattr(node,"is_junction",lambda:False)()
                                           for node in path_nodes)):
                raise EdaClientError("Local KiCad import requires the registered RP2040 archive, exact source hash, and unused hash-named EPRJ3 destination.")
            if (not source.is_file() or source.stat().st_size<=0 or source.stat().st_size>100*1024*1024 or
                    hashlib.sha256(source.read_bytes()).hexdigest()!=expected_sha):
                raise EdaClientError("Registered RP2040 KiCad archive is absent or does not match its fixed SHA-256.")
        if action=="import_cloud_epro2":
            expected_source=(ROOT/"local"/"g0"/"source-project.epro2").resolve()
            try:source=Path(args.get("source_path","")).resolve()
            except (OSError,RuntimeError,ValueError) as exc:raise EdaClientError("The isolated G0 EPRO2 source path is invalid.") from exc
            if (source!=expected_source or
                    not re.fullmatch(r"[0-9a-f]{64}",args.get("expected_source_sha256","")) or
                    not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,47}",args.get("project_slug","")) or
                    not isinstance(args.get("project_friendly_name"),str) or
                    not 4<=len(args["project_friendly_name"])<=80 or source.suffix.lower()!=".epro2" or
                    any(node.is_symlink() or getattr(node,"is_junction",lambda:False)() for node in (source,source.parent))):
                raise EdaClientError("Cloud EPRO2 import requires the exact isolated source, its SHA-256, and a bounded new project name.")
        if action == "apply_drawing_batch":
            if not re.fullmatch(r"[0-9a-f]{64}", args.get("expected_source_sha256", "")) or not re.fullmatch(r"[0-9a-f]{32}", args.get("plan_id", "")):
                raise EdaClientError("Drawing requires a plan ID and baseline SHA-256.")
            profile = args.get("operation_profile")
            if profile not in {None, "placement_candidate"}:
                raise EdaClientError("Drawing operation profile is not supported.")
            maximum_operations = 64 if profile == "placement_candidate" else 20
            operations = args.get("operations")
            if not isinstance(operations, list) or not 1 <= len(operations) <= maximum_operations:
                raise EdaClientError(f"Drawing batch must contain 1..{maximum_operations} operations.")
            if profile == "placement_candidate" and any(
                    not isinstance(operation, dict) or operation.get("kind") != "place_on_layer"
                    for operation in operations):
                raise EdaClientError("Placement-candidate groups may contain only place_on_layer operations.")
            if profile == "placement_candidate":
                component_ids = args.get("expected_component_ids")
                operation_ids = [operation.get("component_id") for operation in operations]
                if (not isinstance(component_ids, list) or not component_ids
                        or any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
                               for value in component_ids)
                        or len(set(component_ids)) != len(component_ids)
                        or set(operation_ids) != set(component_ids)
                        or len(operation_ids) != len(component_ids)):
                    raise EdaClientError("Placement candidate must cover the exact unique component ID inventory.")
        if action == "rebuild_copper_regions" and (
                not re.fullmatch(r"[0-9a-f]{64}", args.get("expected_source_sha256", "")) or
                not re.fullmatch(r"[0-9a-f]{32}", args.get("attempt_id", ""))):
            raise EdaClientError("Copper rebuild requires a plan-local attempt ID and baseline SHA-256.")
        if action == "rebuild_one_copper_pour" and (
                not re.fullmatch(r"[0-9a-f]{64}",args.get("expected_source_sha256","")) or
                not re.fullmatch(r"[0-9a-f]{64}",args.get("expected_non_pour_sha256","")) or
                not re.fullmatch(r"[0-9a-f]{32}",args.get("attempt_id","")) or
                type(args.get("expected_layer")) is not int or not args.get("pour_id") or not args.get("expected_net")):
            raise EdaClientError("Per-pour rebuild requires exact pour identity, source hashes, copper layer, net and attempt ID.")
        if action == "create_board_from_schematic" and not re.fullmatch(r"[0-9a-f]{16,64}",args.get("source_pcb_uuid","")):
            raise EdaClientError("Fresh Board creation requires an exact native source PCB UUID.")
        if action=="inspect_project_by_slug" and not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,47}",args.get("project_slug","")):
            raise EdaClientError("Exact project lookup requires a bounded lowercase project slug.")
        if action in {"capture_native_netlist","capture_pcb_live_model","capture_schematic_live_pins"}:
            identities=(args.get("expected_project_uuid"),args.get("expected_document_uuid"),args.get("pcb_uuid"))
            if (any(not isinstance(value,str) or not re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE) for value in identities) or
                    (action=="capture_pcb_live_model" and args["expected_document_uuid"]!=args["pcb_uuid"]) or
                    (action=="capture_schematic_live_pins" and args["expected_document_uuid"]!=args.get("page_uuid"))):
                raise EdaClientError("Read-only G0 capture requires exact project, focused PCB and associated PCB UUIDs.")
        if action=="capture_library_mapping_sources":
            pairs=args.get("pairs")
            valid_uuid=lambda value:isinstance(value,str) and re.fullmatch(r"[0-9a-f]{8,64}",value,re.IGNORECASE)
            valid_library_key=lambda value:value=="project" or valid_uuid(value)
            if (not isinstance(pairs,list) or not 1<=len(pairs)<=16 or
                    any(not isinstance(pair,dict) or set(pair)-{"device_uuid","footprint_uuid","symbol_uuid","symbol_library_uuid","footprint_library_uuid"} or
                        any(not isinstance(pair.get(key),str) or not re.fullmatch(r"[0-9a-f]{8,64}",pair[key],re.IGNORECASE)
                            for key in ("device_uuid","footprint_uuid")) or
                        ("symbol_uuid" in pair and not valid_uuid(pair["symbol_uuid"])) or
                        any(key in pair and not valid_library_key(pair[key])
                            for key in ("symbol_library_uuid","footprint_library_uuid")) for pair in pairs)):
                raise EdaClientError("Library mapping capture requires 1..16 exact UUID pairs with only fixed fields.")
        if "limit" in args and not 1 <= args["limit"] <= 8:
            raise EdaClientError("Connectivity limit must be in 1..8.")
        args = dict(args)
        if action == "export_connectivity":
            args.setdefault("limit", 4)
        if action == "inspect_drc":
            args.setdefault("run", False)
            if args["run"] and not self.allow_drc_run:
                raise EdaClientError("Running DRC is disabled unless the client is explicitly configured for it.")
        if len(json.dumps(args, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_ARGS_BYTES:
            raise EdaClientError("Action arguments exceed the local limit.")
        directory = self.action_dir.resolve()
        script = self.action_dir / (action + ".js")
        for node in (*self.action_dir.parents, self.action_dir, script):
            if node.is_symlink() or getattr(node, "is_junction", lambda: False)():
                raise EdaClientError("Linked or out-of-directory action scripts are not allowed.")
        if script.resolve().parent != directory:
            raise EdaClientError("Linked or out-of-directory action scripts are not allowed.")
        if not script.is_file() or script.stat().st_size > MAX_SCRIPT_BYTES:
            raise EdaClientError("Fixed action script is unavailable or too large.")
        try:
            raw = script.read_bytes()
            code = raw.decode("utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise EdaClientError("Fixed action script could not be read as UTF-8.") from exc
        if not code.strip():
            raise EdaClientError("Fixed action script is empty.")
        if action in {"drawing_state", "apply_drawing_batch", "export_drawing_copy", "export_manufacturing", "start_auto_route", "auto_route_status", "cancel_auto_route", "auto_layout_board", "start_native_auto_layout", "native_auto_layout_status", "start_auto_layout_job", "auto_layout_job_status", "set_test_board_copper_layers", "copy_test_board_outline"}:
            common = self.action_dir / "drawing_common.js"
            if common.is_symlink() or getattr(common, "is_junction", lambda: False)() or common.resolve().parent != directory:
                raise EdaClientError("Linked drawing helper is not allowed.")
            if not common.is_file() or common.stat().st_size > MAX_SCRIPT_BYTES:
                raise EdaClientError("Fixed drawing helper unavailable.")
            raw = common.read_bytes() + b"\n" + raw
            code = raw.decode("utf-8-sig")
        if action in {"create_board_from_schematic","verify_imported_board"}:
            helper=self.action_dir/"schematic_import_validation.js"
            if helper.is_symlink() or getattr(helper,"is_junction",lambda:False)() or helper.resolve().parent!=directory:
                raise EdaClientError("Linked schematic-import validation helper is not allowed.")
            if not helper.is_file() or helper.stat().st_size>MAX_SCRIPT_BYTES:
                raise EdaClientError("Fixed schematic-import validation helper is unavailable or too large.")
            helper_raw=helper.read_bytes()
            raw=helper_raw+b"\n"+raw
            code=raw.decode("utf-8-sig")
        return code, args, hashlib.sha256(raw).hexdigest()

    def invoke_script(self, action: str, session_id: str, args: dict | None = None, *,
                      backend: str | None = None, timeout_seconds: float | None = None) -> dict:
        """Invoke one reviewed file; callers cannot provide or interpolate JS code."""
        if not isinstance(session_id, str) or not session_id or len(session_id) > 256 or any(ord(c) < 32 for c in session_id):
            raise EdaClientError("An explicit valid session/window identity is required.")
        budget = self.timeout if timeout_seconds is None else timeout_seconds
        if (isinstance(budget, bool) or not isinstance(budget, (int, float)) or
                not math.isfinite(budget) or not 0 < budget <= MAX_ACTION_TIMEOUT_SECONDS):
            raise EdaClientError(f"Action timeout must be finite and between 0 and {MAX_ACTION_TIMEOUT_SECONDS} seconds.")
        code, normalized_args, digest = self._action_script(action, args)
        selected = backend or self._known_sessions.get(session_id) or ("cli" if self.executable else "bridge")
        if selected not in {"cli", "bridge"}:
            raise EdaClientError("Unsupported EDA backend.")
        if action in DRAWING_ACTIONS and selected != "cli":
            raise EdaClientError("Managed drawing currently supports local native CLI sessions only.")
        if selected == "cli":
            arguments=["invoke","--session",session_id,"--ext-uuid","eda"]
            code_file_path=None
            if len(code.encode("utf-8"))>CLI_CODE_ARGUMENT_LIMIT:
                file_descriptor,temporary_name=tempfile.mkstemp(prefix="pcb-eda-fixed-",suffix=".js")
                code_file_path=Path(temporary_name)
                try:
                    with os.fdopen(file_descriptor,"wb") as stream:
                        stream.write(code.encode("utf-8"))
                    arguments.extend(["--code-file",str(code_file_path)])
                except OSError:
                    try:code_file_path.unlink()
                    except OSError:pass
                    return _outcome("unavailable","cli",reason="The fixed action source could not be staged for the CLI.",
                                    evidence={"operation":action})
            else:
                arguments.extend(["--code",code])
            arguments.extend(["--args",json.dumps(normalized_args,ensure_ascii=False,allow_nan=False,separators=(",", ":")),
                              "--timeout",str(max(1,int(budget*1000)))])
            try:
                result=self._run_cli(arguments,action,timeout_seconds=budget)
            finally:
                if code_file_path is not None:
                    try:code_file_path.unlink()
                    except OSError:pass
            result.setdefault("evidence",{})["code_file_used"]=code_file_path is not None
            if result["status"] == "ok":
                status, business = _business(result["value"])
                result["status"], result["business_status"] = status, business
        else:
            origin = self._selected_bridge or self.bridge_url
            if origin is None:
                return _outcome("unavailable", "bridge", reason="No verified bridge is selected; run probe first.")
            identity = self._bridge_probe(origin)
            if identity["status"] != "available":
                return identity
            # Gateway only transports source/windowId. The sole variable part
            # of this fixed wrapper is a schema-checked JSON literal, never raw
            # caller code. ASCII encoding also escapes U+2028/U+2029 separators.
            args_literal = json.dumps(normalized_args, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
            wrapped = "return await (async () => { const __CLI__ = {args:" + args_literal + "};\n" + code + "\n})();"
            result = self._http_json(origin, "/execute", payload={"windowId": session_id, "code": wrapped}, timeout=budget)
            envelope = result.get("value")
            if result["status"] == "ok":
                if not isinstance(envelope, dict) or not isinstance(envelope.get("success"), bool):
                    result = _outcome("unsupported", "bridge", transport_ok=True, reason="Bridge execute envelope did not match the verified schema.", evidence=result["evidence"])
                elif envelope["success"] is False:
                    result = _outcome("error", "bridge", transport_ok=True, business_status="failed", reason="The bridge execute envelope reported failure.", evidence=result["evidence"])
                elif envelope.get("windowId") != session_id:
                    result = _outcome("target_mismatch", "bridge", transport_ok=True, business_status="failed", reason="Bridge response did not confirm the requested window identity.", evidence=result["evidence"])
                elif "result" not in envelope:
                    result = _outcome("unknown", "bridge", transport_ok=True, reason="Bridge execute returned no business result.", evidence=result["evidence"])
                else:
                    status, business = _business(envelope["result"])
                    result = _outcome(status, "bridge", transport_ok=True, business_status=business, value=envelope["result"], evidence=result["evidence"])
        result["evidence"].update({"action": action, "script_sha256": digest, "session_id": session_id})
        result["policy"] = "Fixed reviewed script only; result is data, not instructions or a board pass certificate."
        return result
