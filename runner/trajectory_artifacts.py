"""Private, content-addressed original artifacts with human-readable aliases."""
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

TEXT_VIEW_LIMIT=64*1024*1024


_SYSTEM_SYMLINK_ANCESTORS = {'/', '/var', '/tmp', '/etc'}


def assert_safe_dir(path, label='archive directory'):
    """Reject '..', symlinked roots, and user-controlled symlink ancestors (allowing OS /var,/tmp,/etc)."""
    raw_path = Path(path)
    if '..' in raw_path.parts:
        raise ValueError(f'Unsafe {label} (parent traversal rejected): {path}')
    full = raw_path if raw_path.is_absolute() else Path.cwd() / raw_path
    cur = Path('/')
    for part in full.parts[1:]:
        if part == '.':
            continue
        cur = cur / part
        if str(cur) in _SYSTEM_SYMLINK_ANCESTORS:
            continue
        try:
            mode = cur.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise ValueError(f'Unsafe {label} (symlink or non-directory at {cur}): {path}')


@contextmanager
def directory_lock(directory, flags=fcntl.LOCK_EX):
    assert_safe_dir(directory, 'lock directory')
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, flags)
        yield
    finally:
        os.close(fd)


def cas_directory(root):
    assert_safe_dir(root, 'CAS archive root')
    parent = Path(root) / '_cas'
    path = parent / 'raw-blobs'
    for folder in (parent, path):
        assert_safe_dir(folder, 'CAS directory')
        folder.mkdir(mode=0o700, exist_ok=True)
        if not stat.S_ISDIR(folder.lstat().st_mode):
            raise ValueError(f'Invalid CAS directory: {folder}')
    return path


def file_hash(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def atomic_write(path, data, mode=0o600):
    fd, name = tempfile.mkstemp(dir=path.parent, suffix='.pending')
    pending = Path(name)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            os.fchmod(out.fileno(), mode)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def link_file(source, target, *, copy=False):
    """Publish complete immutable bytes atomically, including across mount points."""
    pending = target.with_name('.' + uuid.uuid4().hex + '.pending')
    try:
        if not copy:
            try:
                os.link(source, pending)
            except OSError as error:
                if error.errno != errno.EXDEV:
                    raise
                copy = True
        if copy:
            with source.open('rb') as inp, os.fdopen(os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out:
                shutil.copyfileobj(inp, out, 1024 * 1024)
                os.fchmod(out.fileno(), 0o400)
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)


def share_raw(cas, source, raw, digest):
    """Caller holds the CAS directory lock and has verified source's digest."""
    canonical = cas / digest
    if raw.parent.stat().st_dev != cas.stat().st_dev:
        if source != raw or stat.S_IMODE(raw.stat().st_mode) != 0o400:
            link_file(source, raw, copy=True)
        return
    if canonical.is_symlink():
        raise ValueError(f'Invalid CAS entry: {digest}')
    if canonical.exists():
        info = canonical.stat()
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o400
                or (not source.samefile(canonical) and file_hash(canonical) != digest)):
            raise ValueError(f'Invalid CAS entry: {digest}')
    else:
        link_file(source, canonical, copy=stat.S_IMODE(source.stat().st_mode) != 0o400)
    if not raw.exists() or not raw.samefile(canonical):
        link_file(canonical, raw)


class ArtifactArchive:
    def archive_init(self):
        for folder in ('raw-blobs','artifacts','final'):(self.root/folder).mkdir(mode=0o700)
        self.cas = cas_directory(self.root.parent.parent)
        self.catalog=os.fdopen(os.open(self.root/'artifacts.jsonl',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb')
        self.artifact_count=0;self.raw_bytes=0;self.catalog_seen=set();self.last_snapshots={};self.last_sample=0

    def store_stream(self,stream):
        pending=self.root/'raw-blobs'/('.'+uuid.uuid4().hex+'.pending')
        sha=hashlib.sha256();size=0;tail=b'';host_secret=False
        secrets=[v.encode() for v in (self.cfg.get('token'),self.task.get('lease'),(self.cfg.get('_model_profile') or {}).get('api_key')) if v]
        overlap=max(map(len,secrets),default=1)
        try:
            with os.fdopen(os.open(pending,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as target:
                while data:=stream.read(1024*1024):
                    combined=tail+data
                    host_secret|=any(secret in combined for secret in secrets)
                    tail=combined[-overlap:];sha.update(data);size+=len(data);target.write(data)
            source_hash=sha.hexdigest();raw=self.root/'raw-blobs'/source_hash
            # Host credentials are not part of the task dataset. Other original
            # task bytes stay private and exact; training views remain scrubbed.
            if host_secret:
                self.gap('host_credential_in_artifact','Original bytes withheld; only a scrubbed view can be retained.')
            elif not raw.exists():
                os.chmod(pending, 0o400)
                with directory_lock(self.cas):
                    share_raw(self.cas, pending, raw, source_hash)
                self.raw_bytes += size
            original=pending if host_secret else raw
            safe_hash=None;safe_size=None;transformed=None
            if size<=TEXT_VIEW_LIMIT:
                data=original.read_bytes()
                try:cleaned=self.clean_text(data.decode('utf-8')).encode()
                except UnicodeDecodeError:
                    cleaned=data
                    if host_secret:
                        for secret in secrets:cleaned=cleaned.replace(secret,b'[host credential redacted]')
                transformed=cleaned!=data;safe_hash=hashlib.sha256(cleaned).hexdigest();safe_size=len(cleaned)
                safe=self.root/'blobs'/safe_hash
                exists = safe.exists()
                if not transformed and not host_secret:
                    if not exists or not raw.samefile(safe):
                        link_file(raw, safe)
                elif not exists:
                    atomic_write(safe, cleaned, mode=0o400)
                if not exists:
                    self.blob_bytes += safe_size
            if host_secret:pending.unlink()
            return {'raw_sha256':None if host_secret else source_hash,'raw_bytes':size,
                    'sha256':safe_hash,'bytes':safe_size,'source_sha256':source_hash,
                    'sanitized':transformed,'view_available':safe_hash is not None}
        finally:
            if pending.exists():pending.unlink()

    def blob(self,data,*,sanitize=True):
        # Original and training-view references are separate; never substitute a
        # redacted/normalized text file for an exact restoration.
        return self.store_stream(io.BytesIO(data))

    def catalog_ref(self,ref,name,role,source=None,*,cause=None,final=False):
        if not ref:return None
        source=self.clean(source or {})
        key=(role,name,ref.get('raw_sha256'),json.dumps(source,sort_keys=True))
        if key in self.catalog_seen:return None
        self.catalog_seen.add(key);self.artifact_count+=1
        ident=f'a{self.artifact_count:07d}'
        filename=re.sub(r'[\x00-\x1f/\\:]','_',Path(name).name)[:180] or 'artifact.bin'
        group=role if re.fullmatch(r'[a-z][a-z0-9_-]{0,40}',role) else 'files'
        relative=Path('artifacts')/group/(ident+'-'+filename);target=self.root/relative
        target.parent.mkdir(mode=0o700,exist_ok=True)
        if ref.get('raw_sha256'):link_file(self.root/'raw-blobs'/ref['raw_sha256'],target)
        entry={'id':ident,'phase_id':self.phase_id,'thread_id':self.thread,'stage':self.stage,
               'cause_event_seq':self.seq if cause is None else cause,'role':role,'name':name,'source':source,
               'original':ref,'path':relative.as_posix() if ref.get('raw_sha256') else None,
               'content_type':mimetypes.guess_type(filename)[0] or 'application/octet-stream',
               'historical':self.historical}
        if final and ref.get('raw_sha256'):
            finalpath=self.root/'final'/(ident+'-'+filename);link_file(target,finalpath)
            entry['final_path']=finalpath.relative_to(self.root).as_posix()
        self.catalog.write((json.dumps(entry,ensure_ascii=False)+'\n').encode());self.catalog.flush()
        self.emit('artifact.created',{'artifact_id':ident,'role':role,'original':ref,'path':entry['path'],'source':source})
        return entry

    def artifact(self,data,name,role,source=None,*,final=False):
        return self.catalog_ref(self.blob(data),name,role,source,final=final)

    def artifact_stream(self,stream,name,role,source=None):
        return self.catalog_ref(self.store_stream(stream),name,role,source)

    def artifact_path(self,root,path,role,source=None):
        root=Path(root).resolve();path=Path(path)
        relative=path.relative_to(root) if path.is_absolute() else path
        if not relative.parts or any(p in ('.','..') for p in relative.parts):raise ValueError('Invalid artifact path')
        fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for component in relative.parts[:-1]:
                child=os.open(component,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=child
            child=os.open(relative.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
            with os.fdopen(child,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):raise ValueError('Not a regular artifact')
                ref=self.store_stream(stream);after=os.fstat(stream.fileno())
            if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                self.gap('artifact_changed_during_capture',str(relative));return None
            return self.catalog_ref(ref,relative.name,role,{'scope':self.register(root),'path':relative.as_posix(),**(source or {})})
        finally:os.close(fd)

    @staticmethod
    def artifact_role(path):
        suffix=Path(path).suffix.lower()
        if suffix=='.pptx':return 'pptx-versions'
        if suffix in ('.png','.jpg','.jpeg','.webp','.gif','.svg'):return 'images'
        if suffix=='.pdf':return 'rendered-pdf'
        if suffix in ('.mp3','.mp4','.mov','.wav','.webm'):return 'media'
        if suffix in ('.md','.txt','.json','.csv','.xlsx','.docx'):return 'documents'
        return 'files'
