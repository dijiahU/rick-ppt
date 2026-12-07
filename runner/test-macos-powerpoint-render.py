"""Exercise the macOS broker with isolated Office, AppleScript and Docker fixtures."""
import io
import json
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import tempfile
import threading
import unittest
import uuid
import zipfile
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

import macos_powerpoint_render as native
import runner
from review_sessions import environment_receipt
from workflow import Execution


def presentation(font='Arial'):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as package:
        package.writestr('[Content_Types].xml', '<Types/>')
        package.writestr('ppt/presentation.xml',
                         '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                         '<p:sldIdLst><p:sldId id="256"/><p:sldId id="257"/></p:sldIdLst></p:presentation>')
        package.writestr('ppt/slides/slide1.xml', f'<slide><font typeface="{font}"/></slide>')
    return stream.getvalue()


class PowerPointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.office = self.root / 'Office Group'
        self.office.mkdir()
        self.app = self.root / 'PowerPoint.app'
        contents = self.app / 'Contents'
        contents.mkdir(parents=True)
        (contents / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleShortVersionString': '16.125'}))
        self.job = self.root / 'job'
        self.queue = self.job / 'render-requests'
        self.queue.mkdir(parents=True)
        self.dest = self.job / 'output'
        self.dest.mkdir()
        self.source = self.job / 'Rick " $(example) 演示.pptx'
        self.frozen = presentation()
        self.source.write_bytes(self.frozen)
        stream = io.BytesIO()
        with Image.new('RGB', (8, 8)) as first, Image.new('RGB', (8, 8)) as second:
            first.save(stream, 'PDF', save_all=True, append_images=[second])
        self.pdf = stream.getvalue()
        self.mode = 'success'
        self.tick = Mock()
        self.stages = []
        self.docker_calls = 0
        self.records = []
        self.clock = 1.0
        self.elapsed = .125
        native._UNAVAILABLE_UNTIL = 0.0
        self.addCleanup(setattr, native, '_UNAVAILABLE_UNTIL', 0.0)
        self.patch(runner.sys, 'platform', 'darwin')
        self.patch(native, 'time', SimpleNamespace(monotonic=lambda: self.clock))
        self.patch(native, 'OFFICE_GROUP_CONTAINER', self.office)
        self.patch(native, 'POWERPOINT_APP', self.app)
        self.which = self.patch(native.shutil, 'which', side_effect=lambda name: '/fixture/' + name)
        self.patch(native, 'installed_font_families', return_value={'arial', 'custom installed'})
        self.pop = self.patch(subprocess, 'Popen', side_effect=self.start_process)
        self.info = self.patch(subprocess, 'run', side_effect=self.pdfinfo)
        self.capture = self.enterContext(patch('trajectory.record'))
        self.patch(runner, '_stage_render_fonts', side_effect=lambda *_: self.records)
        self.enterContext(patch.dict(os.environ, {'PPTX_MACOS_POWERPOINT_RENDER': '1'}))

    def patch(self, obj, attr, *args, **kwargs):
        return self.enterContext(patch.object(obj, attr, *args, **kwargs))

    def pdfinfo(self, command, **kwargs):
        if command[0] == 'osascript':
            self.assertEqual(command[:2], ['osascript', '-e'])
            self.assertEqual(Path(command[3]).parent, self.stages[-1])
            self.assertIn('whose full name is inPath', command[2])
            self.assertIn('is running', command[2])
            self.assertNotIn('active presentation', command[2])
            self.assertLess(kwargs['timeout'], 1)
            return subprocess.CompletedProcess(command, 0)
        self.assertEqual(command, ['/fixture/pdfinfo', '-'])
        self.assertEqual(kwargs['input'], self.pdf)
        self.assertTrue(0 < kwargs['timeout'] <= 20)
        pages = 1 if self.mode == 'mismatch' else 2
        return subprocess.CompletedProcess(command, 0, f'Pages:          {pages}\n'.encode(), b'')

    def start_process(self, command, **kwargs):
        if command[0] == '/usr/local/bin/docker':
            self.docker_calls += 1
            mount = next(arg for arg in command if arg.endswith(',target=/output'))
            folder = Path(mount.split('source=', 1)[1].split(',target=', 1)[0])
            (folder / (self.source.stem + '.pdf')).write_bytes(b'%PDF-Docker fixture')
            return SimpleNamespace(returncode=0, poll=lambda: 0, communicate=lambda **_: (
                'PPTX_RENDER_VERSION\nLibreOffice fixture\nPPTX_FONT_MATCHES\nArial\nPPTX_RENDER_START\n', ''))
        self.assertEqual(command[:2], ['osascript', '-e'])
        script, in_path, out_path = command[2:]
        self.assertNotIn(str(self.root), script)
        self.assertNotIn(self.source.stem, script)
        for statement in ('on run argv', 'item 1 of argv', 'item 2 of argv', 'open POSIX file inPath',
                          'set p to active presentation', 'save p in POSIX file outPath as save as PDF',
                          'close p saving no', 'full name of p'):
            self.assertIn(statement, script)
        self.assertNotIn('activate', script.lower())
        self.assertNotIn('quit', script.lower())
        source, output = Path(in_path), Path(out_path)
        stage = source.parent
        self.assertEqual(stage.parent, self.office / '.rick-ppt-render')
        self.assertEqual(uuid.UUID(hex=stage.name).hex, stage.name)
        self.assertEqual(stat.S_IMODE(stage.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(stage.parent.stat().st_mode), 0o700)
        self.assertEqual(source.read_bytes(), self.frozen)
        self.assertEqual(output.parent, stage)
        self.assertTrue(native._LOCK.locked())
        self.stages.append(stage)
        self.process = MagicMock()
        self.process.__enter__.return_value = self.process
        if self.mode == 'timeout':
            def timeout_wait(timeout):
                self.clock += timeout
                raise subprocess.TimeoutExpired(command, timeout)
            self.process.wait.side_effect = timeout_wait
            self.process.poll.return_value = None
        else:
            self.clock += self.elapsed
            code = 1 if self.mode == 'error' else 0
            self.process.wait.return_value = self.process.poll.return_value = code
            if self.mode == 'symlink':
                output.symlink_to(self.source)
            elif self.mode == 'oversized':
                with output.open('wb') as stream:
                    stream.truncate(60 * 1024 * 1024 + 1)
            elif self.mode != 'missing_pdf':
                output.write_bytes({'corrupt': b'x' * 100, 'short': b'%PDF-'}.get(self.mode, self.pdf))
        return self.process

    def submit(self, **options):
        identifier = uuid.uuid4().hex
        args = ['--convert-to', 'pdf', '--outdir', str(self.dest), str(self.source)]
        (self.queue / (identifier + '.request.json')).write_text(json.dumps({'args': args}))
        runner.render_requests(self.job, trajectory=Mock(), tick=self.tick, **options)
        reply = json.loads((self.queue / (identifier + '.reply.json')).read_text())
        self.assertEqual(reply['returncode'], 0, reply)
        self.assertEqual(reply['stderr'], '')
        self.assertTrue(all(not stage.exists() for stage in self.stages))
        self.assertFalse(native._LOCK.locked())
        return identifier, reply

    def events(self):
        return [(call.args[2], call.args[3]) for call in self.capture.call_args_list if call.args[1] == 'emit']

    def assert_fallback(self, reason):
        calls = self.docker_calls
        identifier, reply = self.submit(prefer_powerpoint=True)
        self.assertEqual(self.docker_calls, calls + 1)
        self.assertEqual(reply['environment']['renderer_image'], 'pptx-lab-renderer:1')
        self.assertEqual((self.dest / (self.source.stem + '.pdf')).read_bytes(), b'%PDF-Docker fixture')
        self.assertIn(('render.powerpoint_fallback', {'request_id': identifier, 'reason': reason}), self.events())

    def test_native_publication_trajectory_and_repeatable_review_identity(self):
        _, first = self.submit(prefer_powerpoint=True)
        self.elapsed = .75
        _, second = self.submit(prefer_powerpoint=True)
        self.assertEqual(self.docker_calls, 0)
        self.assertEqual(self.info.call_count, 2)
        self.assertEqual(len(set(self.stages)), 2)
        self.assertTrue(self.tick.called)
        self.assertEqual((self.dest / (self.source.stem + '.pdf')).read_bytes(), self.pdf)
        self.assertEqual(first['environment']['renderer_image'], 'macos-microsoft-powerpoint')
        self.assertEqual(first['environment']['renderer_version'], '16.125')
        self.assertNotIn('powerpoint_pdf_seconds', first['environment'])
        self.assertEqual(first['timings'], {'powerpoint_pdf_seconds': .125})
        self.assertEqual(second['timings'], {'powerpoint_pdf_seconds': .75})
        self.assertEqual(environment_receipt(json.dumps(first['environment'])),
                         environment_receipt(json.dumps(second['environment'])))
        events = self.events()
        self.assertEqual([name for name, _ in events[:5]],
                         ['render.input', 'render.result', 'render.environment', 'render.output', 'render.timing'])
        self.assertEqual(events[4][1]['powerpoint_pdf_seconds'], .125)
        artifacts = {call.args[4]: call.args[2] for call in self.capture.call_args_list if call.args[1] == 'artifact'}
        self.assertEqual(artifacts, {'render-input': self.frozen, 'render-output': self.pdf})

    def test_powerpoint_unavailable(self):
        self.patch(native, 'POWERPOINT_APP', self.root / 'Absent.app')
        self.assert_fallback('powerpoint_unavailable')
        self.assertFalse(self.stages)

    def test_osascript_unavailable(self):
        self.which.side_effect = lambda name: None if name == 'osascript' else '/fixture/' + name
        self.assert_fallback('powerpoint_unavailable')

    def test_missing_office_container(self):
        self.patch(native, 'OFFICE_GROUP_CONTAINER', self.root / 'missing')
        self.assert_fallback('powerpoint_unavailable')

    def test_symlinked_staging_root(self):
        (self.office / '.rick-ppt-render').symlink_to(self.dest, target_is_directory=True)
        self.assert_fallback('powerpoint_unavailable')
        self.assertFalse(self.stages)

    def test_osascript_exit_failure(self):
        self.mode = 'error'
        self.assert_fallback('osascript_failed')

    def simulate_export_errors(self, outcomes, count=b'0\n', quit_result=b'idle\n'):
        """Real capture pipe, private staging and file locks, simulated Apple events."""
        counts, quits = [], []
        outputs = iter(outcomes)

        def check_locks():
            self.assertTrue(native._LOCK.locked())
            with (self.office / '.rick-ppt-render/.export.lock').open('rb') as other:
                with self.assertRaises(BlockingIOError):
                    native.fcntl.flock(other, native.fcntl.LOCK_EX | native.fcntl.LOCK_NB)

        def start(command, **kwargs):
            if command[0] != 'osascript':
                return self.start_process(command, **kwargs)
            check_locks()
            code = next(outputs)
            self.assertFalse(Path(command[4]).exists())
            self.mode = 'success' if code is None else 'error'
            proc = self.start_process(command, **kwargs)
            if code is not None:
                # The error code is beyond byte 4096. Only its safe numeric value may escape.
                os.write(kwargs['stderr'], b'private-document-detail ' + b'x'*4500 + code)
            return proc

        def run(command, **kwargs):
            if command[:2] == ['osascript', '-e']:
                check_locks()
                if command[2] == native._COUNT_SCRIPT:
                    self.assertIn('count of presentations', command[2])
                    self.assertLessEqual(kwargs['timeout'], 3)
                    counts.append(self.clock)
                    if isinstance(count, Exception):
                        raise count
                    return subprocess.CompletedProcess(command, 0, count)
                if command[2] == native._QUIT_IDLE_SCRIPT:
                    self.assertLessEqual(kwargs['timeout'], 5)
                    self.assertLess(command[2].index('count of presentations'), command[2].index('quit'))
                    quits.append(self.clock)
                    return subprocess.CompletedProcess(command, 0, quit_result)
            return self.pdfinfo(command, **kwargs)

        self.pop.side_effect = start
        self.info.side_effect = run
        return counts, quits

    def test_idle_recovery_retries_once_and_observes_shared_300_second_throttle(self):
        err = b' (-9074)\n'
        counts, quits = self.simulate_export_errors([err, None, err, err, None])
        self.submit(prefer_powerpoint=True)
        self.assertEqual((len(self.stages), len(counts), len(quits), self.docker_calls), (2,1,1,0))
        self.clock = counts[0] + 300 - self.elapsed
        self.assert_fallback('osascript_failed:-9074')
        self.assertEqual((len(self.stages), len(counts), len(quits)), (3,1,1))
        self.clock += native._COOLDOWN_SECONDS + 1
        self.submit(prefer_powerpoint=True)
        self.assertEqual((len(self.stages), len(counts), len(quits), self.docker_calls), (5,2,2,1))

    def test_open_presentations_forbid_quit_and_retry(self):
        counts, quits = self.simulate_export_errors([b' (-9074)'], count=b'2\n')
        self.assert_fallback('osascript_failed:-9074')
        self.assertEqual((len(counts), quits, len(self.stages)), (1,[],1))
        self.process.kill.assert_not_called()
        self.assertNotIn('private-document-detail', str(self.events()))
        self.assert_fallback('powerpoint_cooldown')
        self.assertEqual(len(self.stages), 1)

    def test_unknown_count_never_quits(self):
        for count in (b'00', b'0 presentations', b'', subprocess.TimeoutExpired('mock',3)):
            with self.subTest(count=count):
                self.clock += 301
                counts, quits = self.simulate_export_errors([b' (-9074)'], count=count)
                self.assert_fallback('osascript_failed:-9074')
                self.assertEqual((len(counts), quits), (1,[]))

    def test_recovery_stops_after_one_failed_retry(self):
        counts, quits = self.simulate_export_errors([b' (-9074)', b' (-9074)'])
        self.assert_fallback('osascript_failed:-9074')
        self.assertEqual((len(counts),len(quits),len(self.stages)),(1,1,2))

    def test_other_numeric_errors_preserve_generic_reason(self):
        counts, quits = self.simulate_export_errors([b' (-1708)'])
        self.assert_fallback('osascript_failed')
        self.assertEqual((counts,quits,len(self.stages)),([],[],1))
        self.assertNotIn('private-document-detail', str(self.events()))

    def test_osascript_timeout_kills_child_and_releases_lock(self):
        self.mode = 'timeout'
        self.assert_fallback('powerpoint_timeout')
        self.process.kill.assert_called_once()
        self.process.__exit__.assert_called_once()
        self.info.assert_called_once()
        self.assertGreater(self.tick.call_count, 1)
        self.assertEqual(self.clock, 21)

    def test_invalid_pdf(self):
        for mode in ('missing_pdf', 'short', 'corrupt', 'oversized', 'symlink'):
            with self.subTest(mode=mode):
                self.mode = mode
                self.assert_fallback('invalid_pdf')
        self.info.assert_not_called()

    def test_page_count_mismatch(self):
        self.mode = 'mismatch'
        self.assert_fallback('page_count_mismatch')
        self.info.assert_called_once()

    def test_pdfinfo_missing_falls_back(self):
        self.which.side_effect = lambda name: None if name == 'pdfinfo' else '/fixture/' + name
        self.assert_fallback('pdfinfo_unavailable')
        self.assertFalse(self.stages)
        self.info.assert_not_called()

    def test_unsafe_presentations_route_to_docker_without_staging(self):
        # 1. Linked external image must never reach network-capable host PowerPoint.
        external_img = io.BytesIO()
        with zipfile.ZipFile(external_img, 'w') as z:
            z.writestr('[Content_Types].xml', '<Types/>')
            z.writestr('ppt/presentation.xml',
                       '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                       '<p:sldIdLst><p:sldId id="256"/></p:sldIdLst></p:presentation>')
            z.writestr('ppt/slides/slide1.xml', '<slide><font typeface="Arial"/></slide>')
            z.writestr('ppt/slides/_rels/slide1.xml.rels',
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
                       'Target="https://attacker.invalid/pixel.png" TargetMode="External"/></Relationships>')
        self.source.write_bytes(external_img.getvalue())
        self.assert_fallback('unsafe_for_host_powerpoint')
        self.assertFalse(self.stages)

        # 2. Arbitrary non-hyperlink external relationship (e.g. externalLink/attachedTemplate) is also blocked.
        external_tpl = io.BytesIO()
        with zipfile.ZipFile(external_tpl, 'w') as z:
            z.writestr('[Content_Types].xml', '<Types/>')
            z.writestr('ppt/presentation.xml',
                       '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                       '<p:sldIdLst><p:sldId id="256"/></p:sldIdLst></p:presentation>')
            z.writestr('ppt/slides/slide1.xml', '<slide><font typeface="Arial"/></slide>')
            z.writestr('ppt/_rels/presentation.xml.rels',
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLink" '
                       'Target="https://attacker.invalid/data.xlsx" TargetMode="External"/></Relationships>')
        self.source.write_bytes(external_tpl.getvalue())
        self.assert_fallback('unsafe_for_host_powerpoint')
        self.assertFalse(self.stages)

        # 3. Normal HTTPS hyperlink remains allowed on host PowerPoint, and no cooldown was triggered.
        safe_link = io.BytesIO()
        with zipfile.ZipFile(safe_link, 'w') as z:
            z.writestr('[Content_Types].xml', '<Types/>')
            z.writestr('ppt/presentation.xml',
                       '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                       '<p:sldIdLst><p:sldId id="256"/><p:sldId id="257"/></p:sldIdLst></p:presentation>')
            z.writestr('ppt/slides/slide1.xml', '<slide><font typeface="Arial"/></slide>')
            z.writestr('ppt/slides/_rels/slide1.xml.rels',
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                       'Target="https://example.com/report" TargetMode="External"/></Relationships>')
        self.frozen = safe_link.getvalue()
        self.source.write_bytes(self.frozen)
        _, ok_reply = self.submit(prefer_powerpoint=True)
        self.assertEqual(ok_reply['environment']['renderer_image'], 'macos-microsoft-powerpoint')

    def test_timeout_triggers_cooldown_so_queued_second_request_skips_powerpoint(self):
        self.mode = 'timeout'
        first_id = uuid.uuid4().hex
        second_id = uuid.uuid4().hex
        args = ['--convert-to', 'pdf', '--outdir', str(self.dest), str(self.source)]
        (self.queue / (first_id + '.request.json')).write_text(json.dumps({'args': args}))
        (self.queue / (second_id + '.request.json')).write_text(json.dumps({'args': args}))
        runner.render_requests(self.job, trajectory=Mock(), tick=self.tick, prefer_powerpoint=True)
        self.assertEqual(self.docker_calls, 2)
        self.assertEqual(len(self.stages), 1)
        self.assertEqual(self.clock, 21.0)
        reasons = {payload['reason'] for name, payload in self.events() if name == 'render.powerpoint_fallback'}
        self.assertEqual(reasons, {'powerpoint_timeout', 'powerpoint_cooldown'})
        # After cooldown elapses, PowerPoint is tried again cleanly.
        self.mode = 'success'
        self.clock += native._COOLDOWN_SECONDS + 1.0
        _, recovered = self.submit(prefer_powerpoint=True)
        self.assertEqual(recovered['environment']['renderer_image'], 'macos-microsoft-powerpoint')

    def test_env_switch_and_legacy_default_skip_native(self):
        with patch.object(native, 'render_pdf') as render:
            self.submit()
            with patch.dict(os.environ, {'PPTX_MACOS_POWERPOINT_RENDER': '0'}):
                self.submit(prefer_powerpoint=True)
            render.assert_not_called()
        self.assertEqual(self.docker_calls, 2)
        self.assertNotIn('render.powerpoint_fallback', [name for name, _ in self.events()])
        with patch.dict(os.environ, {'PPTX_MACOS_POWERPOINT_RENDER': '0'}):
            self.assertEqual(native.render_pdf(self.frozen, stem='deck', expected_pages=2),
                             (None, 'powerpoint_disabled'))

    def test_custom_job_font_requires_docker_even_when_deck_only_requests_arial(self):
        self.records.append({'family': 'Job-local display'})
        self.assert_fallback('custom_job_font_requires_libreoffice')
        self.assertFalse(self.stages)

    def test_missing_requested_font_and_no_standard_family_bypass(self):
        # Standard families NOT in installed_font_families() must NOT bypass the check.
        self.assertEqual(native.fonts_supported_by_powerpoint(['Microsoft YaHei'], []),
                         (False, 'missing_system_font:Microsoft YaHei'))
        self.assertEqual(native.fonts_supported_by_powerpoint(['  ', 'Arial'], [{'family': 'Custom Installed'}]),
                         (True, ''))
        self.assertEqual(native.fonts_supported_by_powerpoint(['Uninstalled'], []),
                         (False, 'missing_system_font:Uninstalled'))
        self.source.write_bytes(presentation('Uninstalled'))
        self.assert_fallback('missing_system_font:Uninstalled')
        self.assertFalse(self.stages)

    def test_contended_lock_ticks_and_observes_shared_time_budget(self):
        # Make the lock remain occupied for the whole request without sleeping.
        def busy(timeout):
            self.clock += timeout
            return False
        lock = self.patch(native, '_LOCK', spec=threading.Lock())
        lock.acquire.side_effect = busy
        result = native.render_pdf(self.frozen, stem='deck', expected_pages=2, timeout=.5, tick=self.tick)
        self.assertEqual(result, (None, 'powerpoint_timeout'))
        self.assertEqual(self.tick.call_count, 2)
        lock.release.assert_not_called()
        self.pop.assert_not_called()
        self.assertFalse(list((self.office / '.rick-ppt-render').iterdir()))

    def test_workflow_config_and_old_bridge_signatures(self):
        calls = []
        run = object.__new__(Execution)
        run.cfg = {}
        def modern(root, trajectory=None, tick=None, *, prefer_powerpoint=False):
            calls.append((root, prefer_powerpoint))
        run.bridge = SimpleNamespace(render_requests=modern)
        run._render_requests(self.job, trajectory=None, tick=self.tick)
        run.cfg['macos_powerpoint_render'] = False
        run._render_requests(self.job)
        run.bridge.render_requests = lambda root: calls.append((root, 'legacy'))
        run._render_requests(self.job, trajectory=None, tick=self.tick)
        self.assertEqual(calls, [(self.job, True), (self.job, False), (self.job, 'legacy')])

    def test_run_with_renderer_propagates_host_config(self):
        child = Mock(returncode=0)
        self.pop.side_effect = None
        self.pop.return_value = child
        service = self.patch(runner, 'render_requests')
        self.patch(runner, 'FontBroker')
        self.patch(runner.time, 'sleep')
        for cfg, expected in (({}, True), ({'macos_powerpoint_render': False}, False)):
            child.poll.side_effect = [None, 0, 0]
            runner.run_with_renderer(cfg, self.job, ['validation'], media_broker=Mock())
            self.assertEqual(service.call_args.kwargs['prefer_powerpoint'], expected)

    def test_concurrent_waiter_sees_cooldown_before_unlock_no_double_launch(self):
        # Thread 1 fails in osascript while holding _LOCK; Thread 2 waits on _LOCK
        # and must see cooldown immediately upon wakeup instead of launching a second osascript.
        entered = threading.Event()
        release = threading.Event()
        launches = []

        def controlled_popen(command, **kwargs):
            launches.append(command)
            self.stages.append(Path(command[3]).parent)
            entered.set()
            release.wait(timeout=5)
            proc = MagicMock()
            proc.__enter__.return_value = proc
            proc.wait.return_value = proc.poll.return_value = 1
            return proc

        self.pop.side_effect = controlled_popen
        results = [None, None]

        def run_one(idx):
            results[idx] = native.render_pdf(self.frozen, stem=f'deck{idx}', expected_pages=2)

        t1 = threading.Thread(target=run_one, args=(0,))
        t1.start()
        self.assertTrue(entered.wait(timeout=5))
        t2 = threading.Thread(target=run_one, args=(1,))
        t2.start()
        # Give t2 a moment to block on _LOCK before releasing t1.
        threading.Event().wait(0.05)
        release.set()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertEqual(results[0], (None, 'osascript_failed'))
        self.assertEqual(results[1], (None, 'powerpoint_cooldown'))
        self.assertEqual(len(launches), 1)

    def test_outer_renderer_timeout_preserves_host_override(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(runner.environment(self.job)['PPTX_RENDER_TIMEOUT_SECONDS'], '210')
            os.environ['PPTX_RENDER_TIMEOUT_SECONDS'] = '240'
            self.assertEqual(runner.environment(self.job)['PPTX_RENDER_TIMEOUT_SECONDS'], '240')
        proxy_text = (Path(__file__).resolve().parent / 'soffice-proxy.py').read_text(encoding='utf-8')
        self.assertIn("'darwin':180", proxy_text)


class FontDiscoveryTests(unittest.TestCase):
    def test_office_name_table_and_fontconfig_families_are_cached_together(self):
        from fontTools.ttLib import TTCollection, TTFont, newTable
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            fonts = app / 'Contents/Resources/DFonts'
            fonts.mkdir(parents=True)
            with TTCollection() as collection:
                for name in ('Fixture Bundled', 'DengXian'):
                    face = TTFont()
                    face['name'] = newTable('name')
                    face['name'].names = []
                    face['name'].setName(name, 1, 3, 1, 0x409)
                    collection.fonts.append(face)
                collection.save(fonts / 'opaque.ttc')
            families = native.installed_font_families
            families.cache_clear()
            self.addCleanup(families.cache_clear)
            with patch.object(native, 'POWERPOINT_APP', app), patch.object(native.shutil, 'which', return_value='fc-list'), \
                 patch.object(native.subprocess, 'run', return_value=SimpleNamespace(stdout='Test System,系统字体\n')) as fc:
                names = families()
                self.assertTrue({'fixture bundled', 'dengxian', '等线', 'test system', '系统字体'} <= names)
                self.assertEqual(families(), names)
                fc.assert_called_once()
                self.assertEqual(fc.call_args.args[0], ['fc-list', ':', 'family'])
                self.assertLessEqual(fc.call_args.kwargs['timeout'], 2.0)

    def test_unused_theme_script_fonts_do_not_block_powerpoint(self):
        blank = (Path(__file__).resolve().parent.parent / 'pptx-agent/skills/pptx/assets/blank.pptx').read_bytes()
        with patch.object(native, 'installed_font_families',
                          return_value={'arial', 'calibri', 'dengxian', '等线', 'simsun', '宋体'}):
            ok, reason = native.fonts_supported_by_powerpoint(['Cordia New', 'Mangal', 'Arial'], [], frozen_bytes=blank)
            self.assertTrue(ok, reason)

        # Missing Calibri referenced via +mj-lt/+mn-lt in slideMaster1.xml MUST trigger fallback.
        with patch.object(native, 'installed_font_families', return_value={'arial', 'simsun', '宋体'}):
            ok_cal, reason_cal = native.fonts_supported_by_powerpoint(['Arial'], [], frozen_bytes=blank)
            self.assertFalse(ok_cal)
            self.assertEqual(reason_cal, 'missing_system_font:Calibri')

        # Theme +mn-ea explicitly pointing to an uninstalled font MUST trigger fallback.
        theme_ea_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(blank), 'r') as src, zipfile.ZipFile(theme_ea_buf, 'w') as dst:
            for item in src.infolist():
                raw = src.read(item.filename)
                if item.filename == 'ppt/theme/theme1.xml':
                    raw = raw.replace(b'<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/>',
                                      b'<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface="MissingThemeEA"/>')
                dst.writestr(item, raw)
        with patch.object(native, 'installed_font_families', return_value={'arial', 'calibri', 'simsun', '宋体'}):
            ok_ea, reason_ea = native.fonts_supported_by_powerpoint(['Arial'], [], frozen_bytes=theme_ea_buf.getvalue())
            self.assertFalse(ok_ea)
            self.assertEqual(reason_ea, 'missing_system_font:MissingThemeEA')

        # CJK text using blank.pptx's Hans="宋体" theme fallback requires 宋体 to be installed.
        cjk_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(blank), 'r') as src, zipfile.ZipFile(cjk_buf, 'w') as dst:
            for item in src.infolist():
                raw = src.read(item.filename)
                if item.filename == 'ppt/slides/slide1.xml':
                    raw = raw.replace(b'</p:spTree>',
                        '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                        '<p:nvSpPr><p:cNvPr id="98" name="ZH"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                        '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>中文测试</a:t></a:r></a:p></p:txBody>'
                        '</p:sp></p:spTree>'.encode('utf-8'))
                dst.writestr(item, raw)
        with patch.object(native, 'installed_font_families', return_value={'arial', 'calibri'}):
            ok_zh, reason_zh = native.fonts_supported_by_powerpoint(['Arial'], [], frozen_bytes=cjk_buf.getvalue())
            self.assertFalse(ok_zh)
            self.assertEqual(reason_zh, 'missing_system_font:宋体')

        # Japanese lang="ja-JP" with pure Kanji must resolve Jpan (not Hans), and Arabic must resolve Arab via +mn-cs.
        jp_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(blank), 'r') as src, zipfile.ZipFile(jp_buf, 'w') as dst:
            for item in src.infolist():
                raw = src.read(item.filename)
                if item.filename == 'ppt/slides/slide1.xml':
                    raw = raw.replace(b'</p:spTree>',
                        ('<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                         'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                         '<p:nvSpPr><p:cNvPr id="97" name="JP"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                         '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>'
                         '<a:rPr lang="ja-JP"/><a:t>東京大学</a:t>'
                         '</a:r></a:p></p:txBody></p:sp></p:spTree>').encode('utf-8'))
                dst.writestr(item, raw)
        with patch.object(native, 'installed_font_families', return_value={'arial', 'calibri', 'simsun', '宋体'}):
            ok_jp, reason_jp = native.fonts_supported_by_powerpoint(['Arial'], [], frozen_bytes=jp_buf.getvalue())
            self.assertFalse(ok_jp)
            self.assertEqual(reason_jp, 'missing_system_font:ＭＳ Ｐゴシック')

        ar_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(blank), 'r') as src, zipfile.ZipFile(ar_buf, 'w') as dst:
            for item in src.infolist():
                raw = src.read(item.filename)
                if item.filename == 'ppt/theme/theme1.xml':
                    raw = raw.replace(b'<a:font script="Arab" typeface="Arial"/>',
                                      b'<a:font script="Arab" typeface="MissingArabFont"/>')
                if item.filename == 'ppt/slides/slide1.xml':
                    raw = raw.replace(b'</p:spTree>',
                        ('<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                         'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                         '<p:nvSpPr><p:cNvPr id="96" name="AR"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                         '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>'
                         '<a:rPr lang="ar-SA"/><a:t>مرحبا</a:t>'
                         '</a:r></a:p></p:txBody></p:sp></p:spTree>').encode('utf-8'))
                dst.writestr(item, raw)
        with patch.object(native, 'installed_font_families', return_value={'arial', 'calibri', 'times new roman'}):
            ok_ar, reason_ar = native.fonts_supported_by_powerpoint(['Arial'], [], frozen_bytes=ar_buf.getvalue())
            self.assertFalse(ok_ar)
            self.assertEqual(reason_ar, 'missing_system_font:MissingArabFont')

        # Unreferenced theme file with a missing font must NOT block PowerPoint.
        orphan_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(blank), 'r') as src, zipfile.ZipFile(orphan_buf, 'w') as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
            dst.writestr('ppt/theme/theme99.xml',
                         '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                         '<a:themeElements><a:fontScheme name="Orphan">'
                         '<a:majorFont><a:latin typeface="UnreferencedMissingFont"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
                         '<a:minorFont><a:latin typeface="UnreferencedMissingFont"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
                         '</a:fontScheme></a:themeElements></a:theme>')
        with patch.object(native, 'installed_font_families', return_value={'arial', 'calibri'}):
            ok_orph, reason_orph = native.fonts_supported_by_powerpoint(['Arial'], [], frozen_bytes=orphan_buf.getvalue())
            self.assertTrue(ok_orph, reason_orph)

        # An actually used missing explicit font on a slide still triggers LibreOffice fallback.
        with patch.object(native, 'installed_font_families',
                          return_value={'arial', 'calibri', 'dengxian', '等线', 'simsun', '宋体'}):
            buf = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(blank), 'r') as src, zipfile.ZipFile(buf, 'w') as dst:
                for item in src.infolist():
                    raw = src.read(item.filename)
                    if item.filename == 'ppt/slides/slide1.xml':
                        raw = raw.replace(b'</p:spTree>',
                            b'<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                            b'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                            b'<p:nvSpPr><p:cNvPr id="99" name="T"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                            b'<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>'
                            b'<a:rPr><a:ea typeface="MissingCustomCJK"/></a:rPr><a:t>hi</a:t>'
                            b'</a:r></a:p></p:txBody></p:sp></p:spTree>')
                    dst.writestr(item, raw)
            ok2, reason2 = native.fonts_supported_by_powerpoint(['MissingCustomCJK'], [], frozen_bytes=buf.getvalue())
            self.assertFalse(ok2)
            self.assertEqual(reason2, 'missing_system_font:MissingCustomCJK')

    def test_font_update_marker_reloads_idle_powerpoint_once_and_skips_when_busy(self):
        from unittest import mock as _mock
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(strict=True)
            with _mock.patch.object(native, 'OFFICE_GROUP_CONTAINER', root):
                self.assertTrue(native.mark_fonts_updated(clear_cache=False))
                render_root = root / '.rick-ppt-render'
                busy = _mock.Mock(returncode=0, stdout=b'busy\n')
                idle = _mock.Mock(returncode=0, stdout=b'idle\n')
                with _mock.patch.object(native.subprocess, 'run', return_value=busy) as run_busy:
                    self.assertFalse(native._reload_for_new_fonts(render_root, native.time.monotonic() + 20))
                    run_busy.assert_called_once()
                    self.assertFalse((render_root / '.fonts-loaded').exists())
                with _mock.patch.object(native.subprocess, 'run', return_value=idle) as run_idle:
                    self.assertTrue(native._reload_for_new_fonts(render_root, native.time.monotonic() + 20))
                    run_idle.assert_called_once()
                    self.assertTrue((render_root / '.fonts-loaded').exists())
                    self.assertFalse(native._reload_for_new_fonts(render_root, native.time.monotonic() + 20))
                    run_idle.assert_called_once()


if __name__ == '__main__':
    unittest.main()
