"""Hoster-Konten. Geheimnisse (Passwort, API-Key) liegen im Schlüsselbund
(KWallet, GNOME-Schlüsselbund o. Ä. über python-keyring), der Rest in ~/.config/hydradl/accounts.json.
Ist kein Schlüsselbund verfügbar, landen die Geheimnisse ersatzweise in der
JSON-Datei (Rechte 0600)."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import APP_ID, paths
from .model import new_id
from .storage import atomic_write_text

log = logging.getLogger(__name__)

KEYRING_SERVICE = APP_ID


@dataclass
class Account:
    hoster: str
    id: str = field(default_factory=new_id)
    enabled: bool = True
    fields: dict[str, str] = field(default_factory=dict)  # nicht geheime Felder (z. B. username)
    secrets: dict[str, str] = field(default_factory=dict, repr=False)  # nur im Speicher
    # zuletzt abgefragter Status
    valid: bool | None = None
    premium: bool = False
    expires: float | None = None
    traffic_left: int | None = None
    message: str = ""
    checked_at: float = 0.0
    # Laufzeit: gesperrt bis (z. B. Traffic aufgebraucht)
    blocked_until: float = 0.0

    def get(self, key: str) -> str:
        return self.secrets.get(key) or self.fields.get(key, "")

    @property
    def label(self) -> str:
        return self.fields.get("username") or self.fields.get("label") or self.hoster

    def usable(self, now: float | None = None) -> bool:
        now = now or time.time()
        return self.enabled and self.valid is not False and self.blocked_until <= now

    def public_dict(self) -> dict[str, Any]:
        """Für die Oberfläche – ohne Geheimnisse."""
        return {
            "id": self.id, "hoster": self.hoster, "enabled": self.enabled, "label": self.label,
            "fields": dict(self.fields), "has_secrets": sorted(k for k, v in self.secrets.items() if v),
            "valid": self.valid, "premium": self.premium, "expires": self.expires,
            "traffic_left": self.traffic_left, "message": self.message, "checked_at": self.checked_at,
            "blocked_until": self.blocked_until,
        }


class _SecretBackend:
    """python-keyring, mit Ersatz in der Datei, falls kein Schlüsselbund da ist."""

    def __init__(self) -> None:
        self.available = False
        try:
            import keyring
            from keyring.backends import fail

            backend = keyring.get_keyring()
            self._keyring = keyring
            self.available = not isinstance(backend, fail.Keyring) and backend.priority > 0
        except Exception as exc:  # pragma: no cover - abhängig vom System
            log.warning("No keyring available: %s", exc)

    def get(self, account_id: str, key: str) -> str | None:
        if not self.available:
            return None
        try:
            return self._keyring.get_password(KEYRING_SERVICE, f"{account_id}:{key}")
        except Exception as exc:
            log.warning("Keyring read error: %s", exc)
            return None

    def set(self, account_id: str, key: str, value: str) -> bool:
        if not self.available:
            return False
        try:
            self._keyring.set_password(KEYRING_SERVICE, f"{account_id}:{key}", value)
            return True
        except Exception as exc:
            log.warning("Keyring write error: %s", exc)
            return False

    def delete(self, account_id: str, key: str) -> None:
        if not self.available:
            return
        try:
            self._keyring.delete_password(KEYRING_SERVICE, f"{account_id}:{key}")
        except Exception:
            pass


class AccountStore:
    """Thread-sicher; wird von Engine und Oberfläche benutzt."""

    def __init__(self, path: Path | None = None, use_keyring: bool = True) -> None:
        self.path = path or (paths.config_dir() / "accounts.json")
        self._lock = threading.RLock()
        self._accounts: list[Account] = []
        self._secrets = _SecretBackend() if use_keyring else None
        self._loaded = False

    # -- Laden/Speichern ---------------------------------------------------
    def load(self) -> None:
        with self._lock:
            self._loaded = True
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return
            except (OSError, ValueError) as exc:
                log.error("Accounts not readable: %s", exc)
                return
            for raw in data.get("accounts", []):
                acc = Account(hoster=raw["hoster"], id=raw.get("id") or new_id(),
                              enabled=raw.get("enabled", True), fields=dict(raw.get("fields", {})))
                for key in ("valid", "premium", "expires", "traffic_left", "message", "checked_at"):
                    if key in raw:
                        setattr(acc, key, raw[key])
                for key in raw.get("secret_keys", []):
                    value = self._secrets.get(acc.id, key) if self._secrets else None
                    if value is None:
                        value = raw.get("secrets_fallback", {}).get(key)
                    if value:
                        acc.secrets[key] = value
                self._accounts.append(acc)

    def save(self) -> None:
        with self._lock:
            out = []
            for acc in self._accounts:
                entry: dict[str, Any] = {
                    "hoster": acc.hoster, "id": acc.id, "enabled": acc.enabled, "fields": acc.fields,
                    "secret_keys": sorted(acc.secrets), "valid": acc.valid, "premium": acc.premium,
                    "expires": acc.expires, "traffic_left": acc.traffic_left, "message": acc.message,
                    "checked_at": acc.checked_at,
                }
                fallback = {}
                for key, value in acc.secrets.items():
                    if not (self._secrets and self._secrets.set(acc.id, key, value)):
                        fallback[key] = value
                if fallback:
                    entry["secrets_fallback"] = fallback
                out.append(entry)
            atomic_write_text(self.path, json.dumps({"version": 1, "accounts": out}, indent=2, ensure_ascii=False))

    @property
    def keyring_available(self) -> bool:
        return bool(self._secrets and self._secrets.available)

    # -- Zugriff -------------------------------------------------------------
    def all(self) -> list[Account]:
        with self._lock:
            return list(self._accounts)

    def get(self, account_id: str) -> Account | None:
        with self._lock:
            return next((a for a in self._accounts if a.id == account_id), None)

    def usable_for(self, hoster: str) -> list[Account]:
        """Nutzbare Konten: Premium vor Free, sonst in der angelegten Reihenfolge."""
        with self._lock:
            candidates = [a for a in self._accounts if a.hoster == hoster and a.usable()]
            candidates.sort(key=lambda a: (not a.premium,))
            return candidates

    def for_hoster(self, hoster: str) -> Account | None:
        """Bestes nutzbares Konto: Premium vor Free, dann das zuerst angelegte."""
        candidates = self.usable_for(hoster)
        return candidates[0] if candidates else None

    def add(self, hoster: str, fields: dict[str, str], secrets: dict[str, str]) -> Account:
        with self._lock:
            acc = Account(hoster=hoster, fields=dict(fields), secrets={k: v for k, v in secrets.items() if v})
            self._accounts.append(acc)
            self.save()
            return acc

    def update(self, account_id: str, *, enabled: bool | None = None, fields: dict[str, str] | None = None,
               secrets: dict[str, str] | None = None) -> Account | None:
        with self._lock:
            acc = self.get(account_id)
            if acc is None:
                return None
            if enabled is not None:
                acc.enabled = enabled
            if fields is not None:
                acc.fields.update(fields)
            if secrets:
                acc.secrets.update({k: v for k, v in secrets.items() if v})
            acc.valid = None if (fields or secrets) else acc.valid
            self.save()
            return acc

    def remove(self, account_id: str) -> None:
        with self._lock:
            acc = self.get(account_id)
            if acc is None:
                return
            self._accounts.remove(acc)
            if self._secrets:
                for key in acc.secrets:
                    self._secrets.delete(acc.id, key)
            self.save()
