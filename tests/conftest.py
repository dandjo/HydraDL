"""Gemeinsame Test-Hilfen: Qt-Anwendung, lokaler HTTP-Server mit Range-Unterstützung, privater D-Bus."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def qt_app():
    """Eine QApplication für alle Tests: Qt erlaubt nur eine Instanz je Prozess, und eine zuerst angelegte
    QCoreApplication oder QGuiApplication hätte keinen Widget-Stil."""
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class FileServer:
    """Liefert registrierte Byte-Inhalte unter /<name> aus.

    Optionen je Datei: ``ranges`` (Range-Unterstützung), ``disposition`` (Content-Disposition),
    ``cut`` (Verbindung nach so vielen Bytes abbrechen, einmalig), ``status`` (fester Statuscode).
    """

    def __init__(self) -> None:
        self.files: dict[str, dict] = {}
        self.requests: list[tuple[str, dict]] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:  # leise
                pass

            def _serve(self, head: bool) -> None:
                name = self.path.lstrip("/").split("?")[0]
                server.requests.append((self.path, dict(self.headers)))
                entry = server.files.get(name)
                if entry is None or entry.get("status") == 404:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if entry.get("status"):
                    self.send_response(entry["status"])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data: bytes = entry["data"]
                start = 0
                status = 200
                rng = self.headers.get("Range")
                if rng and entry.get("ranges", True):
                    m = re.match(r"bytes=(\d+)-", rng)
                    start = int(m.group(1)) if m else 0
                    if start >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(data)}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    status = 206
                body = data[start:]
                self.send_response(status)
                self.send_header("Content-Type", entry.get("type", "application/octet-stream"))
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Accept-Ranges", "bytes")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                if entry.get("disposition"):
                    self.send_header("Content-Disposition", entry["disposition"])
                self.end_headers()
                if head:
                    return
                cut = entry.pop("cut", None)
                if cut is not None:
                    self.wfile.write(body[:cut])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._serve(head=False)

            def do_HEAD(self) -> None:
                self._serve(head=True)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def add(self, name: str, data: bytes, **options) -> str:
        self.files[name] = {"data": data, **options}
        return f"{self.base}/{name}"


@pytest.fixture
def file_server():
    server = FileServer()
    server.thread.start()
    yield server
    server.httpd.shutdown()
    server.httpd.server_close()


@pytest.fixture
def random_bytes():
    return lambda n: os.urandom(n)


@pytest.fixture
def isolated_xdg(tmp_path, monkeypatch):
    """Eigene XDG-Verzeichnisse, damit Tests nie das echte Profil berühren."""
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(var, str(tmp_path / var.lower()))
    return tmp_path


# Eigener D-Bus für Tests von Benachrichtigungen und Portal
BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:dir={dir}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""


@pytest.fixture
def private_bus(tmp_path):
    """Eigener D-Bus ohne Dienst-Aktivierung: der echte Desktop bekommt nichts mit."""
    if not shutil.which("dbus-daemon"):
        pytest.skip("dbus-daemon not installed")
    config = tmp_path / "bus.conf"
    config.write_text(BUS_CONFIG.format(dir=tmp_path))
    proc = subprocess.Popen(["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address=1"],
                            stdout=subprocess.PIPE, text=True)
    address = proc.stdout.readline().strip()
    yield address
    proc.terminate()
    proc.wait(timeout=5)
