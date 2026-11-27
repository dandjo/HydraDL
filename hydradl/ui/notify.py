"""Desktop-Benachrichtigungen über org.freedesktop.Notifications (KDE Plasma, GNOME und andere).

Anders als QSystemTrayIcon.showMessage braucht das kein Tray-Symbol (reines GNOME hat keinen Tray).
D-Bus läuft über jeepney in einem eigenen Thread, ein träger Benachrichtigungsdienst hält die Oberfläche
also nicht auf. Ein Klick auf die Benachrichtigung meldet ``activated`` mit dem Aktivierungs-Token, mit dem
das Fenster unter Wayland nach vorn darf.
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
URGENCY = {"error": 2}  # sonst 1 (normal)
CATEGORY = {"success": "transfer.complete", "warning": "transfer", "error": "transfer.error"}
_STOP = object()


def notify_args(level: str, summary: str, body: str, icon: str, action_label: str = "") -> tuple:
    """Argumente für Notify(app_name, replaces_id, app_icon, summary, body, actions, hints, expire_timeout)."""
    hints = {"desktop-entry": ("s", APP_ID), "urgency": ("y", URGENCY.get(level, 1))}
    if level in CATEGORY:
        hints["category"] = ("s", CATEGORY[level])
    actions = ["default", action_label] if action_label else []
    return APP_NAME, 0, icon, summary, body, actions, hints, -1


class DesktopNotifier(QObject):
    """Schickt Benachrichtigungen an den Benachrichtigungsdienst des Desktops.

    ``bus``: "SESSION" oder eine D-Bus-Adresse (Tests nutzen einen eigenen Bus).
    """

    activated = Signal(str)  # Benachrichtigung angeklickt; Aktivierungs-Token oder ""

    def __init__(self, icon: str, parent: QObject | None = None, bus: str = "SESSION") -> None:
        super().__init__(parent)
        self.icon = icon
        self.bus = bus
        self.available = True  # False, sobald D-Bus oder jeepney fehlt
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def notify(self, level: str, summary: str, body: str, action_label: str = "") -> bool:
        """Benachrichtigung einreihen; False, wenn keine Benachrichtigungen möglich sind."""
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

    # ab hier im Benachrichtigungs-Thread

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
                # manche Dienste senden ihre Signale an alle statt gezielt an uns
                router.send_and_get_reply(message_bus.AddMatch(rule), timeout=5)
                with router.filter(rule, queue=self._queue):
                    self._loop(router)
        except Exception as exc:  # kein Sitzungsbus, Verbindung verloren …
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
            if isinstance(item, tuple):  # eigene Benachrichtigung senden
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
            member = item.header.fields.get(HeaderFields.member)  # Signal des Dienstes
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
