"""A dedicated, logged-in Edge driven directly over the DevTools protocol (pipe mode).

No browser extension and no network port: the host launches Edge with
--remote-debugging-pipe and its own profile directory, so commands return in
milliseconds instead of waiting on the extension's tab attachment. The tool only
reads: open a URL, return visible text, links and one screenshot.
"""
import atexit
import base64
import io
import ipaddress
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import shutil
import sys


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
  const designspiration = ['designspiration.com', 'www.designspiration.com'].includes(location.hostname);
  const images = [...document.images].filter(i => {
    const src = i.currentSrc || i.src;
    if (pinterest) return i.naturalWidth >= 150 && src.startsWith('https://i.pinimg.com/');
    return src.startsWith('https://') && i.naturalWidth >= (designspiration ? 220 : 400)
      && i.naturalHeight >= (designspiration ? 160 : 250)
      && !/\\.svg(?:[?#]|$)/i.test(src) && !/favicon|logo|avatar|icon|gravatar|sprite|sponsor|partner/i.test(src + ' ' + i.alt);
  })
    .map(i => ({src: i.currentSrc || i.src, alt: (i.alt || '').slice(0, 160), pin: (i.closest('a') || {}).href || null})).slice(0, 24);
  return {title: document.title, url: location.href, text, links, images};
})()'''


class CdpError(RuntimeError):
    pass


class PipeBrowser:
    """Minimal CDP client over Edge's --remote-debugging-pipe (NUL-separated JSON)."""

    def __init__(self, profile=PROFILE, executable=EDGE, headless=True):
        self.profile = Path(profile); self.executable = executable; self.headless = headless
        self.proc = None; self.next_id = 0; self.lock = threading.Lock()
        self.buffer = b''; self.pending_events = []; self._ephemeral = None
        self.to_browser = None; self.from_browser = None
        self._fetch_guards = {}; self._allowed_targets = set()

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
                f'--window-size={VIEWPORT[0]},{VIEWPORT[1]}']
        if self.headless or force_headless:
            args.append('--headless=new')
        try:
            self.proc = subprocess.Popen(args + ['about:blank'], preexec_fn=wire, pass_fds=(3, 4, to_browser_r, from_browser_w),
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                                         start_new_session=True)
        finally:
            for fd in (to_browser_r, from_browser_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
        self.buffer = b''; self.pending_events = []
        self.call('Browser.getVersion', timeout=20)

    def start(self):
        if self.proc and self.proc.poll() is None:
            return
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
        if self.proc and self.proc.poll() is None:
            try:
                self.call('Browser.close', timeout=5)
            except Exception:
                pass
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
        for name in ('to_browser', 'from_browser'):
            fd = getattr(self, name, None)
            setattr(self, name, None)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self.proc = None
        if self._ephemeral is not None:
            self._ephemeral.cleanup()
            self._ephemeral = None

    def _read_message(self, deadline):
        import select
        while b'\0' not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CdpError('DevTools reply timed out')
            ready, _, _ = select.select([self.from_browser], [], [], remaining)
            if not ready:
                continue
            chunk = os.read(self.from_browser, 1 << 20)
            if not chunk:
                raise CdpError('Edge closed the DevTools pipe')
            self.buffer += chunk
        message, self.buffer = self.buffer.split(b'\0', 1)
        return json.loads(message)

    def _send_unlocked(self, method, params=None, *, session=None):
        self.next_id += 1; ident = self.next_id
        message = {'id': ident, 'method': method, 'params': params or {}}
        if session:
            message['sessionId'] = session
        os.write(self.to_browser, json.dumps(message).encode() + b'\0')
        return ident

    def _handle_fetch_pause(self, event):
        method = event.get('method')
        if method == 'Target.targetCreated' and self._fetch_guards:
            info = (event.get('params') or {}).get('targetInfo') or {}
            tid = info.get('targetId')
            if info.get('type') == 'page' and tid and tid not in self._allowed_targets:
                self._send_unlocked('Target.closeTarget', {'targetId': tid})
                return True
            return False
        if method != 'Fetch.requestPaused':
            return False
        session = event.get('sessionId')
        sites = self._fetch_guards.get(session)
        if sites is None:
            return False
        params = event.get('params') or {}
        req_id = params.get('requestId')
        req_url = (params.get('request') or {}).get('url', '')
        rtype = params.get('resourceType', '')
        if req_id:
            if _request_permitted(req_url, rtype, sites):
                self._send_unlocked('Fetch.continueRequest', {'requestId': req_id}, session=session)
            else:
                self._send_unlocked('Fetch.failRequest', {'requestId': req_id, 'errorReason': 'BlockedByClient'}, session=session)
        return True

    def pump_events(self, session, duration):
        """Drain incoming CDP events (including Fetch.requestPaused) while waiting."""
        deadline = time.monotonic() + duration
        with self.lock:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                try:
                    event = self._read_message(min(deadline, time.monotonic() + min(0.25, remaining)))
                except CdpError as error:
                    if 'timed out' in str(error):
                        continue
                    raise
                if self._handle_fetch_pause(event):
                    continue
                if 'method' in event:
                    self.pending_events.append(event)
                    del self.pending_events[:-200]

    def call(self, method, params=None, *, session=None, timeout=30):
        with self.lock:
            ident = self._send_unlocked(method, params, session=session)
            deadline = time.monotonic() + timeout
            while True:
                reply = self._read_message(deadline)
                if reply.get('id') == ident:
                    if 'error' in reply:
                        raise CdpError(f"{method}: {reply['error'].get('message')}")
                    return reply.get('result', {})
                if self._handle_fetch_pause(reply):
                    continue
                if 'method' in reply:
                    self.pending_events.append(reply)
                    del self.pending_events[:-200]

    def wait_event(self, method, session, timeout):
        deadline = time.monotonic() + timeout
        with self.lock:
            while time.monotonic() < deadline:
                for event in self.pending_events:
                    if event.get('method') == method and event.get('sessionId') == session:
                        self.pending_events.remove(event); return True
                try:
                    event = self._read_message(min(deadline, time.monotonic() + 0.5))
                except CdpError as error:
                    if 'timed out' in str(error):
                        continue
                    raise
                if self._handle_fetch_pause(event):
                    continue
                if event.get('method') == method and event.get('sessionId') == session:
                    return True
                if 'method' in event:
                    self.pending_events.append(event)
        return False

    def read(self, url, *, settle=1.0, max_settle=6.0, load_timeout=8, allowed_sites=None):
        """Open url in a fresh tab, return (page data, JPEG screenshot bytes), close the tab."""
        if allowed_sites is not None:
            from urllib.parse import urlunsplit
            from progress import public_url
            if not public_url(url) or not allowed(url, allowed_sites):
                raise CdpError('URL is outside authorized public sites')
            parsed_url = urlsplit(url)
            if parsed_url.fragment:
                url = urlunsplit((parsed_url.scheme, parsed_url.netloc, parsed_url.path, parsed_url.query, ''))
        self.start()
        target = self.call('Target.createTarget', {'url': 'about:blank'})['targetId']
        session = self.call('Target.attachToTarget', {'targetId': target, 'flatten': True})['sessionId']
        try:
            self._allowed_targets.add(target)
            self.call('Page.enable', session=session)
            if allowed_sites is not None:
                self._fetch_guards[session] = list(allowed_sites)
                self.call('Target.setDiscoverTargets', {'discover': True})
                self.call('Page.addScriptToEvaluateOnNewDocument',
                          {'source': 'window.open = () => null;'}, session=session)
                self.call('Fetch.enable', {'patterns': [{'urlPattern': '*'}]}, session=session)
            self.call('Emulation.setDeviceMetricsOverride', {'width': VIEWPORT[0], 'height': VIEWPORT[1],
                      'deviceScaleFactor': 1, 'mobile': False}, session=session)
            self.call('Page.navigate', {'url': url}, session=session)
            # Feeds keep loading forever; the document plus a short settle is enough to read results.
            self.wait_event('Page.domContentEventFired', session, load_timeout)
            # Result lists render after the document: wait until text and loaded images stop growing.
            probe = ('(() => [document.body ? document.body.innerText.length : 0, '
                     '[...document.images].filter(i => i.complete && i.naturalWidth > 80).length])()')
            last, stable, deadline = None, 0, time.monotonic() + max_settle
            if allowed_sites is not None:
                self.pump_events(session, settle)
            else:
                time.sleep(settle)
            while time.monotonic() < deadline:
                now = (self.call('Runtime.evaluate', {'expression': probe, 'returnByValue': True},
                                 session=session).get('result') or {}).get('value')
                stable = stable + 1 if now == last and now and now[0] > 200 else 0
                if stable >= 2:
                    break
                last = now
                if allowed_sites is not None:
                    self.pump_events(session, 0.5)
                else:
                    time.sleep(0.5)
            data = self.call('Runtime.evaluate', {'expression': READ_PAGE, 'returnByValue': True}, session=session)
            value = (data.get('result') or {}).get('value') or {}
            shot = self.call('Page.captureScreenshot', {'format': 'jpeg', 'quality': 70}, session=session)
            return value, base64.b64decode(shot['data'])
        finally:
            self._fetch_guards.pop(session, None)
            self._allowed_targets.discard(target)
            try:
                self.call('Target.closeTarget', {'targetId': target}, timeout=5)
            except CdpError:
                pass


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


_DNS_PUBLIC_CACHE = {}


def _host_resolves_public(host):
    """Reject hostnames resolving to loopback/private/link-local/reserved IPs."""
    if not host:
        return False
    now = time.monotonic()
    cached = _DNS_PUBLIC_CACHE.get(host)
    if cached is not None and cached[1] > now:
        return cached[0]
    try:
        ip = ipaddress.ip_address(host.strip('[]'))
        ok = ip.is_global
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            ips = [ipaddress.ip_address(info[4][0].split('%')[0]) for info in infos]
            ok = bool(ips) and all(ip.is_global for ip in ips)
        except OSError:
            ok = False
    _DNS_PUBLIC_CACHE[host] = (ok, now + 60.0)
    return ok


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
    if resource_type == 'Document':
        if not allowed(url, sites):
            return False
    elif parsed.scheme not in ('https', 'http'):
        return False
    return _host_resolves_public((parsed.hostname or '').lower())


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
_SHARED_LOCK = threading.Lock()
_READ_LOCK = threading.Lock()
_IMAGE_SAVE_LOCK = threading.Lock()


def _close_all_shared():
    with _SHARED_LOCK:
        browsers = list(_SHARED.values())
        _SHARED.clear()
        _SHARED_REFS.clear()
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
        return browser


def release_shared_browser(headless, browser):
    to_close = None
    with _SHARED_LOCK:
        if _SHARED.get(headless) is browser:
            remaining = max(0, _SHARED_REFS.get(headless, 1) - 1)
            if remaining == 0:
                _SHARED.pop(headless, None)
                _SHARED_REFS.pop(headless, None)
                to_close = browser
            else:
                _SHARED_REFS[headless] = remaining
    if to_close is not None:
        with _READ_LOCK:
            to_close.close()


class BrowseTool:
    """Host tool for the research/author agent: read one logged-in page quickly."""

    def __init__(self, cfg, job, *, trajectory=None):
        from browser_sources import configured_sites
        self.sites = configured_sites(cfg); self.job = Path(job)
        self.headless = cfg['browser_research'].get('headless', True) is not False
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
            if self.browser is None:
                # headless=false shows a normal Edge window, for sites that refuse headless browsers.
                self.browser = shared_browser(self.headless)
            with _READ_LOCK:  # one page at a time on the shared browser
                import inspect
                if 'allowed_sites' in inspect.signature(self.browser.read).parameters:
                    page, shot = self.browser.read(url, allowed_sites=self.sites)
                else:
                    page, shot = self.browser.read(url)
        except (CdpError, OSError) as error:
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text': f'Browser read failed: {error}'}]}
        final_url = page.get('url') or url
        if not public_url(final_url) or not allowed(final_url, self.sites):
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text': 'Page left the authorized sites.'}]}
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
        from PIL import Image
        from progress import public_url
        from font_assets import publish
        suffixes = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp'}
        saved = []
        for item in images:
            if len(saved) >= min(count, 8):
                break
            src = item.get('src')
            if not public_url(src) or not src.startswith('https://'):
                continue
            pin_cdn = src.startswith('https://i.pinimg.com/')
            is_pin = pin_cdn if pinterest is None else pinterest
            if is_pin and not pin_cdn:
                continue
            original = re.sub(r'^https://i\.pinimg\.com/[^/]+/', 'https://i.pinimg.com/originals/', src) if is_pin else src
            for url in dict.fromkeys((original, src)):
                try:
                    data = _download_reference(url)
                    with Image.open(io.BytesIO(data)) as im:
                        suffix = suffixes.get(im.format)
                        w, h = im.size
                        if not suffix or max(w, h) < 500 or w > 8192 or h > 8192 or w * h > 33554432:
                            continue
                        im.verify()
                    with Image.open(io.BytesIO(data)) as im:
                        im.load()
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
        if self.browser is not None:
            browser, self.browser = self.browser, None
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
