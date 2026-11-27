"""Desktop-Benachrichtigungen: gegen einen nachgebauten Benachrichtigungsdienst auf einem privaten D-Bus."""

from __future__ import annotations

import threading
import time

import pytest

jeepney = pytest.importorskip("jeepney")
from jeepney import DBusAddress, HeaderFields, MessageType, message_bus, new_method_return, new_signal  # noqa: E402
from jeepney.io.blocking import open_dbus_connection  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402

from hydradl.ui.notify import INTERFACE, PATH, SERVICE, DesktopNotifier, notify_args  # noqa: E402

class FakeNotificationService:
    """Nimmt Notify an (Kennung 7) und meldet danach Token und Klick, optional an alle statt gezielt."""

    def __init__(self, address: str, targeted: bool) -> None:
        self.conn = open_dbus_connection(address)
        self.conn.send_and_get_reply(message_bus.RequestName(SERVICE), timeout=5)
        self.targeted = targeted
        self.received: list[tuple] = []
        self.signatures: list[str] = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _signal(self, member: str, body: tuple, destination: str) -> None:
        msg = new_signal(DBusAddress(PATH, interface=INTERFACE), member, "us", body)
        if self.targeted:
            msg.header.fields[HeaderFields.destination] = destination
        self.conn.send(msg)

    def _serve(self) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                msg = self.conn.receive(timeout=1)
            except TimeoutError:
                continue
            fields = msg.header.fields
            if msg.header.message_type != MessageType.method_call or fields.get(HeaderFields.member) != "Notify":
                continue
            self.received.append(msg.body)
            self.signatures.append(fields.get(HeaderFields.signature))
            self.conn.send(new_method_return(msg, "u", (7,)))
            sender = fields[HeaderFields.sender]
            self._signal("ActionInvoked", (99, "default"), sender)  # fremde Benachrichtigung: nicht unsere
            self._signal("ActivationToken", (7, "token-123"), sender)
            self._signal("ActionInvoked", (7, "default"), sender)
            return

    def close(self) -> None:
        self.thread.join(timeout=5)
        self.conn.close()


def _wait_for(condition, timeout=5.0) -> bool:
    app = QCoreApplication.instance() or QCoreApplication([])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_notify_args_follow_the_spec():
    args = notify_args("error", "HydraDL", "Download failed", "hydradl", "Show Window")
    app_name, replaces, icon, summary, body, actions, hints, timeout = args
    assert (app_name, replaces, icon, summary, body, timeout) == ("HydraDL", 0, "hydradl", "HydraDL",
                                                                 "Download failed", -1)
    assert actions == ["default", "Show Window"]
    assert hints == {"desktop-entry": ("s", "hydradl"), "urgency": ("y", 2), "category": ("s", "transfer.error")}
    assert notify_args("success", "a", "b", "i")[6]["urgency"] == ("y", 1)
    assert notify_args("info", "a", "b", "i")[5] == []  # ohne Beschriftung keine Klick-Aktion


@pytest.mark.parametrize("targeted", [True, False], ids=["targeted", "broadcast"])
def test_click_on_notification_reports_activation_token(private_bus, targeted):
    QCoreApplication.instance() or QCoreApplication([])
    service = FakeNotificationService(private_bus, targeted)
    notifier = DesktopNotifier("hydradl", bus=private_bus)
    clicks: list[str] = []
    notifier.activated.connect(clicks.append)
    try:
        assert notifier.notify("success", "HydraDL", "Package finished", "Show Window")
        assert _wait_for(lambda: clicks)
        assert clicks == ["token-123"]  # Klick auf die fremde Benachrichtigung 99 zählt nicht
        assert service.signatures == ["susssasa{sv}i"]
        assert service.received[0][4] == "Package finished"
    finally:
        notifier.close()
        service.close()


def test_without_notification_service_falls_back(tmp_path):
    notifier = DesktopNotifier("hydradl", bus=f"unix:path={tmp_path / 'kein-bus'}")
    try:
        assert notifier.notify("error", "HydraDL", "x")
        assert _wait_for(lambda: not notifier.available)
        assert not notifier.notify("error", "HydraDL", "y")  # jetzt übernimmt das Tray-Symbol
    finally:
        notifier.close()
