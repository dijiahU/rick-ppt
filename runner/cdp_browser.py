"""A dedicated, logged-in Edge driven directly over the DevTools protocol (pipe mode).

No browser extension and no DevTools network port: the host launches Edge with
--remote-debugging-pipe and its own profile directory, routing outbound HTTPS
through an internal loopback-only IP-pinned CONNECT relay. The tool only reads:
open a URL, return visible text, links and one screenshot.
"""
import atexit
import base64
import io
import ipaddress
import json
import os
import re
import select
import shlex
import signal
import socket
import subprocess
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

import shutil
import sys

import web_media


def find_browser():
    """Edge (or Chrome) on macOS/Linux; PPTX_BROWSER_EXECUTABLE overrides."""
    override = os.environ.get('PPTX_BROWSER_EXECUTABLE')
    if override:
        return override
    known = ['/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
             '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
    for name in ('microsoft-edge', 'microsoft-edge-stable', 'google-chrome', 'chromium'):
        found = shutil.which(name)
        if found:
            known.append(found)
    return next((p for p in known if Path(p).is_file()), known[0])


EDGE = find_browser()
# Outside the repository: it holds the operator's site cookies and must never be committed.
PROFILE = Path.home() / '.rick-ppt' / 'edge-profile'
TOOL = 'pptx_browse'
VIEWPORT = (1366, 900)
MAX_REFERENCE_BYTES = 15 * 1024 * 1024
_PAGE_LEFT_AUTHORIZED_SITES = 'Page left the authorized sites.'
_PAGE_FAILED_TO_LOAD = 'Page failed to load.'

READ_PAGE = '''(() => {
  const text = (document.body ? document.body.innerText : '').replace(/\\n{3,}/g, '\\n\\n').slice(0, 8000);
  const seen = new Set(); const links = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href; const label = (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    if (!href.startsWith('http') || seen.has(href) || label.length < 2) continue;
    seen.add(href); links.push({text: label.slice(0, 120), href});
    if (links.length >= 40) break;
  }
  const pinterest = /(^|\\.)pinterest\\.com$/.test(location.hostname);
  const gridHost = /(^|\\.)(?:designspiration\\.com|dribbble\\.com|are\\.na|pitch\\.com|behance\\.net|cosmos\\.so|savee\\.com|pentagram\\.com|readymag\\.com|divisare\\.com)$/.test(location.hostname);
  const bestSrc = i => {
    if (pinterest) return i.currentSrc || i.src || '';
    const raw = i.srcset || '';
    let best = '', bestScore = -1;
    for (const m of raw.matchAll(/(?:^|,\\s+)(https:\\/\\/\\S+)(?:\\s+([\\d.]+)[wx])?/g)) {
      const score = parseFloat(m[2]) || 0;
      if (score >= bestScore) { bestScore = score; best = m[1]; }
    }
    return best || i.currentSrc || i.src || '';
  };
  const adNoise = /favicon|logo|avatar|icon|gravatar|sprite|sponsor|partner|cookie|badge|emoji|placeholder|spinner|loader|callout|\\/navigation\\/|vip\\.graphics|graphicriver|envato|designspace|turnkey|print\\s*ready|300\\s*dpi|just\\s+drag|your\\s+website\\s+in\\s+framer|website\\s+builder\\s+that\\s+doesn|promoted/i;
  const hostNow = location.hostname.replace(/^www\\./, '');
  const seenSrc = new Set();
  const images = [];
  for (const i of document.images) {
    const src = bestSrc(i);
    if (!src || seenSrc.has(src)) continue;
    const alt = (i.alt || '').slice(0, 160);
    const pin = (i.closest('a') || {}).href || null;
    if (pinterest) {
      if (!(i.naturalWidth >= 150 && src.startsWith('https://i.pinimg.com/'))) continue;
    } else {
      if (hostNow === 'behance.net' && (i.naturalWidth < 320 || i.naturalHeight < 220)) continue;
      if (!(src.startsWith('https://') && i.naturalWidth >= (gridHost ? 220 : 400)
            && i.naturalHeight >= (gridHost ? 160 : 250)
            && !/\\.svg(?:[?#]|$)/i.test(src)
            && !adNoise.test(src + ' ' + alt + ' ' + (pin || '')))) continue;
      if (hostNow !== 'readymag.com' && /readymag\\.com/i.test(alt + ' ' + (pin || ''))) continue;
    }
    seenSrc.add(src);
    images.push({src, alt, pin});
    if (images.length >= 24) break;
  }
  if (typeof window !== 'undefined' && window.scrollY > 0) window.scrollTo(0, 0);
  return {title: document.title, url: location.href, text, links, images};
})()'''


class CdpError(RuntimeError):
    pass


class _PageLoadError(CdpError):
    pass


def _parse_connect_host(request_line):
    """Parse a strict `CONNECT <host>:443 HTTP/1.x` request line or return None."""
    parts = request_line.split(' ')
    if len(parts) != 3 or parts[0] != 'CONNECT' or parts[2] not in ('HTTP/1.0', 'HTTP/1.1'):
        return None
    authority = parts[1]
    if not authority or any(ch in authority for ch in '@/\\?# \t\r\n'):
        return None
    host, sep, port = authority.rpartition(':')
    if not sep or port != '443' or not host:
        return None
    if host.startswith('['):
        if not host.endswith(']'):
            return None
        return host[1:-1]
    if ':' in host:
        return None
    return host


def _read_http_head(conn, *, limit=8192, timeout=8.0):
    conn.settimeout(timeout)
    buf = bytearray()
    while b'\r\n\r\n' not in buf:
        if len(buf) >= limit:
            raise ValueError('HTTP header too large')
        chunk = conn.recv(min(4096, limit - len(buf)))
        if not chunk:
            raise EOFError('Connection closed before end of headers')
        buf.extend(chunk)
    head, _, rest = bytes(buf).partition(b'\r\n\r\n')
    return head, rest


def _relay_streams(client, upstream, stop_event, *, idle_timeout=60.0):
    client.setblocking(False)
    upstream.setblocking(False)
    peer = {client: upstream, upstream: client}
    readers = [client, upstream]
    last_active = time.monotonic()
    while readers and not stop_event.is_set():
        if time.monotonic() - last_active > idle_timeout:
            return
        try:
            ready, _, _ = select.select(readers, [], [], 0.5)
        except (OSError, ValueError):
            return
        for src in ready:
            try:
                data = src.recv(32768)
            except BlockingIOError:
                continue
            except OSError:
                return
            dst = peer[src]
            if not data:
                readers.remove(src)
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                continue
            last_active = time.monotonic()
            view = memoryview(data)
            while view and not stop_event.is_set():
                try:
                    sent = dst.send(view)
                except BlockingIOError:
                    try:
                        _, writable, _ = select.select([], [dst], [], 1.0)
                    except (OSError, ValueError):
                        return
                    if not writable and time.monotonic() - last_active > idle_timeout:
                        return
                    continue
                except OSError:
                    return
                if sent == 0:
                    return
                view = view[sent:]


class _PinnedConnectProxy:
    """Loopback-only CONNECT-443 relay that pins every outbound connection to a verified global IP."""

    def __init__(self, upstream_proxy=None):
        self.upstream_proxy = upstream_proxy
        self._stop = threading.Event()
        self._conns_lock = threading.Lock()
        self._conns = set()
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._server.bind(('127.0.0.1', 0))
            self._server.listen(64)
            self._server.settimeout(0.5)
        except OSError:
            self._server.close()
            raise
        self.port = self._server.getsockname()[1]
        self.url = f'http://127.0.0.1:{self.port}'
        self._thread = threading.Thread(target=self._serve, name='cdp-pinned-proxy', daemon=True)
        self._thread.start()

    def _track(self, sock):
        with self._conns_lock:
            if self._stop.is_set():
                try:
                    sock.close()
                except OSError:
                    pass
                return False
            self._conns.add(sock)
            return True

    def _untrack(self, sock):
        with self._conns_lock:
            self._conns.discard(sock)
        try:
            sock.close()
        except OSError:
            pass

    def _serve(self):
        while not self._stop.is_set():
            try:
                client, addr = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not addr or addr[0] != '127.0.0.1':
                client.close()
                continue
            threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()

    def _open_pinned(self, pinned_ip):
        if self._stop.is_set():
            raise OSError('Relay is closing')
        if self.upstream_proxy:
            parsed = urlsplit(self.upstream_proxy)
            up = socket.create_connection((parsed.hostname, parsed.port), timeout=8.0)
            if not self._track(up):
                raise OSError('Relay is closing')
            target = f'[{pinned_ip}]:443' if ':' in pinned_ip else f'{pinned_ip}:443'
            try:
                up.sendall(f'CONNECT {target} HTTP/1.1\r\nHost: {target}\r\nProxy-Connection: Keep-Alive\r\n\r\n'.encode('ascii'))
                head, rest = _read_http_head(up, timeout=8.0)
                status_line = head.split(b'\r\n', 1)[0].split(None, 2)
                if len(status_line) < 2 or not status_line[0].startswith(b'HTTP/') or status_line[1] != b'200':
                    raise OSError('Upstream proxy rejected pinned CONNECT')
                return up, rest
            except Exception:
                self._untrack(up)
                raise
        up = socket.create_connection((pinned_ip, 443), timeout=8.0)
        if not self._track(up):
            raise OSError('Relay is closing')
        return up, b''

    def _handle_client(self, client):
        if not self._track(client):
            return
        upstream = None
        try:
            head, client_rest = _read_http_head(client, timeout=8.0)
            first_line = head.split(b'\r\n', 1)[0].decode('latin1')
            host = _parse_connect_host(first_line)
            pinned = _resolve_public_ip(host, timeout=5.0) if host else None
            if not pinned or self._stop.is_set():
                client.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                return
            try:
                upstream, up_rest = self._open_pinned(pinned)
            except (OSError, ValueError):
                client.sendall(b'HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                return
            if not self._track(upstream):
                upstream = None
                return
            client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            if up_rest:
                client.sendall(up_rest)
            if client_rest:
                upstream.sendall(client_rest)
            _relay_streams(client, upstream, self._stop)
        except (OSError, ValueError, EOFError):
            pass
        finally:
            if upstream is not None:
                self._untrack(upstream)
            self._untrack(client)

    def close(self):
        self._stop.set()
        try:
            self._server.close()
        except OSError:
            pass
        with self._conns_lock:
            sockets = list(self._conns)
            self._conns.clear()
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=1.5)


class PipeBrowser:
    """Minimal CDP client over Edge's --remote-debugging-pipe (NUL-separated JSON)."""

    def __init__(self, profile=PROFILE, executable=EDGE, headless=True):
        self.profile = Path(profile); self.executable = executable; self.headless = headless
        self.proc = None
        self.next_id = 0
        self.lock = threading.RLock()
        self._start_lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._shot_lock = threading.Lock()
        self.pending_calls = {}
        self.pending_events = {}
        self._reader = None
        self._guard_workers = {}
        self._pipe_error = None
        self._stopped = threading.Event()
        self._ephemeral = None
        self.to_browser = None; self.from_browser = None
        self._fetch_guards = {}; self._allowed_targets = set()
        self._blocked_documents = {}; self._main_frames = {}
        self._creating_targets = 0
        self._deferred_targets = set()
        self._relay = None

    def _matches_orphan_edge(self, cmd):
        try:
            argv = shlex.split(cmd)
        except ValueError:
            argv = cmd.split()
        # Handle executable paths containing spaces on macOS (e.g. /Applications/Microsoft Edge.app/...).
        exe = str(self.executable)
        if not (cmd.startswith(exe + ' ') or (argv and Path(argv[0]).name == Path(exe).name)):
            return False
        tail = cmd[len(exe):].strip() if cmd.startswith(exe + ' ') else cmd
        try:
            tokens = shlex.split(tail)
        except ValueError:
            tokens = tail.split()
        expected_dir = f'--user-data-dir={self.profile}'
        return '--remote-debugging-pipe' in tokens and expected_dir in tokens

    def _cleanup_stale_or_orphan_lock(self):
        lock = self.profile / 'SingletonLock'
        if not lock.is_symlink():
            return False
        try:
            target = os.readlink(lock)
        except OSError:
            return False
        host, sep, pid_text = target.rpartition('-')
        if not sep or not pid_text.isdigit() or host != socket.gethostname():
            return False
        pid = int(pid_text)
        alive = True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            alive = False
        except PermissionError:
            alive = True
        if alive:
            # Reclaim only orphaned dedicated-profile --remote-debugging-pipe Edge processes (ppid == 1).
            try:
                info = subprocess.run(['ps', '-p', str(pid), '-o', 'ppid=,command='],
                                      capture_output=True, text=True, timeout=5)
                line = info.stdout.strip()
                parts = line.split(None, 1)
                if len(parts) != 2 or parts[0] != '1':
                    return False
                if not self._matches_orphan_edge(parts[1]):
                    return False
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.kill(pid, sig)
                    except ProcessLookupError:
                        break
                    deadline = time.monotonic() + (2.0 if sig == signal.SIGTERM else 0.5)
                    while time.monotonic() < deadline:
                        try:
                            os.kill(pid, 0)
                        except ProcessLookupError:
                            alive = False
                            break
                        time.sleep(0.1)
                    if not alive:
                        break
            except (OSError, subprocess.SubprocessError):
                return False
        if alive:
            return False
        for name in ('SingletonLock', 'SingletonSocket', 'SingletonCookie'):
            try:
                (self.profile / name).unlink()
            except OSError:
                pass
        return True

    def _launch(self, profile_dir, *, force_headless=False):
        try:
            proxy = web_media.local_proxy()
        except web_media.MediaError as error:
            raise CdpError(str(error)) from error
        if self._relay is not None:
            self._relay.close()
            self._relay = None
        try:
            relay = _PinnedConnectProxy(proxy)
        except OSError as error:
            raise CdpError(f'Failed to start pinned browser relay: {error}') from error
        self._relay = relay
        profile_dir.mkdir(parents=True, exist_ok=True)
        to_browser_r, to_browser_w = os.pipe()
        from_browser_r, from_browser_w = os.pipe()
        self.to_browser, self.from_browser = to_browser_w, from_browser_r
        def wire():  # Edge reads commands on fd 3 and writes replies on fd 4.
            r, w = os.dup(to_browser_r), os.dup(from_browser_w)  # move clear of 3/4 first
            os.dup2(r, 3); os.dup2(w, 4)
        args = [self.executable, '--remote-debugging-pipe', f'--user-data-dir={profile_dir}', '--no-first-run',
                '--no-default-browser-check', '--disable-background-timer-throttling',
                '--disable-backgrounding-occluded-windows', '--disable-renderer-backgrounding',
                f'--window-size={VIEWPORT[0]},{VIEWPORT[1]}',
                f'--proxy-server={relay.url}', '--proxy-bypass-list=<-loopback>',
                '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                '--enforce-webrtc-ip-permission-check', '--disable-quic',
                '--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1']
        if self.headless or force_headless:
            args.append('--headless=new')
        try:
            self.proc = subprocess.Popen(args + ['about:blank'], preexec_fn=wire, pass_fds=(3, 4, to_browser_r, from_browser_w),
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                                         start_new_session=True)
        except Exception:
            self._relay.close()
            self._relay = None
            raise
        finally:
            for fd in (to_browser_r, from_browser_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
        try:
            self._start_reader()
            self.call('Browser.getVersion', timeout=20)
        except Exception:
            self.close()
            raise

    def start(self):
        with self._start_lock:
            self._start_locked()

    def _start_locked(self):
        if self.proc and self.proc.poll() is None:
            if self._pipe_error:
                raise CdpError(self._pipe_error)
            return
        if self.proc is not None:
            self.close()
        if sys.platform == 'win32':
            raise CdpError('Browser research uses --remote-debugging-pipe, which needs macOS/Linux; built-in web search still works')
        if not Path(self.executable).is_file():
            raise CdpError('Microsoft Edge or Chrome is not installed (or set PPTX_BROWSER_EXECUTABLE)')
        self._cleanup_stale_or_orphan_lock()
        try:
            self._launch(self.profile)
        except (CdpError, OSError):
            self.close()
            if (self.profile / 'SingletonLock').is_symlink():
                # Profile is genuinely held by another live browser (e.g., an active login window or second worker):
                # fall back to a clean ephemeral headless profile instead of blocking public research.
                self._ephemeral = tempfile.TemporaryDirectory(prefix='pptx-edge-ephemeral-')
                try:
                    self._launch(Path(self._ephemeral.name), force_headless=True)
                    return
                except (CdpError, OSError):
                    self.close()
                    raise CdpError('The dedicated Edge profile is open in another window and ephemeral fallback failed')
            raise

    def close(self):
        # Wake a startup handshake too, before waiting for its lifecycle lock.
        self._stop_pipe()
        with self._start_lock:
            if not self._stopped.is_set():
                self._stop_pipe()
            self._close_locked()

    def _stop_pipe(self):
        if self._write_lock.acquire(blocking=False):
            try:
                proc = self.proc
                if proc and proc.poll() is None and not self._stopped.is_set():
                    self._send_unlocked('Browser.close', timeout=0)
            except (OSError, CdpError):
                pass
            finally:
                self._write_lock.release()
        self._fail_pipe('DevTools pipe closed')

    def _close_locked(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(self.proc.pid, sig)
                    except (ProcessLookupError, PermissionError):
                        try:
                            self.proc.send_signal(sig)
                        except ProcessLookupError:
                            break
                    try:
                        self.proc.wait(timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        pass
        if self._reader is not None:
            self._reader.join(timeout=1)
            self._reader = None
        with self.lock:
            for worker in self._guard_workers.values():
                worker.shutdown(wait=False, cancel_futures=True)
            self._guard_workers.clear()
            self._fetch_guards.clear()
            self._main_frames.clear()
            self._blocked_documents.clear()
            self._allowed_targets.clear()
            self._deferred_targets.clear()
            self.pending_events.clear()
        with self._write_lock:
            for name in ('to_browser', 'from_browser'):
                fd = getattr(self, name)
                setattr(self, name, None)
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
        self.proc = None
        if self._relay is not None:
            self._relay.close()
            self._relay = None
        if self._ephemeral is not None:
            self._ephemeral.cleanup()
            self._ephemeral = None

    def _start_reader(self):
        with self.lock:
            if self._reader is not None:
                return
            if self._stopped.is_set():
                self._stopped = threading.Event()
                self._pipe_error = None
            try:
                if self.to_browser is not None:
                    os.set_blocking(self.to_browser, False)
            except OSError as error:
                self._fail_pipe(error)
                raise CdpError(self._pipe_error) from error
            self._reader = threading.Thread(target=self._read_loop, args=(self.from_browser, self._stopped),
                                            name='cdp-pipe-reader', daemon=True)
            self._reader.start()

    def _connection(self):
        with self.lock:
            # A caller can also supply pipe fds directly without launching Edge.
            if self._reader is None and self.from_browser is not None and not self._stopped.is_set():
                self._start_reader()
            return self._stopped

    def _fail_pipe(self, reason):
        with self.lock:
            if not self._pipe_error:
                self._pipe_error = str(reason) or 'DevTools pipe closed'
            self._stopped.set()
            for pending in self.pending_calls.values():
                pending['error'] = self._pipe_error
                pending['event'].set()
            self.pending_calls.clear()
            for condition, _ in self.pending_events.values():
                condition.notify_all()

    def _session_events(self, session):
        # Called with self.lock held. Each tab has its own backlog and wakeups.
        if session not in self.pending_events:
            self.pending_events[session] = threading.Condition(self.lock), deque(maxlen=200)
        return self.pending_events[session]

    def _forget_events(self, session):
        events = self.pending_events.pop(session, None)
        if events is not None:
            events[0].notify_all()

    def _read_loop(self, fd, stopped):
        buffer = b''
        try:
            while not stopped.is_set():
                ready, _, _ = select.select([fd], [], [], 0.1)
                if not ready:
                    continue
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    raise CdpError('Edge closed the DevTools pipe')
                *messages, buffer = (buffer + chunk).split(b'\0')
                for message in messages:
                    if stopped.is_set():
                        return
                    event = json.loads(message)
                    if 'id' in event:
                        with self.lock:
                            pending = self.pending_calls.pop(event['id'], None)
                            if pending is not None:
                                pending['reply'] = event
                                pending['event'].set()
                    elif 'method' in event and not self._handle_fetch_pause(event):
                        with self.lock:
                            if event['method'] == 'Target.detachedFromTarget':
                                self._forget_events(event['params']['sessionId'])
                            condition, queue = self._session_events(event.get('sessionId'))
                            queue.append(event)
                            condition.notify_all()
        except Exception as error:
            # An unexpected protocol/dispatch error must not strand pipe waiters either.
            self._fail_pipe(error)

    def _send_unlocked(self, method, params=None, *, session=None, pending=None, timeout=30):
        # All callers own _write_lock. Register before the first byte can reach Edge.
        self.next_id += 1
        ident = self.next_id
        message = {'id': ident, 'method': method, 'params': params or {}}
        if session:
            message['sessionId'] = session
        data = memoryview(json.dumps(message).encode() + b'\0')
        deadline = time.monotonic() + timeout
        with self.lock:
            if self._pipe_error or self.to_browser is None:
                raise CdpError(self._pipe_error or 'DevTools pipe is not open')
            if pending is not None:
                self.pending_calls[ident] = pending
        try:
            while data:
                if self._stopped.is_set():
                    raise CdpError(self._pipe_error)
                try:
                    written = os.write(self.to_browser, data)
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise CdpError('DevTools pipe write timed out')
                    select.select([], [self.to_browser], [], min(remaining, 0.1))
                    continue
                if not written:
                    raise CdpError('DevTools pipe write failed')
                data = data[written:]
        except (OSError, ValueError, CdpError) as error:
            # A partial frame cannot safely be followed by another command.
            self._fail_pipe(error)
            raise CdpError(self._pipe_error) from error
        return ident

    def _schedule_guard(self, session, action, *args):
        # Called under self.lock. DNS and pipe backpressure must not block the reader.
        # Preserve the ordering of Fetch decisions within a tab, including its first blocked document.
        if self._reader is None:
            return False
        if not self._stopped.is_set():
            if session not in self._guard_workers:
                self._guard_workers[session] = ThreadPoolExecutor(max_workers=1, thread_name_prefix='cdp-guard')
            self._guard_workers[session].submit(action, *args, self._stopped)
        return True

    def _dismiss_target(self, tid, stopped):
        with self._write_lock:
            if not stopped.is_set():
                self._send_unlocked('Target.closeTarget', {'targetId': tid})

    def _handle_fetch_pause(self, event):
        method = event.get('method')
        if method == 'Target.targetCreated':
            info = (event.get('params') or {}).get('targetInfo') or {}
            tid = info.get('targetId')
            with self.lock:
                if info.get('type') != 'page' or not tid or tid in self._allowed_targets:
                    return False
                if self._creating_targets and info.get('url') in (None, '', 'about:blank'):
                    self._deferred_targets.add(tid)
                    return True
                if self._schedule_guard(None, self._dismiss_target, tid):
                    return True
            self._dismiss_target(tid, self._stopped)
            return True
        if method != 'Fetch.requestPaused':
            return False
        session = event.get('sessionId')
        with self.lock:
            sites = self._fetch_guards.get(session)
            if sites is None:
                return False
            params = event.get('params') or {}
            if self._schedule_guard(session, self._answer_fetch, session, sites, params):
                return True
        self._answer_fetch(session, sites, params, self._stopped)
        return True

    def _answer_fetch(self, session, sites, params, stopped):
        req_id = params.get('requestId')
        if not req_id or stopped.is_set():
            return
        req_url = (params.get('request') or {}).get('url', '')
        rtype = params.get('resourceType', '')
        permitted = _request_permitted(req_url, rtype, sites)
        with self._write_lock:
            with self.lock:
                if stopped.is_set() or self._fetch_guards.get(session) is not sites:
                    return
                main_frame = self._main_frames.get(session)
                is_main = main_frame is None or params.get('frameId') in (None, main_frame)
                if not permitted and rtype == 'Document' and is_main:
                    reason = ('Page blocked by the public-host guard.' if isinstance(req_url, str) and allowed(req_url, sites)
                              else _PAGE_LEFT_AUTHORIZED_SITES)
                    self._blocked_documents.setdefault(session, reason)
            if permitted:
                self._send_unlocked('Fetch.continueRequest', {'requestId': req_id}, session=session)
            else:
                self._send_unlocked('Fetch.failRequest', {'requestId': req_id, 'errorReason': 'BlockedByClient'},
                                    session=session)

    def pump_events(self, session, duration):
        """The reader drains events throughout the settle interval."""
        if self._connection().wait(duration):
            raise CdpError(self._pipe_error or 'DevTools pipe closed')

    def call(self, method, params=None, *, session=None, timeout=30):
        pending = {'event': threading.Event(), 'reply': None, 'error': None}
        stopped = self._connection()
        ident = None
        try:
            with self._write_lock:
                if stopped.is_set():
                    raise CdpError(self._pipe_error or 'DevTools pipe closed')
                ident = self._send_unlocked(method, params, session=session, pending=pending, timeout=timeout)
            if not pending['event'].wait(timeout):
                raise CdpError('DevTools reply timed out')
            if pending['error']:
                raise CdpError(pending['error'])
            reply = pending['reply']
            if 'error' in reply:
                raise CdpError(f"{method}: {reply['error'].get('message')}")
            return reply.get('result', {})
        finally:
            with self.lock:
                self.pending_calls.pop(ident, None)

    def wait_event(self, method, session, timeout):
        deadline = time.monotonic() + timeout
        with self.lock:
            stopped = self._connection()
            events = self._session_events(session)
            condition, queue = events
            while True:
                if stopped.is_set():
                    raise CdpError(self._pipe_error or 'DevTools pipe closed')
                if self.pending_events.get(session) is not events:
                    return False
                for event in queue:
                    if event['method'] == method:
                        queue.remove(event)
                        return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                condition.wait(remaining)

    def _create_target(self):
        params = {'url': 'about:blank'}
        if not self.headless:
            # Opening another tab must not steal focus during a sibling's capture.
            params['background'] = True
        with self.lock:
            self._creating_targets += 1
        try:
            target = self.call('Target.createTarget', params)['targetId']
            with self.lock:
                self._allowed_targets.add(target)
                self._deferred_targets.discard(target)
            return target
        finally:
            with self.lock:
                self._creating_targets -= 1
                unknown = set()
                if not self._creating_targets:
                    unknown = self._deferred_targets - self._allowed_targets
                    self._deferred_targets.clear()
            for tid in unknown:
                with self._write_lock:
                    self._send_unlocked('Target.closeTarget', {'targetId': tid})

    def read(self, url, *, settle=1.0, max_settle=8.0, load_timeout=15, allowed_sites=None):
        """Open url in a fresh tab, return (page data, JPEG screenshot bytes), close the tab."""
        with _reading_tab(browser=self):
            return self._read_page(url, settle, max_settle, load_timeout, allowed_sites)

    def _read_page(self, url, settle, max_settle, load_timeout, allowed_sites):
        if allowed_sites is not None:
            from urllib.parse import urlunsplit
            from progress import public_url
            if not public_url(url) or not allowed(url, allowed_sites):
                raise CdpError('URL is outside authorized public sites')
            parsed_url = urlsplit(url)
            if parsed_url.fragment:
                url = urlunsplit((parsed_url.scheme, parsed_url.netloc, parsed_url.path, parsed_url.query, ''))
        self.start()
        target = self._create_target()
        session = None
        try:
            session = self.call('Target.attachToTarget', {'targetId': target, 'flatten': True})['sessionId']
            self.call('Page.enable', session=session)
            if allowed_sites is not None:
                frame_tree = self.call('Page.getFrameTree', session=session) or {}
                main_frame = ((frame_tree.get('frameTree') or {}).get('frame') or {}).get('id')
                with self.lock:
                    self._main_frames[session] = main_frame
                    self._fetch_guards[session] = list(allowed_sites)
                self.call('Target.setDiscoverTargets', {'discover': True})
                self.call('Page.addScriptToEvaluateOnNewDocument',
                          {'source': 'window.open = () => null;'}, session=session)
                self.call('Fetch.enable', {'patterns': [{'urlPattern': '*'}]}, session=session)
            self.call('Emulation.setDeviceMetricsOverride', {'width': VIEWPORT[0], 'height': VIEWPORT[1],
                      'deviceScaleFactor': 1, 'mobile': False}, session=session)
            navigation = self.call('Page.navigate', {'url': url}, session=session)
            if navigation.get('errorText'):
                with self.lock:
                    raise _PageLoadError(self._blocked_documents.get(session, _PAGE_FAILED_TO_LOAD))
            # Feeds keep loading forever; the document plus a short settle is enough to read results.
            self.wait_event('Page.domContentEventFired', session, load_timeout)
            # Result lists render after the document: scroll once to trigger lazy grids, then wait until stable.
            probe = ('(() => { if (!window.__rickScrolledOnce) { window.__rickScrolledOnce = 1; window.scrollBy(0, 900); } '
                     'return [document.body ? document.body.innerText.length : 0, '
                     '[...document.images].filter(i => i.complete && i.naturalWidth > 80).length]; })()')
            last, stable, deadline = None, 0, time.monotonic() + max_settle
            spa_grace = time.monotonic() + min(max_settle, 4.0)
            self.pump_events(session, settle)
            while time.monotonic() < deadline:
                now = (self.call('Runtime.evaluate', {'expression': probe, 'returnByValue': True},
                                 session=session).get('result') or {}).get('value')
                has_ready = bool(now and now[0] > 200 and (now[1] > 0 or time.monotonic() >= spa_grace))
                stable = stable + 1 if now == last and has_ready else 0
                if stable >= 2:
                    break
                last = now
                self.pump_events(session, 0.5)
            data = self.call('Runtime.evaluate', {'expression': READ_PAGE, 'returnByValue': True}, session=session)
            value = (data.get('result') or {}).get('value') or {}
            if _is_browser_error_page(value.get('url')):
                with self.lock:
                    raise _PageLoadError(self._blocked_documents.get(session, _PAGE_FAILED_TO_LOAD))
            with self._shot_lock if not self.headless else nullcontext():
                if not self.headless:
                    self.call('Page.bringToFront', session=session)
                shot = self.call('Page.captureScreenshot', {'format': 'jpeg', 'quality': 70}, session=session)
            return value, base64.b64decode(shot['data'])
        finally:
            try:
                self.call('Target.closeTarget', {'targetId': target}, timeout=5)
            except CdpError:
                pass
            finally:
                with self.lock:
                    self._allowed_targets.discard(target)
                    if session is not None:
                        self._fetch_guards.pop(session, None)
                        self._blocked_documents.pop(session, None)
                        self._main_frames.pop(session, None)
                        self._forget_events(session)
                        worker = self._guard_workers.pop(session, None)
                        if worker is not None:
                            worker.shutdown(wait=False, cancel_futures=True)


def allowed(url, sites):
    from browser_sources import DESIGN_SITES, SITE_HOSTS, source_url
    try:
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.username is not None or parsed.password is not None:
            return False
        host = parsed.hostname or ''
        for site in sites:
            if site in DESIGN_SITES:
                if source_url(url, site) is not None:
                    return True
            elif site in SITE_HOSTS:
                # Preserve the existing regional-host behavior on the original channels.
                domain = urlsplit(site).hostname.removeprefix('www.')
                if host in SITE_HOSTS[site] or host.endswith('.' + domain):
                    return True
        return False
    except ValueError:
        return False


def _is_browser_error_page(url):
    if not isinstance(url, str):
        return False
    url = url.lower()
    return url == 'about:blank' or url.startswith(('about:blank#', 'about:blank?', 'chrome-error://', 'edge://'))


_FAKE_IP_NETS = (
    ipaddress.ip_network('198.18.0.0/15'),  # RFC 2544 IPv4 benchmarking (VPN fake-IP)
    ipaddress.ip_network('2001:2::/48'),    # RFC 5180 IPv6 benchmarking (VPN dual-stack fake-IP)
)
_DNS_PUBLIC_CACHE = {}
_DNS_PUBLIC_CACHE_LOCK = threading.Lock()


def _unmapped_ip(address):
    ip = ipaddress.ip_address(address)
    return getattr(ip, 'ipv4_mapped', None) or ip


def _pick_preferred_ip(ips):
    """Prefer deterministic IPv4 when available, otherwise deterministic IPv6."""
    v4 = sorted(str(ip) for ip in ips if ip.version == 4)
    if v4:
        return v4[0]
    v6 = sorted(str(ip) for ip in ips if ip.version == 6)
    return v6[0] if v6 else None


def _resolve_public_ip(host, *, timeout=5.0):
    """Return one verified global IP string for host (verifying VPN fake-IP via public DNS), or None."""
    host = (host or '').strip().strip('[]').lower()
    domain = host.removesuffix('.')
    if not host or domain.endswith(('.localhost', '.local', '.internal')):
        return None
    try:
        literal = _unmapped_ip(host)
        return str(literal) if web_media.is_public_ip(literal) else None
    except ValueError:
        if '.' not in domain:
            return None
    try:
        proxy = web_media.local_proxy()
    except web_media.MediaError:
        return None

    key = (host, proxy)
    with _DNS_PUBLIC_CACHE_LOCK:
        cached = _DNS_PUBLIC_CACHE.get(key)
        if cached is not None and cached[1] > time.monotonic():
            return cached[0]

    pinned = None
    try:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            infos = ()
        ips = {_unmapped_ip(info[4][0].split('%')[0]) for info in infos}
        if ips and all(web_media.is_public_ip(ip) for ip in ips):
            pinned = _pick_preferred_ip(ips)
        # VPN fake-IP fallback requires an all-fake answer set (never bypasses real private/site-local IPs);
        # empty/failed local DNS may query DoH only when a proxy is configured, and every DoH IP is verified public.
        elif all(any(ip in net for net in _FAKE_IP_NETS) for ip in ips) if ips else proxy is not None:
            addresses = web_media.dns_addresses(host, proxy, timeout=timeout)
            parsed = {_unmapped_ip(address) for address in addresses}
            if parsed and all(web_media.is_public_ip(ip) for ip in parsed):
                pinned = _pick_preferred_ip(parsed)
    except (OSError, ValueError):  # MediaError is a ValueError.
        pinned = None

    with _DNS_PUBLIC_CACHE_LOCK:
        _DNS_PUBLIC_CACHE.pop(key, None)
        _DNS_PUBLIC_CACHE[key] = (pinned, time.monotonic() + (60.0 if pinned else 15.0))
        if len(_DNS_PUBLIC_CACHE) > 1024:
            _DNS_PUBLIC_CACHE.pop(next(iter(_DNS_PUBLIC_CACHE)))
    return pinned


def _host_resolves_public(host, *, timeout=5.0):
    """Require public addresses, verifying VPN fake-IP answers against public DNS."""
    return _resolve_public_ip(host, timeout=timeout) is not None


def _request_permitted(url, resource_type, sites):
    """Pre-request navigation/subresource boundary enforced via CDP Fetch.requestPaused."""
    if not isinstance(url, str) or not url:
        return False
    if url == 'about:blank':
        return True
    if resource_type != 'Document' and url.startswith(('data:', 'blob:')):
        return True
    from progress import public_url
    if not public_url(url):
        return False
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.port not in (None, 443):
        return False
    if resource_type == 'Document' and not allowed(url, sites):
        return False
    return _host_resolves_public(parsed.hostname, timeout=5.0 if resource_type == 'Document' else 3.5)


def _download_reference(url):
    """Pin each HTTPS hop and bound the transfer before decoding any image."""
    from web_media import local_proxy, proxy_args, resolve_url
    proxy = local_proxy()
    deadline = time.monotonic() + 15
    with tempfile.NamedTemporaryFile(prefix='pptx-design-image-') as payload:
        for _ in range(4):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Design image download timed out')
            url, pin = resolve_url(url, proxy, timeout=min(8, remaining))
            # Pin the CONNECT endpoint as well when using the trusted loopback proxy.
            pin_args = ['--connect-to', pin + ':443'] if proxy else ['--resolve', pin]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Design image download timed out')
            result = subprocess.run(['/usr/bin/curl', '-q', '--silent', '--globoff', *proxy_args(proxy), *pin_args,
                                     '--proto', '=https', '--max-time', str(remaining), '--user-agent', 'Mozilla/5.0',
                                     '--max-filesize', str(MAX_REFERENCE_BYTES), '--output', payload.name,
                                     '--write-out', '%{http_code}\n%{redirect_url}', '--url', url],
                                    capture_output=True, timeout=remaining + 1, env={'PATH':'/usr/bin:/bin'})
            if result.returncode:
                raise OSError('Design image download failed')
            status, _, redirect = result.stdout.decode().partition('\n')
            if status in ('301', '302', '303', '307', '308') and redirect:
                url = redirect
                continue
            if status != '200':
                raise ValueError('Design image is unavailable')
            payload.seek(0)
            data = payload.read(MAX_REFERENCE_BYTES + 1)
            if len(data) > MAX_REFERENCE_BYTES:
                raise ValueError('Design image exceeds size limit')
            return data
    raise ValueError('Too many design image redirects')


# Concurrent jobs run as threads of one worker and the dedicated profile admits one Edge.
# Each tool used to launch its own Edge, so a second job failed with "profile is open in
# another window" (2026-11-21: two parallel jobs lost all Pinterest research). Share one.
_SHARED = {}
_SHARED_REFS = {}
_SHARED_LOCK = threading.Condition()
_TAB_POOLS = WeakKeyDictionary()
_CURRENT_TAB = threading.local()
_IMAGE_SAVE_LOCK = threading.Lock()


class _TabPool:
    def __init__(self, limit):
        if type(limit) is not int:
            try:
                limit = int(limit) if isinstance(limit, str) else 4
            except ValueError:
                limit = 4
        self.slots = threading.BoundedSemaphore(max(1, min(8, limit)))
        self.readers = 0  # Includes queued readers so the last release drains them too.


@contextmanager
def _reading_tab(*, browser=None, tool=None):
    previous = getattr(_CURRENT_TAB, 'browser', None)
    if browser is not None and browser is previous:
        # BrowseTool already admitted this call to PipeBrowser.read.
        yield browser
        return
    with _SHARED_LOCK:
        if tool is not None:
            if tool.browser is None:
                tool.browser = shared_browser(tool.headless)
            browser = tool.browser
        pool = _TAB_POOLS.get(browser)
        if pool is None:
            # One capacity for this browser's lifetime, chosen by its first reader.
            limit = tool._research.get('max_concurrent_tabs', 4) if tool is not None else 4
            pool = _TAB_POOLS[browser] = _TabPool(limit)
        pool.readers += 1
    try:
        with pool.slots:
            _CURRENT_TAB.browser = browser
            try:
                yield browser
            finally:
                _CURRENT_TAB.browser = previous
    finally:
        with _SHARED_LOCK:
            pool.readers -= 1
            if not pool.readers:
                _SHARED_LOCK.notify_all()


def _close_all_shared():
    with _SHARED_LOCK:
        browsers = list(_SHARED.values())
        _SHARED.clear()
        _SHARED_REFS.clear()
        _SHARED_LOCK.notify_all()
    for browser in browsers:
        try:
            browser.close()
        except Exception:
            pass


atexit.register(_close_all_shared)


def shared_browser(headless):
    with _SHARED_LOCK:
        browser = _SHARED.get(headless)
        if browser is None:
            browser = _SHARED[headless] = PipeBrowser(headless=headless)
            _SHARED_REFS[headless] = 0
        _SHARED_REFS[headless] = _SHARED_REFS.get(headless, 0) + 1
        _SHARED_LOCK.notify_all()
        return browser


def release_shared_browser(headless, browser):
    with _SHARED_LOCK:
        if _SHARED.get(headless) is not browser:
            return
        _SHARED_REFS[headless] = max(0, _SHARED_REFS[headless] - 1)
        pool = _TAB_POOLS.get(browser)
        while _SHARED.get(headless) is browser and not _SHARED_REFS[headless]:
            if pool is None or not pool.readers:
                del _SHARED[headless], _SHARED_REFS[headless]
                try:
                    browser.close()
                finally:
                    _SHARED_LOCK.notify_all()
                return
            _SHARED_LOCK.wait()


class BrowseTool:
    """Host tool for the research/author agent: read one logged-in page quickly."""

    def __init__(self, cfg, job, *, trajectory=None):
        from browser_sources import configured_sites
        self.sites = configured_sites(cfg); self.job = Path(job)
        self._research = cfg.get('browser_research', {})
        self.headless = self._research.get('headless', True) is not False
        self.trajectory = trajectory; self.browser = None

    def specs(self):
        return [{'type': 'function', 'name': TOOL, 'description': (
            'Read a page in the operator\'s logged-in Edge (dedicated profile) for sites built-in search cannot reach: '
            + ', '.join(self.sites) + '. Pass a full https URL, e.g. a site search URL. Returns the visible text, up to '
            '40 links and a screenshot (also saved under references/browse/ so it can be registered as a reference), in a '
            'few seconds. Read only; screenshots are references, not assets.'),
            'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['url'], 'properties': {
                'url': {'type': 'string', 'description': 'Full https URL on an allowed site.'},
                'save_images': {'type': 'integer', 'minimum': 0, 'maximum': 8,
                                'description': 'Save up to this many reference images under references/pinterest/ for '
                                               'Pinterest or references/design-web/ for other authorized design sites.'}}}}]

    def handle(self, params):
        from progress import public_url
        from font_assets import publish
        url = (params.get('arguments') or {}).get('url')
        if not isinstance(url, str) or not public_url(url) or not allowed(url, self.sites):
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text':
                    'Use a full https URL on: ' + ', '.join(self.sites)}]}
        started = time.monotonic()
        try:
            with _reading_tab(tool=self) as browser:
                import inspect
                if 'allowed_sites' in inspect.signature(browser.read).parameters:
                    page, shot = browser.read(url, allowed_sites=self.sites)
                else:
                    page, shot = browser.read(url)
        except _PageLoadError as error:
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text': str(error)}]}
        except (CdpError, OSError) as error:
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text': f'Browser read failed: {error}'}]}
        final_url = page.get('url') or url
        if _is_browser_error_page(final_url):
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text': _PAGE_FAILED_TO_LOAD}]}
        if not public_url(final_url) or not allowed(final_url, self.sites):
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text': _PAGE_LEFT_AUTHORIZED_SITES}]}
        wanted = (params.get('arguments') or {}).get('save_images') or 0
        if wanted:
            from browser_sources import PINTEREST
            pinterest = allowed(final_url, [PINTEREST])
            page['saved_images'] = self._save_pins(page.pop('images', []), wanted, pinterest=pinterest)
        else:
            page['saved_images'] = []
        folder = Path('references') / 'browse'
        with _IMAGE_SAVE_LOCK:
            browse_dir = self.job / folder
            indexes = (int(p.stem) for p in browse_dir.glob('*.jpg') if p.stem.isdecimal()) if browse_dir.is_dir() else ()
            target = folder / f'{max(indexes, default=0) + 1}.jpg'
            publish(self.job, target.as_posix(), shot)
        page['screenshot_file'] = target.as_posix()
        from trajectory import record
        record(self.trajectory, 'emit', 'browse.read', {'url': url, 'seconds': round(time.monotonic() - started, 1),
                                                        'chars': len(page.get('text') or ''), 'file': page['screenshot_file']})
        return {'success': True, 'contentItems': [
            {'type': 'inputText', 'text': json.dumps(page, ensure_ascii=False)},
            {'type': 'inputImage', 'imageUrl': 'data:image/jpeg;base64,' + base64.b64encode(shot).decode()}]}

    def _save_pins(self, images, count, *, pinterest=None):
        """Save verified public images. The media transport pins DNS on every redirect."""
        import hashlib
        from PIL import Image
        from progress import public_url
        from font_assets import publish
        suffixes = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp'}
        saved = []
        seen_urls = set()
        seen_hashes = set()
        for item in images:
            if len(saved) >= min(count, 8):
                break
            src = item.get('src')
            if not public_url(src) or not src.startswith('https://') or src in seen_urls:
                continue
            seen_urls.add(src)
            pin_cdn = src.startswith('https://i.pinimg.com/')
            is_pin = pin_cdn if pinterest is None else pinterest
            if is_pin and not pin_cdn:
                continue
            original = re.sub(r'^https://i\.pinimg\.com/[^/]+/', 'https://i.pinimg.com/originals/', src) if is_pin else src
            for url in dict.fromkeys((original, src)):
                try:
                    data = _download_reference(url)
                    with Image.open(io.BytesIO(data)) as im:
                        fmt = im.format
                        suffix = suffixes.get(fmt)
                        w, h = im.size
                        min_max_edge = 420 if fmt == 'AVIF' else 500
                        if (not suffix and fmt != 'AVIF') or max(w, h) < min_max_edge or w > 8192 or h > 8192 or w * h > 33554432:
                            continue
                        im.verify()
                    with Image.open(io.BytesIO(data)) as im:
                        im.load()
                        if fmt == 'AVIF':
                            if 'A' in im.getbands() or 'transparency' in im.info:
                                rgba = im.convert('RGBA')
                                rgb = Image.alpha_composite(Image.new('RGBA', rgba.size, 'white'), rgba).convert('RGB')
                            else:
                                rgb = im.convert('RGB')
                            buf = io.BytesIO()
                            rgb.save(buf, 'JPEG', quality=88)
                            data, suffix = buf.getvalue(), '.jpg'
                    digest = hashlib.sha256(data).hexdigest()
                    if digest in seen_hashes:
                        break
                    seen_hashes.add(digest)
                    folder = Path('references') / ('pinterest' if is_pin else 'design-web')
                    with _IMAGE_SAVE_LOCK:
                        indexes = (int(p.stem) for p in (self.job / folder).glob('*') if p.stem.isdecimal())
                        target = folder / f'{max(indexes, default=0) + 1}{suffix}'
                        publish(self.job, target.as_posix(), data)
                    saved.append({'file': target.as_posix(), 'alt': item.get('alt', ''), 'source': url,
                                  'pin': item.get('pin')})
                    break
                except (OSError, ValueError, SyntaxError, subprocess.TimeoutExpired, Image.DecompressionBombError):
                    continue
        return saved

    def close(self):
        with _SHARED_LOCK:
            browser, self.browser = self.browser, None
        if browser is not None:
            release_shared_browser(self.headless, browser)


def login(sites):
    """Open the dedicated profile visibly so the operator can sign in once."""
    PROFILE.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([EDGE, f'--user-data-dir={PROFILE}', '--no-first-run', '--no-default-browser-check', *sites])


if __name__ == '__main__':
    import sys
    if sys.argv[1:2] == ['login']:
        login(['https://x.com', 'https://www.pinterest.com'])
        print('Sign in to the opened sites, then close that Edge window.')
    elif sys.argv[1:2] == ['read']:
        b = PipeBrowser()
        try:
            t = time.monotonic(); page, shot = b.read(sys.argv[2])
            print(round(time.monotonic() - t, 1), 's', page.get('title'), len(page.get('text') or ''), 'chars',
                  len(page.get('links') or []), 'links', len(shot), 'bytes jpeg')
            if len(sys.argv) > 3:
                Path(sys.argv[3]).write_bytes(shot)
        finally:
            b.close()
