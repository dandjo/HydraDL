"""Desktop notifications via org.freedesktop.Notifications (KDE Plasma, GNOME and others).

Unlike QSystemTrayIcon.showMessage this needs no tray icon (plain GNOME has no tray).
D-Bus runs via jeepney in a thread of its own, so a sluggish notification service does not block the UI.
Clicking the notification emits ``activated`` with the activation token that lets the window
come to the front on Wayland.
"""

from __future__ import annotations

import logging
import queue
import threading

from PySide6.QtCore import QObject, Signal

from .. import APP_ID, APP_NAME

log = logging.getLogger(__name__)

SERVICE = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
INTERFACE = SERVICE
NOTIFY_SIGNATURE = "susssasa{sv}i"
URGENCY = {"error": 2}  # otherwise 1 (normal)
CATEGORY = {"success": "transfer.complete", "warning": "transfer", "error": "transfer.error"}
_STOP = object()


def notify_args(level: str, summary: str, body: str, icon: str, action_label: str = "") -> tuple:
    """Arguments for Notify(app_name, replaces_id, app_icon, summary, body, actions, hints, expire_timeout)."""
    hints = {"desktop-entry": ("s", APP_ID), "urgency": ("y", URGENCY.get(level, 1))}
    if level in CATEGORY:
        hints["category"] = ("s", CATEGORY[level])
    actions = ["default", action_label] if action_label else []
    return APP_NAME, 0, icon, summary, body, actions, hints, -1


class DesktopNotifier(QObject):
    """Sends notifications to the desktop's notification service.

    ``bus``: "SESSION" or a D-Bus address (tests use a bus of their own).
    """

    activated = Signal(str)  # notification clicked; activation token or ""

    def __init__(self, icon: str, parent: QObject | None = None, bus: str = "SESSION") -> None:
        super().__init__(parent)
        self.icon = icon
        self.bus = bus
        self.available = True  # False as soon as D-Bus or jeepney is missing
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def notify(self, level: str, summary: str, body: str, action_label: str = "") -> bool:
        """Queue a notification; False if notifications are not possible."""
        if not self.available:
            return False
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="hydradl-notify", daemon=True)
            self._thread.start()
        self._queue.put(notify_args(level, summary, body, self.icon, action_label))
        return True

    def close(self) -> None:
        if self._thread is not None:
            self._queue.put(_STOP)
            self._thread.join(timeout=2)
            self._thread = None

    # from here on in the notification thread

    def _run(self) -> None:
        try:
            from jeepney import MatchRule, message_bus
            from jeepney.io.threading import open_dbus_router
        except ImportError:
            log.warning("python3-jeepney not installed – no desktop notifications")
            self.available = False
            return
        try:
            with open_dbus_router(self.bus) as router:
                rule = MatchRule(type="signal", interface=INTERFACE, path=PATH)
                # some services send their signals to everyone instead of targeting us
                router.send_and_get_reply(message_bus.AddMatch(rule), timeout=5)
                with router.filter(rule, queue=self._queue):
                    self._loop(router)
        except Exception as exc:  # no session bus, connection lost …
            log.warning("Desktop notifications not available: %s", exc)
            self.available = False

    def _loop(self, router) -> None:
        from jeepney import DBusAddress, HeaderFields, MessageType, new_method_call

        address = DBusAddress(PATH, bus_name=SERVICE, interface=INTERFACE)
        ours: set[int] = set()
        tokens: dict[int, str] = {}
        warned = False
        while True:
            item = self._queue.get()
            if item is _STOP:
                return
            if isinstance(item, tuple):  # send own notification
                try:
                    reply = router.send_and_get_reply(new_method_call(address, "Notify", NOTIFY_SIGNATURE, item),
                                                      timeout=10)
                except TimeoutError:
                    reply = None
                if reply is not None and reply.header.message_type == MessageType.method_return:
                    ours.add(reply.body[0])
                elif not warned:
                    warned = True
                    detail = reply.body if reply is not None else "timeout"
                    log.warning("Notification service did not accept the notification: %s", detail)
                continue
            member = item.header.fields.get(HeaderFields.member)  # signal of the service
            if not item.body or item.body[0] not in ours:
                continue
            notification = item.body[0]
            if member == "ActivationToken":
                tokens[notification] = item.body[1]
            elif member == "ActionInvoked":
                if item.body[1] == "default":
                    self.activated.emit(tokens.pop(notification, ""))
            elif member == "NotificationClosed":
                ours.discard(notification)
                tokens.pop(notification, None)
