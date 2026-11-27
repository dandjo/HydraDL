"""Signing in to hosters in an embedded browser window (QtWebEngine).

For hosters whose login requires a captcha (DDownload: Cloudflare Turnstile):
the user signs in themselves, HydraDL then takes over the session cookies.
The window uses a browser profile of its own under ~/.local/share/hydradl/webengine.
"""

from __future__ import annotations

import json
import logging
import re

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from .. import paths
from ..i18n import _

log = logging.getLogger(__name__)

_LOGOUT_CHECK = ("!!document.querySelector('a[href*=\"op=logout\"], a[href$=\"/logout\"], "
                 "a[href*=\"/logout?\"]')")


def webengine_available() -> bool:
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        return False
    return True


class BrowserLogin(QObject):
    """A login operation. ``finished(account_id, ok, cookies_json, user_agent, message)``."""

    finished = Signal(str, bool, str, str, str)

    def __init__(self, account_id: str, title: str, login_url: str, domain: str, success_cookie: str,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView

        self.account_id = account_id
        self.domain = domain
        self.success_cookie = success_cookie
        self.cookies: dict[str, str] = {}
        self._done = False

        storage = paths.data_dir() / "webengine"
        storage.mkdir(parents=True, exist_ok=True)
        self.profile = QWebEngineProfile("hydradl", self)
        self.profile.setPersistentStoragePath(str(storage))
        self.profile.setCachePath(str(paths.data_dir() / "webengine-cache"))
        # remove "QtWebEngine/x.y" from the identifier; HydraDL later uses the same identifier
        self.user_agent = re.sub(r"\s*QtWebEngine/\S+", "", self.profile.httpUserAgent())
        self.profile.setHttpUserAgent(self.user_agent)

        store = self.profile.cookieStore()
        store.cookieAdded.connect(self._cookie_added)
        store.deleteAllCookies()  # discard the old session so a fresh sign-in really happens

        self.dialog = QDialog()
        self.dialog.setWindowTitle(title)
        self.dialog.setWindowIcon(QIcon.fromTheme("dialog-password"))
        self.dialog.resize(980, 760)
        layout = QVBoxLayout(self.dialog)
        hint = QLabel(_("Sign in as usual. As soon as the login has worked, HydraDL takes over the session and "
                        "closes this window. HydraDL does not store your password."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.page = QWebEnginePage(self.profile, self.dialog)
        self.view = QWebEngineView(self.dialog)
        self.view.setPage(self.page)
        layout.addWidget(self.view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.dialog.reject)
        layout.addWidget(buttons)
        self.dialog.rejected.connect(lambda: self._finish(False, _("Sign-in cancelled")))
        self.page.loadFinished.connect(self._check_logged_in)
        self.page.load(QUrl(login_url))

    def show(self) -> None:
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _cookie_added(self, cookie) -> None:
        domain = cookie.domain().lstrip(".")
        if domain == self.domain or domain.endswith("." + self.domain):
            name = bytes(cookie.name()).decode("utf-8", "replace")
            value = bytes(cookie.value()).decode("utf-8", "replace")
            if value:
                self.cookies[name] = value

    def _check_logged_in(self, ok: bool) -> None:
        if self._done or not ok or not self.cookies.get(self.success_cookie):
            return
        self.page.runJavaScript(_LOGOUT_CHECK, 0, self._logged_in_result)

    def _logged_in_result(self, logged_in) -> None:
        if logged_in and not self._done:
            # wait briefly so that cookies set afterwards still arrive
            QTimer.singleShot(500, lambda: self._finish(True, _("Signed in")))

    def _finish(self, ok: bool, message: str) -> None:
        if self._done:
            return
        self._done = True
        cookies = json.dumps(self.cookies) if ok else ""
        log.info("Browser-Login %s: %s", self.domain, message)
        self.finished.emit(self.account_id, ok, cookies, self.user_agent, message)
        self.dialog.hide()
        QTimer.singleShot(0, self._cleanup)

    def _cleanup(self) -> None:
        # delete the page before the profile (otherwise QtWebEngine warns)
        self.view.setPage(None)
        self.page.deleteLater()
        self.dialog.deleteLater()
        QTimer.singleShot(200, self.deleteLater)
