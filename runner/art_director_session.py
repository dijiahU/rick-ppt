"""One task's serialized stream-json conversation with the configured agy art director."""
import atexit
import copy
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import weakref
import uuid

import claude_vision
import model_api
import model_slots
from trajectory import record
from trajectory_observations import ExternalTurn

_ACTIVE_SESSIONS = weakref.WeakSet()


class SessionCancelled(RuntimeError):
    """Raised when the host cancels an in-flight art-director turn (e.g. lease lost)."""


def _close_active_sessions():
    for session in list(_ACTIVE_SESSIONS):
        try:
            session.close()
        except Exception:
            pass


atexit.register(_close_active_sessions)


def _agy_slot(cfg, slot):
    try:
        if model_slots.slot_config(cfg, slot).get('adapter') == 'agy_cli':
            value = model_slots.resolve(cfg, slot)
            if os.access(value['executable'], os.X_OK):
                return value
    except (ValueError, OSError, model_slots.SlotUnavailable):
        pass
    return None


def enabled(cfg, payload=None):
    if (cfg.get('persistent_art_director', True) is False or cfg.get('_customer_funded')
            or cfg.get('claude_review', True) is False):
        return False
    if payload is not None:
        from workflow import fidelity_task
        if payload.get('mode', 'create') != 'create' or fidelity_task(payload):
            return False
    return any(_agy_slot(cfg, slot) for slot in ('director', 'advisor', 'critique'))


class ArtDirectorSession:
    def __init__(self, cfg, job, *, slot='director', trajectory=None):
        self.cfg = cfg
        self.config = None
        self.slot = slot
        for name in dict.fromkeys((slot, 'director', 'critique', 'advisor')):
            self.config = copy.deepcopy(_agy_slot(cfg, name))
            if self.config:
                self.slot = name
                break
        self.trajectory = trajectory
        self.lock = threading.RLock()
        self.closed = False
        self.process = None
        self.conversation_id = None
        self.session_id = uuid.uuid4().hex
        self.seq = 0
        self._director_turn_completed = False
        self._cancel = threading.Event()
        self._temp = tempfile.TemporaryDirectory(prefix='pptx-art-director-')
        self.staging_root = Path(self._temp.name).resolve()
        self._buffer = bytearray()
        _ACTIVE_SESSIONS.add(self)

    def can_serve(self, cfg, slot):
        if self.closed or slot not in ('director', 'advisor', 'critique') or not self.config or not enabled(cfg):
            return False
        value = _agy_slot(cfg, slot)
        matched = value is not None and all(self.config.get(key) == value.get(key)
                                            for key in ('executable', 'model', 'effort', 'settings_override'))
        if not matched and value is not None and slot not in getattr(self, '_warned_mismatch', set()):
            self._warned_mismatch = getattr(self, '_warned_mismatch', set()) | {slot}
            record(self.trajectory, 'emit', 'art_director.slot_mismatch', {
                'slot': slot, 'session_slot': self.slot,
                'session_model': self.config.get('model'), 'slot_model': value.get('model'),
                'note': 'Persistent session bypassed because slot model/effort differs from director slot.',
            })
        return matched

    @property
    def has_director_brief(self):
        return self._director_turn_completed and bool(self.process is not None or self.conversation_id)

    def clear_director_brief(self):
        with self.lock:
            self._director_turn_completed = False

    def _start(self, timeout):
        value = self.config
        command = [value['executable'], '--input-format', 'stream-json', '--output-format', 'stream-json',
                   '--model', value['model'], '--disable-slash-commands', '--sandbox',
                   '--settings', json.dumps(value['settings_override'], ensure_ascii=False),
                   '--print-timeout', '0s', '--add-dir', str(self.staging_root)]
        if value.get('effort'):
            command.extend(['--effort', value['effort']])
        if self.conversation_id:
            command.extend(['--conversation', self.conversation_id])
        env = {k: v for k, v in os.environ.items() if not k.startswith(('CODEX_', 'PPTX_')) and k != 'GEMINI_API_KEY'}
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0, cwd=self.staging_root, env=env,
                                        start_new_session=True)
        self._buffer.clear()
        os.set_blocking(self.process.stdin.fileno(), False)
        os.set_blocking(self.process.stdout.fileno(), False)

    def _stop(self, graceful=False):
        proc = self.process
        if proc is None:
            return
        try:
            proc.stdin.close()
            if graceful:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            # Signal the private group even if the CLI already exited with helpers alive.
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(proc.pid, sig)
                except ProcessLookupError:
                    break
                except PermissionError:
                    # Some sandboxes deny group signals after the group disappears.
                    # Popen polls before signalling and reaps an already-exited CLI.
                    proc.send_signal(sig)
                if sig == signal.SIGTERM:
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        pass
            proc.wait()
        finally:
            proc.stdout.close()
            self.process = None

    def cancel(self):
        self._cancel.set()

    def _exchange(self, prompt, deadline):
        proc = self.process
        data = memoryview((json.dumps({'event': 'user', 'message': {'content': prompt}},
                                      ensure_ascii=False) + '\n').encode())
        with selectors.DefaultSelector() as selector:
            def wait_io():
                while True:
                    if self._cancel.is_set():
                        raise SessionCancelled('agy turn cancelled')
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('agy turn timed out')
                    if selector.select(min(remaining, 0.25)):
                        return

            selector.register(proc.stdin, selectors.EVENT_WRITE)
            while data:
                wait_io()
                data = data[os.write(proc.stdin.fileno(), data[:8192]):]
            selector.unregister(proc.stdin)
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                newline = self._buffer.find(b'\n')
                if newline < 0:
                    wait_io()
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        raise EOFError('agy closed stdout')
                    self._buffer.extend(chunk)
                    continue
                line = self._buffer[:newline]
                del self._buffer[:newline + 1]
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                result = row.get('result')
                result = result if isinstance(result, dict) else {}
                cid = row.get('conversation_id') or result.get('conversation_id')
                if isinstance(cid, str) and cid:
                    self.conversation_id = cid
                if row.get('event') == 'result':
                    if result.get('status') != 'SUCCESS':
                        failure = claude_vision.ClaudeUnavailable('agy result: ' + str(result.get('status')))
                        failure.result = result
                        raise failure
                    return result

    def ask(self, prompt, images=(), *, schema=None, timeout=360, stage='turn'):
        with self.lock:
            if self._cancel.is_set():
                raise SessionCancelled('agy turn cancelled')
            if self.closed or not self.config:
                raise claude_vision.ClaudeUnavailable('Art director session unavailable')
            if self.seq and self.process is None and not self.conversation_id:
                self.session_id = uuid.uuid4().hex
                self._director_turn_completed = False
            started = time.monotonic()
            turn_deadline = started + timeout
            self.seq += 1
            folder = self.staging_root / f'turn-{self.seq:03d}'
            listed = []
            staged = []
            raw = identity = None
            outcome = 'failed'
            ledger_stage = stage or self.slot
            try:
                try:
                    folder.mkdir()
                    max_edge = claude_vision._vision_max_edge(self.cfg)
                    for i, image in enumerate(images):
                        source = Path(image)
                        target = claude_vision._stage_image_for_vision(source, folder, i, max_edge)
                        staged.append((source, target))
                        listed.append(f'{source.name} -> {target}')
                except OSError as error:
                    raise claude_vision.ClaudeUnavailable(f'Could not stage art director images: {error}') from error
                if listed:
                    cue = 'Call read_file on ALL listed image files in ONE parallel turn (do not read them one by one).\n' if len(listed) >= 2 else ''
                    prompt = ('First use read_file to inspect every image listed below. Only read these images. '
                              'Do not run terminal commands, write or modify files, or access anything else.\n'
                              + cue + '\n'.join(listed) + '\n\n' + prompt)
                if schema is not None:
                    prompt = claude_vision._schema_prompt(prompt, schema)
                corrected = False
                reconnects = 0
                usage = claude_vision._agy_usage(None)
                retry_of = None
                attempt_index = 0
                phase_id = uuid.uuid4().hex
                while True:
                    if self._cancel.is_set():
                        self._stop()
                        raise SessionCancelled('agy turn cancelled')
                    if time.monotonic() >= turn_deadline:
                        self.conversation_id = None
                        self._stop()
                        raise claude_vision.ClaudeUnavailable('agy turn timed out')
                    attempt_index += 1
                    observation = ExternalTurn(self.trajectory, session_id=self.session_id, retry_of=retry_of,
                                               stage=ledger_stage, attempt_index=attempt_index, phase_id=phase_id,
                                               slot={'curate': 'advisor', 'migrate': 'advisor', 'synthesize': 'advisor',
                                                     'realism': 'critique', 'image_qa': 'critique',
                                                     'critique': 'critique', 'director': 'director'}.get(stage, self.slot), persistent=True)
                    observation.prepare('agy_cli', self.config['model'], prompt, schema, staged, 'host_staged_for_read')
                    retry_of = identity = observation.identity['request_id']
                    try:
                        if self.process is None:
                            self._start(timeout)
                        result = self._exchange(prompt, turn_deadline)
                    except SessionCancelled:
                        observation.finish('failed')
                        self._stop()
                        raise
                    except TimeoutError as error:
                        observation.finish('failed')
                        self.conversation_id = None
                        self._stop()
                        raise claude_vision.ClaudeUnavailable(f'agy stream failed: {error}') from error
                    except (claude_vision.ClaudeUnavailable, EOFError, OSError) as error:
                        failed = getattr(error, 'result', {})
                        raw = failed.get('usage')
                        observation.finish('failed', {'text': failed.get('response'), 'usage': raw})
                        transient = (isinstance(error, (EOFError, BrokenPipeError, ConnectionResetError))
                                     or claude_vision._agy_is_disconnect(failed, str(error)))
                        self._stop()
                        delays = claude_vision._AGY_RETRY_DELAYS
                        if transient and reconnects < len(delays) and turn_deadline - time.monotonic() >= 20:
                            if self._cancel.wait(delays[reconnects]):
                                raise SessionCancelled('agy turn cancelled')
                            if time.monotonic() < turn_deadline:
                                reconnects += 1
                                record(self.trajectory, 'emit', 'art_director.reconnected',
                                       {'stage': ledger_stage, 'conversation_id': self.conversation_id})
                                claude_vision._record_agy(self.cfg, ledger_stage, self.config['model'], raw, 'failed', identity)
                                raw = identity = None
                                continue
                        self.conversation_id = None
                        if isinstance(error, claude_vision.ClaudeUnavailable):
                            raise
                        raise claude_vision.ClaudeUnavailable(f'agy stream failed: {error}') from error
                    raw = result.get('usage')
                    for field, value in claude_vision._agy_usage(raw).items():
                        usage[field] += value
                    text = result.get('response') or ''
                    structured = model_api._extract_json(text) if schema is not None else None
                    valid = schema is None or structured is not None
                    observation.finish('ok' if valid else 'format_error',
                                       {'text': text, 'structured': structured, 'usage': raw})
                    if valid:
                        break
                    if corrected or time.monotonic() >= turn_deadline:
                        self.conversation_id = None
                        self._stop()
                        raise claude_vision.ClaudeUnavailable('agy returned no JSON after one correction')
                    claude_vision._record_agy(self.cfg, ledger_stage, self.config['model'], raw, 'failed', identity)
                    raw = identity = None
                    prompt = claude_vision._schema_prompt('Correct your previous answer. Return only the requested JSON.', schema)
                    staged = []
                    corrected = True
                if stage == 'director':
                    self._director_turn_completed = True
                details = {'conversation_id': self.conversation_id, 'seconds': round(time.monotonic() - started, 2),
                           'model': self.config['model'], 'usage': usage}
                record(self.trajectory, 'emit', 'art_director.turn', {'stage': stage, 'turn': self.seq, **details})
                outcome = 'completed'
                return {'text': text, 'structured': structured, 'cost_usd': None, 'adapter': 'agy_cli',
                        'persistent': True, **details}
            finally:
                shutil.rmtree(folder, ignore_errors=True)
                claude_vision._record_agy(self.cfg, ledger_stage, self.config['model'], raw, outcome, identity)

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            try:
                self._stop(graceful=True)
            finally:
                self._temp.cleanup()
                record(self.trajectory, 'emit', 'art_director.closed', {'conversation_id': self.conversation_id})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
