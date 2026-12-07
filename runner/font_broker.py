"""Task-scoped font download broker shared by API and local Codex authors."""
import fcntl
import hashlib
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from font_assets import (LINUX_SYSTEM_FONTS, MAX_TOTAL, SYSTEM_FONTS, catalog, check_download_family,
                         copy_fonts, inspect, install, install_host_family, manifest, publish, read,
                         scoped, user_install)
from progress import read_scoped
from web_media import download
from trajectory import record

_FETCH_LOCK = threading.RLock()


class FontBroker:
    def __init__(self, job, trajectory=None, *, sync_host=False, cache_dir=None):
        self.job=Path(job);self.trajectory=trajectory;self.pool=ThreadPoolExecutor(max_workers=1)
        self.pending={};self.processed=set()
        self.sync_host = sync_host
        self.cache_dir = Path(cache_dir) if cache_dir is not None else Path(__file__).parent / 'font-cache.local'
        self._verified_ofl_hashes = {}

    @contextmanager
    def _cache_lock(self):
        fd = os.open(self.cache_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    @staticmethod
    def _descriptor(data):
        keys = ('url', 'license_url', 'family')
        if not any(key in data for key in keys[:2]):
            return None
        if not all(isinstance(data.get(key), str) and data[key].strip() for key in keys):
            raise ValueError('Custom fonts need a direct font URL, real OFL license URL and family')
        links = [urlsplit(data[key]) for key in keys[:2]]
        if any(link.scheme != 'https' or not link.hostname or link.username is not None
               or link.password is not None or link.port not in (None, 443) for link in links):
            raise ValueError('Custom fonts require public HTTPS URLs')
        if Path(unquote(links[0].path)).suffix.lower() not in ('.ttf', '.otf'):
            raise ValueError('Use a direct HTTPS .ttf or .otf font URL')
        weight = data.get('weight', 400)
        if type(weight) is not int or not 100 <= weight <= 900:
            raise ValueError('Invalid font weight')
        return {**{key: data[key] for key in keys}, 'weight': weight}

    def _restore_cached(self, ident, descriptor, current):
        if any(item['id'] == ident for item in current) or len(current) >= 32:
            return
        try:
            with self._cache_lock():
                # Each downloaded face has its own verified manifest. The host's
                # legacy starter-font manifest keeps its task-sized limit.
                face_cache = scoped(self.cache_dir, 'ofl-' + ident)
                for source in (face_cache, self.cache_dir):
                    if not source.is_dir():
                        continue
                    found = next((item for item in manifest(source)['fonts'] if item['id'] == ident), None)
                    if not found or sum(item['size'] for item in current) + found['size'] > MAX_TOTAL:
                        continue
                    if found.get('license') == 'OFL-1.1':
                        spec = descriptor or next((item for item in catalog()['fonts'] if item['id'] == ident), None)
                        if not spec or (
                            found.get('requested_url', found.get('source_url')),
                            found.get('requested_license_url', found.get('license_url')),
                            found.get('requested_weight', found.get('weight')),
                        ) != (spec['url'], spec['license_url'], spec.get('weight', 400)):
                            continue
                        if descriptor:
                            check_download_family(inspect(read(source, found['file'])), descriptor['family'])
                    elif descriptor or ident not in SYSTEM_FONTS and ident not in LINUX_SYSTEM_FONTS:
                        continue
                    copy_fonts(source, self.job, [ident])
                    return found.get('sha256')
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def _cache_download(self, font):
        try:
            with self._cache_lock():
                ident = font['id']
                face_cache = scoped(self.cache_dir, 'ofl-' + ident)
                legacy = next((item for item in manifest(self.cache_dir)['fonts'] if item['id'] == ident), None)
                if legacy and legacy['sha256'] != font['sha256']:
                    return
                face_cache.mkdir(mode=0o700, exist_ok=True)
                if not manifest(face_cache)['fonts']:
                    copy_fonts(self.job, face_cache, [ident])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _sync_download(self, font):
        target = Path.home() / 'Library/Fonts' / ('rick-ppt-' + Path(font['file']).name)
        already_same = False
        try:
            if target.is_file() and not target.is_symlink() and font.get('sha256'):
                already_same = hashlib.sha256(target.read_bytes()).hexdigest() == font['sha256']
        except OSError:
            already_same = False
        try:
            installed = user_install(self.job, [font['id']])
        except (OSError, ValueError):
            return False
        try:
            import macos_powerpoint_render as _mpr
            _mpr.installed_font_families.cache_clear()
            if installed and not already_same:
                _mpr.mark_fonts_updated(clear_cache=False)
        except Exception:
            pass
        return bool(installed)

    def fetch(self, data):
        return self._fetch(data, sync_host=self.sync_host)

    def fetch_for_preview(self, data, *, sync_host):
        return self._fetch(data, sync_host=sync_host)

    def _fetch(self, data, *, sync_host):
        try:
            descriptor = self._descriptor(data)
            ident = data.get('font_id')
            with _FETCH_LOCK:
                if descriptor is None and (ident == 'host' or data.get('host') or data.get('family')):
                    font = install_host_family(self.job, data.get('family') or '', data.get('style'),
                                               text=data.get('text', ''))
                else:
                    if not isinstance(ident, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,79}', ident):
                        raise ValueError('Invalid font ID')
                    restored_sha = self._restore_cached(ident, descriptor, manifest(self.job)['fonts'])
                    font = install(self.job, ident, downloader=download, descriptor=descriptor, text=data.get('text', ''))
                    if font.get('license') == 'OFL-1.1' and font.get('source_kind') != 'host-installed-font':
                        if not font.get('cache_hit') or (restored_sha and restored_sha == font.get('sha256')):
                            self._verified_ofl_hashes[font['id']] = font['sha256']
                synced = False
                if (font.get('license') == 'OFL-1.1' and font.get('source_kind') != 'host-installed-font'
                        and self._verified_ofl_hashes.get(font['id']) == font.get('sha256')):
                    self._cache_download(font)
                    if sync_host and sys.platform == 'darwin':
                        synced = self._sync_download(font)
                return {'ok': True, 'font': font, 'path': str(self.job / font['file']), 'synced_to_host': synced}
        except Exception as error:
            return {'ok': False, 'error': str(error)[:300]}

    def poll(self):
        queue=self.job/'font-requests'
        if queue.is_symlink():raise ValueError('Font request queue symlink forbidden')
        if not queue.exists():return
        for ident,future in list(self.pending.items()):
            if not future.done():continue
            result=future.result();del self.pending[ident]
            publish(self.job,'font-requests/'+ident+'.reply.json',json.dumps(result,ensure_ascii=False).encode())
            record(self.trajectory,'emit','font.result',{'request_id':ident,**result})
        if self.pending:return
        for path in sorted(queue.iterdir())[:1000]:
            if not re.fullmatch('[0-9a-f]{32}\\.request\\.json',path.name):continue
            ident=path.name.split('.')[0]
            if ident in self.processed or path.with_name(ident+'.reply.json').exists():continue
            if len(self.processed)>=32:return
            self.processed.add(ident)
            try:
                data=json.loads(read_scoped(self.job,'font-requests/'+path.name,16000))
                if not isinstance(data,dict) or not isinstance(data.get('text',''),str):raise ValueError('Invalid font request')
            except (ValueError,OSError):
                publish(self.job,'font-requests/'+ident+'.reply.json',b'{"ok":false,"error":"Invalid font request"}');continue
            record(self.trajectory,'emit','font.request',{'request_id':ident,'font_id':data.get('font_id')})
            self.pending[ident]=self.pool.submit(self.fetch,data)
            return

    def close(self):
        self.pool.shutdown(wait=False,cancel_futures=True)
