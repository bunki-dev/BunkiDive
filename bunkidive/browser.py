"""DOM-aware browser mode via the Chrome DevTools Protocol (CDP).

When Chrome is launched with ``--remote-debugging-port=9222`` BunkiDive can
read the page's own DOM -- real buttons, links and fields with accessible
names -- instead of guessing from pixels. That is faster and far more
reliable; vision remains the fallback when CDP is not reachable.

Safety notes, enforced here as well as in the deterministic safety gate:

* Password field *values are never read* -- the snapshot collector omits
  them in the page, before anything crosses the wire.
* :meth:`BrowserBackend.fill` refuses password fields outright
  (``ValueError``); credentials are typed by the user, never the agent.
* :meth:`BrowserBackend.goto` refuses ``file:``, ``javascript:``,
  ``data:`` and every other non-http(s) scheme.

The transport is a minimal stdlib RFC 6455 websocket client -- no
third-party dependency, and it degrades to a plain-English ``health()``
message when Chrome is not listening. :class:`MockBrowserBackend` gives
tests and demos the same interface with recorded actions.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
import urllib.parse
import urllib.request
from typing import Callable, Protocol

from .semantic import Element

__all__ = [
    "Transport",
    "CDPTransport",
    "discover_targets",
    "BrowserBackend",
    "MockBrowserBackend",
    "make_browser_backend",
    "DEFAULT_CDP_HTTP_URL",
]

DEFAULT_CDP_HTTP_URL = "http://127.0.0.1:9222"
_ENABLE_HINT = (
    "Launch Chrome with remote debugging, e.g. "
    "chrome.exe --remote-debugging-port=9222 "
    "--user-data-dir=%TEMP%\\bunkidive-chrome, then try again. "
    "Until then BunkiDive falls back to screen (vision) mode."
)
_ALLOWED_SCHEMES = ("http", "https", "about")


class Transport(Protocol):
    """A CDP transport: send one method, return its ``result`` dict."""

    def __call__(self, method: str, params: dict) -> dict: ...


# --------------------------------------------------------------------------
# Minimal RFC 6455 websocket client (client frames masked, as required)
# --------------------------------------------------------------------------

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class CDPTransport:
    """JSON-RPC over a ``ws://`` (or ``wss://``) CDP websocket.

    Connects eagerly. Calls are serialised with a lock; protocol events
    (messages without a matching ``id``) are ignored while waiting for a
    reply. Text-frame fragmentation and ping/pong are handled; binary
    frames are decoded as UTF-8 since CDP only speaks JSON text.
    """

    def __init__(self, ws_url: str, timeout: float = 10.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
            raise ValueError(f"not a websocket URL: {ws_url!r}")
        self.ws_url = ws_url
        self._timeout = timeout
        self._lock = threading.Lock()
        self._next_id = 0
        self._buffer = bytearray()
        self._closed = False

        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        sock = socket.create_connection((parsed.hostname, port), timeout=timeout)
        if parsed.scheme == "wss":
            sock = ssl.create_default_context().wrap_socket(
                sock, server_hostname=parsed.hostname
            )
        sock.settimeout(timeout)
        self._sock = sock
        try:
            self._handshake(parsed)
        except Exception:
            sock.close()
            raise

    # -- handshake ------------------------------------------------------
    def _handshake(self, parsed: urllib.parse.ParseResult) -> None:
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self._sock.sendall(request.encode("ascii"))
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("Chrome closed the connection during handshake")
            header += chunk
            if len(header) > 65536:
                raise ConnectionError("oversized websocket handshake response")
        head, _, rest = header.partition(b"\r\n\r\n")
        self._buffer.extend(rest)  # frame bytes may arrive with the headers
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1")
        if " 101" not in status_line:
            raise ConnectionError(f"websocket upgrade refused: {status_line}")
        expected = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        for line in head.decode("latin-1").split("\r\n")[1:]:
            name, _, value = line.partition(":")
            if name.strip().lower() == "sec-websocket-accept":
                if value.strip() != expected:
                    raise ConnectionError("bad Sec-WebSocket-Accept from Chrome")
                break

    # -- framing --------------------------------------------------------
    def _recv_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("Chrome closed the websocket")
            self._buffer.extend(chunk)
        out = bytes(self._buffer[:count])
        del self._buffer[:count]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        """Read one complete message, answering pings along the way."""
        fragments: list[bytes] = []
        while True:
            first, second = self._recv_exact(2)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))

            if opcode == 0x9:  # ping -> pong, same payload
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong: nothing to do
                continue
            if opcode == 0x8:  # close
                raise ConnectionError("Chrome closed the websocket")
            if opcode in (0x1, 0x2, 0x0):  # text / binary / continuation
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", "replace")
                continue
            # Unknown opcode: ignore the frame rather than dying.

    # -- JSON-RPC -------------------------------------------------------
    def __call__(self, method: str, params: dict) -> dict:
        with self._lock:
            if self._closed:
                raise ConnectionError("CDP transport is closed")
            self._next_id += 1
            call_id = self._next_id
            self._send_frame(
                0x1,
                json.dumps(
                    {"id": call_id, "method": method, "params": params or {}}
                ).encode("utf-8"),
            )
            while True:
                message = json.loads(self._recv_message())
                if message.get("id") != call_id:
                    continue  # a protocol event, not our reply
                if "error" in message:
                    error = message["error"] or {}
                    raise RuntimeError(
                        f"CDP {method} failed: "
                        f"{error.get('message', error)}"
                    )
                result = message.get("result")
                return result if isinstance(result, dict) else {}

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass

    def __enter__(self) -> "CDPTransport":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# --------------------------------------------------------------------------
# Target discovery
# --------------------------------------------------------------------------

def discover_targets(
    cdp_http_url: str = DEFAULT_CDP_HTTP_URL,
    opener: Callable | None = None,
) -> list[dict]:
    """List CDP targets via ``GET {cdp_http_url}/json``.

    ``opener`` is injectable for tests: it is called with the URL and must
    return a context manager (or file-like/bytes/str) yielding the JSON
    body. Defaults to :func:`urllib.request.urlopen` with a short timeout.
    """
    url = cdp_http_url.rstrip("/") + "/json"
    if opener is None:
        def opener(u: str):  # noqa: F811 - intentional default
            return urllib.request.urlopen(u, timeout=3)
    response = opener(url)
    if hasattr(response, "__enter__"):
        with response as handle:
            body = handle.read()
    elif hasattr(response, "read"):
        body = response.read()
    else:
        body = response
    if isinstance(body, bytes):
        body = body.decode("utf-8", "replace")
    targets = json.loads(body)
    if not isinstance(targets, list):
        raise ValueError(f"unexpected /json response from {url}")
    return [t for t in targets if isinstance(t, dict)]


def _validate_url(url: str) -> str:
    """Normalise a navigation URL, refusing dangerous schemes."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("empty URL")
    if cleaned == "about:blank":
        return cleaned
    parsed = urllib.parse.urlparse(cleaned)
    if not parsed.scheme:
        # Bare domain like "seek.com.au/jobs" -- assume https.
        if "." in cleaned.split("/", 1)[0]:
            cleaned = "https://" + cleaned
            parsed = urllib.parse.urlparse(cleaned)
        else:
            raise ValueError(f"not a URL: {url!r}")
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError(
            f"refusing to navigate to {parsed.scheme}: URLs -- "
            "only http/https pages are allowed"
        )
    if parsed.scheme.lower() == "about" and cleaned != "about:blank":
        raise ValueError(f"refusing to navigate to {cleaned!r}")
    return cleaned


# JS collector run in the page. It stamps each element with data-bd-id so
# click/fill can find exactly the node the snapshot described. Password
# values are omitted here, in the page, never read by Python at all.
_SNAPSHOT_JS = r"""
(() => {
  const selector = [
    'a[href]', 'button', 'input', 'select', 'textarea', 'label',
    '[role="button"]', '[role="link"]', '[role="textbox"]',
    '[role="checkbox"]', '[role="radio"]', '[role="menuitem"]',
    '[role="tab"]', '[role="combobox"]', '[role="searchbox"]',
    '[contenteditable="true"]'
  ].join(',');
  const roleFor = (el) => {
    const explicit = (el.getAttribute('role') || '').toLowerCase();
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'label') return 'text';
    if (tag === 'input') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      if (['submit', 'button', 'reset', 'image'].includes(type)) return 'button';
      if (type === 'search') return 'searchbox';
      return 'textbox';
    }
    return 'textbox';
  };
  const labelFor = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria && aria.trim()) return aria.trim();
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const text = labelledBy.split(/\s+/)
        .map(id => (document.getElementById(id) || {}).innerText || '')
        .join(' ').trim();
      if (text) return text;
    }
    if (el.labels && el.labels.length) {
      const text = [...el.labels].map(l => l.innerText || '').join(' ').trim();
      if (text) return text;
    }
    const own = (el.innerText || el.textContent || '').trim();
    if (own) return own;
    return (el.getAttribute('placeholder') || el.getAttribute('title') ||
            el.getAttribute('alt') || el.getAttribute('name') || '').trim();
  };
  const out = [];
  const nodes = document.querySelectorAll(selector);
  for (const el of nodes) {
    if (out.length >= 300) break;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'input' && type === 'hidden') continue;
    const id = 'bd-' + out.length;
    el.setAttribute('data-bd-id', id);
    const attrs = {tag: tag};
    if (type) attrs.type = type;
    if (tag === 'a' && el.href) attrs.href = el.href;
    if (el.disabled) attrs.disabled = true;
    // NEVER read a password value. Other field values help the planner
    // see what is already filled in; compact_context redacts passwords
    // again as defence in depth.
    if (type !== 'password' &&
        (tag === 'input' || tag === 'textarea' || tag === 'select') &&
        el.value) {
      attrs.value = String(el.value).slice(0, 200);
    }
    const name = labelFor(el).replace(/\s+/g, ' ').slice(0, 200);
    const text = (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 200);
    out.push({
      id: id,
      role: roleFor(el),
      name: name,
      text: text === name ? '' : text,
      rect: [
        Math.max(0, Math.min(1000, Math.round(rect.left / window.innerWidth * 1000))),
        Math.max(0, Math.min(1000, Math.round(rect.top / window.innerHeight * 1000))),
        Math.max(0, Math.min(1000, Math.round(rect.right / window.innerWidth * 1000))),
        Math.max(0, Math.min(1000, Math.round(rect.bottom / window.innerHeight * 1000)))
      ],
      attrs: attrs
    });
  }
  return out;
})()
"""


def _find_js(element_id: str) -> str:
    """JS expression locating a snapshot element by its data-bd-id."""
    selector = f'[data-bd-id="{element_id}"]'
    return f"document.querySelector({json.dumps(selector)})"


class BrowserBackend:
    """Real browser backend over CDP. All actions return outcome strings.

    With no ``transport`` the backend lazily discovers Chrome's page
    target on first use and opens a :class:`CDPTransport` to it. An
    injected transport (any callable matching :class:`Transport`) is used
    as-is, which is how tests drive this class without Chrome.
    """

    def __init__(
        self,
        transport: Transport | None = None,
        cdp_http_url: str = DEFAULT_CDP_HTTP_URL,
        *,
        timeout: float = 10.0,
    ) -> None:
        self._transport = transport
        self._owns_transport = False
        self.cdp_http_url = cdp_http_url
        self._timeout = timeout
        self._by_id: dict[str, Element] = {}
        self._target_id: str = ""

    # -- plumbing -------------------------------------------------------
    def _ensure_transport(self) -> Transport:
        if self._transport is not None:
            return self._transport
        targets = discover_targets(self.cdp_http_url)
        pages = [
            t for t in targets
            if t.get("type") == "page" and t.get("webSocketDebuggerUrl")
        ]
        if not pages:
            raise RuntimeError(
                "Chrome DevTools is reachable but no page tab was found. "
                + _ENABLE_HINT
            )
        self._target_id = str(pages[0].get("id", ""))
        self._transport = CDPTransport(
            str(pages[0]["webSocketDebuggerUrl"]), timeout=self._timeout
        )
        self._owns_transport = True
        return self._transport

    def _call(self, method: str, params: dict | None = None) -> dict:
        return self._ensure_transport()(method, params or {})

    def _evaluate(self, expression: str):
        result = self._call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        })
        if result.get("exceptionDetails"):
            detail = result["exceptionDetails"]
            text = (
                (detail.get("exception") or {}).get("description")
                or detail.get("text")
                or "page script error"
            )
            raise RuntimeError(f"page evaluation failed: {text}")
        return (result.get("result") or {}).get("value")

    def close(self) -> None:
        if self._owns_transport and isinstance(self._transport, CDPTransport):
            self._transport.close()
        self._transport = None
        self._owns_transport = False

    # -- interface ------------------------------------------------------
    def health(self) -> tuple[bool, str]:
        """(ok, plain-English detail). Never raises."""
        if self._transport is not None:
            try:
                version = self._transport("Browser.getVersion", {})
            except Exception as exc:  # noqa: BLE001 - health reports, not raises
                return False, f"Browser transport not responding ({exc}). " + _ENABLE_HINT
            product = version.get("product") or "Chrome"
            return True, f"Browser mode ready via CDP ({product})."
        try:
            targets = discover_targets(self.cdp_http_url)
        except Exception as exc:  # noqa: BLE001
            return False, (
                f"Chrome DevTools not reachable at {self.cdp_http_url} ({exc}). "
                + _ENABLE_HINT
            )
        pages = [t for t in targets if t.get("type") == "page"]
        if not pages:
            return False, (
                f"Chrome DevTools reachable at {self.cdp_http_url} but no "
                "page tab is open. Open a tab, or " + _ENABLE_HINT
            )
        title = pages[0].get("title") or pages[0].get("url") or "untitled"
        return True, f"Browser mode ready: Chrome tab \"{title}\" via {self.cdp_http_url}."

    def snapshot(self) -> list[Element]:
        """Interactive DOM elements of the current page, normalised rects."""
        raw = self._evaluate(_SNAPSHOT_JS) or []
        elements: list[Element] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            attrs = dict(item.get("attrs") or {})
            if str(attrs.get("type", "")).lower() == "password":
                attrs.pop("value", None)  # belt and braces; JS omits it too
            rect = item.get("rect") or (0, 0, 0, 0)
            elements.append(Element(
                id=str(item.get("id", "")),
                kind="browser",
                role=str(item.get("role", "text")),
                name=str(item.get("name", "")),
                text=str(item.get("text", "")),
                rect=tuple(rect),  # type: ignore[arg-type]
                attrs=attrs,
            ))
        self._by_id = {el.id: el for el in elements}
        return elements

    def click(self, element: Element) -> str:
        if not element.id:
            raise ValueError("element has no id; take a snapshot first")
        found = self._evaluate(
            f"(() => {{ const el = {_find_js(element.id)};"
            " if (!el) return false;"
            " el.scrollIntoView({block: 'center'}); el.click(); return true; })()"
        )
        if not found:
            return (
                f'Could not click "{element.label}": it is no longer on '
                "the page. Take a fresh snapshot."
            )
        return f'Clicked "{element.label}".'

    def fill(self, element: Element, value: str) -> str:
        """Set a field's value and fire input/change. Refuses passwords."""
        if element.is_password:
            raise ValueError(
                "refusing to fill a password field -- credentials are "
                "typed by you, never by the agent"
            )
        if not element.id:
            raise ValueError("element has no id; take a snapshot first")
        outcome = self._evaluate(
            f"(() => {{ const el = {_find_js(element.id)};"
            " if (!el) return 'missing';"
            " if ((el.getAttribute('type') || '').toLowerCase() === 'password')"
            "   return 'password';"
            " el.focus();"
            " const proto = el.tagName === 'TEXTAREA'"
            "   ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;"
            " const setter = Object.getOwnPropertyDescriptor(proto, 'value');"
            f" const value = {json.dumps(value)};"
            " if (setter && setter.set && el.tagName !== 'SELECT') {"
            "   setter.set.call(el, value);"
            " } else if (el.isContentEditable) {"
            "   el.textContent = value;"
            " } else { el.value = value; }"
            " el.dispatchEvent(new Event('input', {bubbles: true}));"
            " el.dispatchEvent(new Event('change', {bubbles: true}));"
            " return 'ok'; })()"
        )
        if outcome == "password":
            raise ValueError(
                "refusing to fill a password field -- credentials are "
                "typed by you, never by the agent"
            )
        if outcome != "ok":
            return (
                f'Could not fill "{element.label}": it is no longer on '
                "the page. Take a fresh snapshot."
            )
        # Never echo the value back: it may be personal data.
        return f'Filled "{element.label}".'

    def goto(self, url: str) -> str:
        target = _validate_url(url)
        result = self._call("Page.navigate", {"url": target})
        self._by_id = {}
        if result.get("errorText"):
            return f"Navigation to {target} failed: {result['errorText']}"
        return f"Navigated to {target}."

    def extract_text(self, query: str = "") -> str:
        """Visible page text (<= 2000 chars), or a snippet around ``query``.

        Returns ``""`` when ``query`` is given but not found on the page.
        """
        if query:
            snippet = self._evaluate(
                "(() => { const text = document.body ? document.body.innerText : '';"
                f" const needle = {json.dumps(query)};"
                " const at = text.toLowerCase().indexOf(needle.toLowerCase());"
                " if (at < 0) return '';"
                " return text.slice(Math.max(0, at - 400), at + 1600); })()"
            )
        else:
            snippet = self._evaluate(
                "(document.body ? document.body.innerText : '').slice(0, 2000)"
            )
        return str(snippet or "")[:2000]

    def tab_new(self, url: str = "about:blank") -> str:
        target = _validate_url(url)
        self._call("Target.createTarget", {"url": target})
        return f"Opened a new tab at {target}."

    def tab_close(self) -> str:
        self._call("Page.close", {})
        self._by_id = {}
        return "Closed the current tab."

    def tab_back(self) -> str:
        history = self._call("Page.getNavigationHistory", {})
        entries = history.get("entries") or []
        index = history.get("currentIndex", 0)
        if not entries or index <= 0:
            return "No previous page in this tab's history."
        self._call(
            "Page.navigateToHistoryEntry",
            {"entryId": entries[index - 1].get("id")},
        )
        self._by_id = {}
        return "Went back to the previous page."

    @property
    def current_url(self) -> str:
        return str(self._evaluate("location.href") or "")

    @property
    def title(self) -> str:
        return str(self._evaluate("document.title") or "")


class MockBrowserBackend:
    """In-memory browser backend for tests and demos; records ``actions``.

    Actions are recorded as tuples, e.g. ``("click", "bd-3")``,
    ``("fill", "bd-5", value)``, ``("goto", url)``, ``("tab_new", url)``,
    ``("tab_close",)``, ``("tab_back",)``. The same refusals apply as the
    real backend: password fills and dangerous URL schemes raise
    ``ValueError`` and are not recorded.
    """

    def __init__(
        self,
        elements: list[Element] | tuple[Element, ...],
        page_text: str = "",
        *,
        url: str = "about:blank",
        title: str = "",
    ) -> None:
        self._elements = list(elements)
        self._page_text = page_text
        self._url = url
        self._title = title
        self.actions: list[tuple] = []

    def health(self) -> tuple[bool, str]:
        return True, "Mock browser backend (test/demo) -- no real Chrome connected."

    def snapshot(self) -> list[Element]:
        return list(self._elements)

    def click(self, element: Element) -> str:
        self.actions.append(("click", element.id))
        return f'Clicked "{element.label}".'

    def fill(self, element: Element, value: str) -> str:
        if element.is_password:
            raise ValueError(
                "refusing to fill a password field -- credentials are "
                "typed by you, never by the agent"
            )
        self.actions.append(("fill", element.id, value))
        return f'Filled "{element.label}".'

    def goto(self, url: str) -> str:
        target = _validate_url(url)
        self.actions.append(("goto", target))
        self._url = target
        return f"Navigated to {target}."

    def extract_text(self, query: str = "") -> str:
        if not query:
            return self._page_text[:2000]
        at = self._page_text.lower().find(query.lower())
        if at < 0:
            return ""
        return self._page_text[max(0, at - 400): at + 1600][:2000]

    def tab_new(self, url: str = "about:blank") -> str:
        target = _validate_url(url)
        self.actions.append(("tab_new", target))
        self._url = target
        return f"Opened a new tab at {target}."

    def tab_close(self) -> str:
        self.actions.append(("tab_close",))
        return "Closed the current tab."

    def tab_back(self) -> str:
        self.actions.append(("tab_back",))
        return "Went back to the previous page."

    @property
    def current_url(self) -> str:
        return self._url

    @property
    def title(self) -> str:
        return self._title


def make_browser_backend(
    cdp_url: str = DEFAULT_CDP_HTTP_URL,
) -> BrowserBackend:
    """Return a browser backend for ``cdp_url`` without connecting yet.

    Construction never touches the network; call ``health()`` on the
    result to learn whether Chrome is actually listening, and fall back
    to screen mode when it is not.
    """
    return BrowserBackend(cdp_http_url=cdp_url)
