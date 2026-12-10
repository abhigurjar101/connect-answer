"""A clearinghouse's SFTP mailbox (SSH File Transfer Protocol), the real `FileMailbox`.

Each call opens one SSH connection, checks the server's host key against the fingerprint
the connection names (`SHA256:...`, as `ssh-keygen -lf` prints it), signs in with a
private key or a password, does its work and closes. A server whose key does not match is
refused before anything is sent: there is no "trust on first use".

The SSH library (paramiko) is loaded only when a call is made, so this environment needs
it installed only once the owner's clearinghouse account is set up; until then the
mailbox says it is not set up. Tests give the adapter their own `open_client`, so nothing
here reaches a network in a test. Needs the owner's account: host, user name, the private
key or password (secrets), the host key fingerprint, and the folder names.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib
import io
import posixpath
from collections.abc import Callable, Sequence
from typing import Any, Protocol

import structlog

from connect.integrations.ports import NoAnswer, NotConnected, OutsideSystemError

_log = structlog.get_logger()

_TIMEOUT_SECONDS = 30.0


class SftpClient(Protocol):
    """What the mailbox asks of an open SFTP session (paramiko's `SFTPClient` has it)."""

    def listdir(self, path: str = ".") -> list[str]: ...

    def putfo(self, fl: Any, remotepath: str) -> Any: ...

    def getfo(self, remotepath: str, fl: Any) -> Any: ...

    def remove(self, path: str) -> None: ...

    def close(self) -> None: ...


def fingerprint(key_bytes: bytes) -> str:
    """The SHA-256 fingerprint of a public key, as OpenSSH prints it."""
    digest = hashlib.sha256(key_bytes).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _clean_folder(folder: str) -> str:
    text = folder.strip() or "."
    if ".." in text.split("/"):
        raise ValueError("a mailbox folder may not climb out of the account")
    return text


def _clean_name(name: str) -> str:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError("a mailbox file name is one plain name")
    return name


class SftpMailbox:
    """Implements `FileMailbox` over SFTP."""

    def __init__(
        self,
        *,
        host: str,
        username: str,
        host_key: str,
        port: int = 22,
        password: str = "",
        private_key: str = "",
        open_client: Callable[[], tuple[SftpClient, Callable[[], None]]] | None = None,
    ) -> None:
        self._host = host.strip()
        self._port = port
        self._username = username.strip()
        self._host_key = host_key.strip()
        self._password = password
        self._private_key = private_key
        self._open_client = open_client

    @property
    def configured(self) -> bool:
        return bool(
            self._host
            and self._username
            and self._host_key
            and (self._password or self._private_key)
        )

    # ---- one session -----------------------------------------------------------------

    def _paramiko_client(self) -> tuple[SftpClient, Callable[[], None]]:
        try:
            paramiko: Any = importlib.import_module("paramiko")
        except ImportError as exc:
            raise NotConnected("the SFTP library is not installed in this environment") from exc
        try:
            transport: Any = paramiko.Transport((self._host, self._port))
            transport.banner_timeout = _TIMEOUT_SECONDS
            transport.start_client(timeout=_TIMEOUT_SECONDS)
        except Exception as exc:
            raise NoAnswer("the clearinghouse's SFTP server could not be reached") from exc
        try:
            seen = fingerprint(transport.get_remote_server_key().asbytes())
            if not hmac.compare_digest(seen, self._host_key):
                raise NotConnected("the SFTP server's host key does not match the one set up")
            if self._private_key:
                key = self._load_key(paramiko)
                transport.auth_publickey(self._username, key)
            else:
                transport.auth_password(self._username, self._password)
            if not transport.is_authenticated():
                raise NotConnected("the SFTP server refused our sign-in")
            client: SftpClient = paramiko.SFTPClient.from_transport(transport)
        except NotConnected:
            transport.close()
            raise
        except Exception as exc:
            transport.close()
            raise NotConnected("the SFTP server refused our sign-in") from exc

        def close() -> None:
            client.close()
            transport.close()

        return client, close

    def _load_key(self, paramiko: Any) -> Any:
        for kind in ("Ed25519Key", "ECDSAKey", "RSAKey"):
            loader = getattr(paramiko, kind, None)
            if loader is None:
                continue
            try:
                return loader.from_private_key(io.StringIO(self._private_key))
            except Exception:
                continue
        raise NotConnected("the SFTP private key could not be read")

    def _session[T](self, work: Callable[[SftpClient], T]) -> T:
        if not self.configured:
            raise NotConnected("the SFTP mailbox is not set up yet")
        opener = self._open_client or self._paramiko_client
        client, close = opener()
        try:
            return work(client)
        except NotConnected, NoAnswer:
            raise
        except FileNotFoundError:
            raise
        except OSError as exc:
            _log.warning("sftp.failed", error=type(exc).__name__)
            raise OutsideSystemError("the SFTP mailbox did not do what was asked") from exc
        finally:
            close()

    # ---- the port --------------------------------------------------------------------

    def put(self, *, folder: str, name: str, content: bytes) -> None:
        path = posixpath.join(_clean_folder(folder), _clean_name(name))
        self._session(lambda client: client.putfo(io.BytesIO(content), path))

    def names(self, *, folder: str) -> Sequence[str]:
        where = _clean_folder(folder)
        return self._session(lambda client: sorted(client.listdir(where)))

    def get(self, *, folder: str, name: str) -> bytes:
        path = posixpath.join(_clean_folder(folder), _clean_name(name))

        def read(client: SftpClient) -> bytes:
            sink = io.BytesIO()
            client.getfo(path, sink)
            return sink.getvalue()

        return self._session(read)

    def remove(self, *, folder: str, name: str) -> None:
        path = posixpath.join(_clean_folder(folder), _clean_name(name))
        self._session(lambda client: client.remove(path))
