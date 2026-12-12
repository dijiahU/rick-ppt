"""One-shot Claude calls with images, through the operator's local Claude Code CLI.

Used where a second model's eye helps more than another GPT pass: the in-author design
critique and the independent visual review. No tools, no files: everything the model may
use is in the single message, so a call costs one prompt plus the images (about 20k
tokens for a five-page deck) and returns in about a minute.

  ask(cfg, prompt, images, schema=None) -> {'text', 'structured', 'usage', 'cost_usd', 'seconds', 'model'}

Settings (runner/settings.local.json): "claude_cli" (path, default: claude on PATH or
~/.local/bin/claude), "claude_model" (default "opus"). Raises ClaudeUnavailable when the
CLI is missing or the call fails, so callers can fall back to their GPT route.

With `slot=`, model_slots decides who answers instead: the same call may go to an
OpenAI-compatible API or to another installed CLI (see model_slots.py). The return shape
is the same either way.
"""
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from usage_ledger import count

MEDIA = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}
_LOG = logging.getLogger(__name__)
_AGY_DISCONNECT = re.compile(r'\b(?:EOF|connection reset|broken pipe|TLS handshake timeout|i/o timeout)\b', re.I)
_AGY_FORMAT_ERROR = re.compile(r'\b(?:format[ _]error|schema[ _]error|schema validation|invalid (?:JSON )?schema)\b', re.I)
_AGY_RETRY_DELAYS = (2, 4)


class ClaudeUnavailable(RuntimeError):
    pass


def cli(cfg):
    path = cfg.get('claude_cli') or shutil.which('claude') or str(Path.home() / '.local/bin/claude')
    return path if Path(path).is_file() else None


def available(cfg, slot=None):
    """Whether this slot can answer here. No slot: the local Claude CLI, as before."""
    if cfg.get('claude_review', True) is False or cfg.get('_customer_funded'):
        return False
    if slot is None:
        return cli(cfg) is not None
    import model_slots
    try:
        value = model_slots.slot_config(cfg, slot)
        if value.get('adapter') == 'codex_cli':
            return bool(value.get('one_shot') is True and not value.get('provider')
                        and isinstance(value.get('model'), str)
                        and value['model'].strip() and shutil.which('codex'))
        return model_slots.available(cfg, slot)
    except (ValueError, OSError):
        return False


def _schema_prompt(prompt, schema):
    return (prompt + '\n\nReply with exactly one JSON object and nothing else. It must validate against this JSON Schema:\n'
            + json.dumps(schema, ensure_ascii=False))


def _ask_cli(value, prompt, images, schema, timeout, observation=None):
    """One call to an arbitrary installed CLI: `{prompt}`, `{model}` and `{images}` placeholders."""
    text = _schema_prompt(prompt, schema) if schema is not None else prompt
    paths = [str(Path(image).resolve()) for image in images]
    submitted = []
    command = []
    for token in value['command']:
        if observation and '{images}' in token:
            submitted.extend((path, path) for _ in range(token.count('{images}')) for path in paths)
        if token == '{images}':
            command += paths
        elif '{images}' in token:
            command.append(token.replace('{images}', ' '.join(paths)))
        else:
            command.append(token.replace('{prompt}', text).replace('{model}', value.get('model') or ''))
    stdin = text if value.get('prompt_mode', 'arg') == 'stdin' and '{prompt}' not in value['command'] else None
    env = {k: v for k, v in os.environ.items() if not k.startswith(('CODEX_', 'PPTX_'))}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='pptx-model-') as work:
        if observation:
            supplied = stdin is not None or any('{prompt}' in arg and '{images}' not in arg for arg in value['command'])
            observation.prepare('cli', value.get('model') or value['command'][0], text if supplied else '',
                                schema if supplied else None, submitted, 'host_staged_for_read')
        try:
            done = subprocess.run(command, input=None if stdin is None else stdin.encode(),
                                  capture_output=True, cwd=work, env=env, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ClaudeUnavailable(f'{value["command"][0]} call failed: {type(error).__name__}') from error
    if done.returncode != 0:
        detail = done.stderr.decode('utf-8', 'replace')[:300]
        raise ClaudeUnavailable(f'{value["command"][0]} exited {done.returncode}: {detail}')
    reply = done.stdout.decode('utf-8', 'replace')
    import model_api
    structured = model_api._extract_json(reply)
    if structured is None and schema is not None:
        if observation:
            observation.finish('format_error', {'text': reply})
        raise ClaudeUnavailable(f'{value["command"][0]} returned no JSON report')
    return {'text': reply, 'structured': structured, 'usage': None, 'cost_usd': None,
            'seconds': round(time.monotonic() - started, 1), 'model': value.get('model') or value['command'][0],
            'adapter': 'cli'}


def _vision_max_edge(cfg):
    value = cfg.get('vision_stage_max_edge', 1280)
    if not isinstance(value, bool):
        try:
            edge = int(value)
            if edge >= 0:
                return edge
        except (TypeError, ValueError, OverflowError):
            pass
    return 1280


_MULTI_TILE_SHEET_RE = re.compile(
    r'^(?:visual-(?:pages|focus|overview|states|before|refs)|critique-(?:pages|refs)|'
    r'overview-group|director-gate|gap-page|(?:native-)?state-contact|page-contact|contact-sheet|contact-\d+)(?:[-_.\d]|$)',
    re.IGNORECASE,
)
_COLLAGE_STAGE_MAX_EDGE = 2880


def _is_multi_tile_sheet(source: Path) -> bool:
    return bool(_MULTI_TILE_SHEET_RE.match(source.name))


def _stage_image_for_vision(source: Path, target_dir: Path, index: int, max_edge: int) -> Path:
    effective_edge = max(max_edge, _COLLAGE_STAGE_MAX_EDGE) if (max_edge > 0 and _is_multi_tile_sheet(source)) else max_edge
    if effective_edge > 0:
        jpeg = target_dir / f'{index:02d}-{source.stem}.jpg'
        try:
            from PIL import Image

            with Image.open(source) as image:
                if max(image.size) > effective_edge:
                    image.thumbnail((effective_edge, effective_edge), Image.Resampling.LANCZOS)
                    if 'A' in image.getbands() or 'transparency' in image.info:
                        rgba = image.convert('RGBA')
                        rgb = Image.new('RGB', image.size, 'white')
                        rgb.paste(rgba, mask=rgba.getchannel('A'))
                    else:
                        rgb = image.convert('RGB')
                    rgb.save(jpeg, 'JPEG', quality=80, optimize=True)
                    return jpeg
        except Exception:
            with suppress(OSError):
                jpeg.unlink(missing_ok=True)
    target = target_dir / f'{index:02d}-{source.name}'
    shutil.copyfile(source, target)
    return target


def _agy_result(stdout):
    result = None
    for line in (stdout or b'').splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get('event') == 'result':
            result = row.get('result')
    return result if isinstance(result, dict) else {}


def _agy_error_detail(result):
    return str(result.get('error') or result.get('response') or result.get('status') or '')


def _agy_is_disconnect(result, stderr):
    status = result.get('status')
    if status in ('TIMEOUT', 'TIMED_OUT', 'DEADLINE_EXCEEDED'):
        return False
    detail = str(status or '') + '\n' + stderr
    if status != 'SUCCESS':
        detail += '\n' + _agy_error_detail(result)
    return bool(_AGY_DISCONNECT.search(detail) and not _AGY_FORMAT_ERROR.search(detail))


def _agy_usage(raw):
    raw = raw if isinstance(raw, dict) else {}
    cached = count(raw.get('cache_read_tokens')) or 0
    written = count(raw.get('cache_creation_tokens')) or 0
    return {'input_tokens': (count(raw.get('input_tokens')) or 0) + cached + written,
            'cached_input_tokens': cached, 'output_tokens': count(raw.get('output_tokens')) or 0,
            'reasoning_output_tokens': count(raw.get('thinking_tokens')) or 0}


def _record_agy(cfg, stage, model, raw, outcome, identity=None):
    ledger = cfg.get('_usage_ledger')
    if ledger is not None:
        try:
            ledger.record_agy(stage, model, raw, outcome=outcome, identity=identity, raw_usage=raw)
        except Exception as error:
            _LOG.warning('Unable to save agy usage receipt (%s)', type(error).__name__)


def _ask_agy(value, prompt, images, schema, timeout, observation=None, *, cfg=None, stage='agy'):
    """Run one agy stream-json turn against copies of the selected images."""
    import model_api

    started = time.monotonic()
    deadline = started + timeout
    model = value['model']
    cfg = cfg or {}
    max_edge = _vision_max_edge(cfg)
    observation_identity = getattr(observation, 'identity', None)
    identity = observation_identity.get('request_id') if isinstance(observation_identity, dict) else None
    raw_usage = None
    outcome = 'failed'
    env = {k: v for k, v in os.environ.items() if not k.startswith(('CODEX_', 'PPTX_')) and k != 'GEMINI_API_KEY'}
    try:
        with tempfile.TemporaryDirectory(prefix='pptx-agy-') as temp:
            work = Path(temp).resolve() / 'work'
            work.mkdir()
            listed = []
            staged = []
            for i, image in enumerate(images):
                source = Path(image)
                target = _stage_image_for_vision(source, work, i, max_edge)
                staged.append((source, target))
                listed.append(f'{source.name} -> {target}')
            if listed:
                cue = 'Call read_file on ALL listed image files in ONE parallel turn (do not read them one by one).\n' if len(listed) >= 2 else ''
                prompt = ('First use read_file to inspect every image listed below. Only read these images. '
                          'Do not run terminal commands, write or modify files, or access anything else inside '
                          'or outside this directory. Answer from the visible pixels and the instructions below.\n'
                          + cue + '\n'.join(listed) + '\n\n' + prompt)
            command = [value['executable'], '--input-format', 'stream-json', '--output-format', 'stream-json',
                       '--model', model, '--disable-slash-commands', '--sandbox',
                       '--settings', json.dumps(value['settings_override'], ensure_ascii=False),
                       '--print-timeout', f'{max(1, int(timeout))}s', '--add-dir', str(work)]
            if value.get('effort'):
                command += ['--effort', value['effort']]
            if schema is not None:
                schema_path = work / 'schema.json'
                schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding='utf-8')
                command += ['--json-schema', str(schema_path)]
            line = json.dumps({'event': 'user', 'message': {'content': prompt}}, ensure_ascii=False) + '\n'
            if observation:
                observation.prepare('agy_cli', model, prompt, schema, staged, 'host_staged_for_read')
            attempt_timeout = timeout + 30
            print_timeout = command.index('--print-timeout') + 1
            for attempt in range(len(_AGY_RETRY_DELAYS) + 1):
                done = subprocess.run(command, input=line.encode('utf-8'), capture_output=True, cwd=work,
                                      env=env, timeout=attempt_timeout)
                result = _agy_result(done.stdout)
                raw_usage = result.get('usage')
                stderr = done.stderr.decode('utf-8', 'replace').strip()
                result_detail = _agy_error_detail(result)
                if ((not done.returncode and result.get('status') == 'SUCCESS')
                        or attempt >= len(_AGY_RETRY_DELAYS)
                        or not _agy_is_disconnect(result, stderr)
                        or deadline - time.monotonic() < 20):
                    break
                time.sleep(_AGY_RETRY_DELAYS[attempt])
                attempt_timeout = deadline - time.monotonic()
                if attempt_timeout <= 0:
                    break
                _record_agy(cfg, stage, model, raw_usage, 'failed')
                raw_usage = None
                command = command[:print_timeout] + [f'{max(1, int(attempt_timeout))}s'] + command[print_timeout + 1:]
        if done.returncode or result.get('status') != 'SUCCESS':
            if observation and result:
                observation.finish('failed', {'text': result.get('response'), 'usage': raw_usage})
            detail = stderr or result_detail or 'missing result'
            raise ClaudeUnavailable(f'agy call failed (exit {done.returncode}): {detail}'[:300])
        text = result.get('response') or ''
        structured = result.get('structured_output')
        if structured is None and schema is not None:
            structured = model_api._extract_json(text)
            if structured is None:
                if observation:
                    observation.finish('format_error', {'text': text, 'usage': raw_usage})
                raise ClaudeUnavailable('agy returned no structured report')
        outcome = 'completed'
        return {'text': text, 'structured': structured, 'usage': _agy_usage(raw_usage), 'cost_usd': None,
                'seconds': round(time.monotonic() - started, 1), 'model': model, 'adapter': 'agy_cli'}
    except subprocess.TimeoutExpired as error:
        raw_usage = _agy_result(error.output).get('usage')
        raise ClaudeUnavailable('agy call failed: TimeoutExpired') from error
    except OSError as error:
        raise ClaudeUnavailable(f'agy call failed: {type(error).__name__}') from error
    finally:
        _record_agy(cfg, stage, model, raw_usage, outcome, identity)


def ask(cfg, prompt, images=(), schema=None, *, timeout=360, model=None, slot=None,
        trajectory=None, stage=None, observation=None):
    from trajectory_observations import ExternalTurn
    owned = observation is None
    if owned and trajectory is not None:
        observation = ExternalTurn(trajectory, stage=stage, slot=slot)
    try:
        answer = _ask(cfg, prompt, images, schema, timeout, model, slot, observation, stage=stage)
    except Exception:
        if observation:
            observation.finish('failed')
        raise
    if observation:
        observation.answer = answer
        if owned:
            observation.finish('ok')
    return answer


def _ask(cfg, prompt, images, schema, timeout, model, slot, observation, *, stage=None):
    """One call, answered by the slot's model when a slot is named."""
    binary = cli(cfg)
    adapter = 'claude_cli'
    if slot is not None:
        import model_slots
        try:
            value = model_slots.resolve(cfg, slot)
        except (model_slots.SlotUnavailable, ValueError) as error:
            raise ClaudeUnavailable(str(error)) from None
        adapter = value.get('adapter', 'claude_cli')
        if adapter == 'codex_cli':
            if not value.get('one_shot'):
                raise ClaudeUnavailable('This Codex slot uses the workflow session')
            if value.get('provider'):
                raise ClaudeUnavailable('Codex evaluation does not support custom providers')
            if not isinstance(value.get('model'), str) or not value['model'].strip():
                raise ClaudeUnavailable('Codex evaluation requires a model')
            import codex_evidence
            import model_api
            effort = value.get('effort', cfg.get('default_reasoning_effort', 'high'))
            usage_box = {}
            options = {'observation': observation} if observation else {}
            started = time.monotonic()
            try:
                text = codex_evidence._ask(value['model'], effort, prompt, images, schema=schema, timeout=timeout,
                                           cfg=cfg, stage=stage or slot or 'codex_slot', usage_out=usage_box, **options)
            except (RuntimeError, OSError, ValueError) as error:
                raise ClaudeUnavailable('Codex evaluation failed: ' + str(error)) from error
            structured = model_api._extract_json(text) if schema is not None else None
            if schema is not None and structured is None:
                if observation:
                    observation.finish('format_error', {'text': text, 'usage': usage_box or None})
                raise ClaudeUnavailable('Codex evaluation returned no JSON report')
            return {'text': text, 'structured': structured, 'usage': usage_box or None, 'cost_usd': None,
                    'seconds': round(time.monotonic() - started, 1), 'model': value['model'],
                    'adapter': adapter}
        if adapter == 'openai_api':
            import model_api
            try:
                if observation:
                    value = {**value, '_trajectory_observation': observation}
                return model_api.ask(value, prompt, images, schema, timeout=timeout)
            except model_api.ApiUnavailable as error:
                raise ClaudeUnavailable(str(error)) from None
        if adapter == 'cli':
            return _ask_cli(value, prompt, images, schema, timeout, observation)
        if adapter == 'agy_cli':
            return _ask_agy(value, prompt, images, schema, timeout, observation, cfg=cfg, stage=stage or slot or 'agy')
        binary = value.get('executable') or binary
        model = value.get('model') or model
    if binary is None:
        raise ClaudeUnavailable('Claude CLI not found')
    model = model or cfg.get('claude_model', 'opus')
    content = []
    inline = []
    for image in images:
        image = Path(image)
        data = image.read_bytes()
        if observation:
            inline.append((image, data))
        content += [{'type': 'text', 'text': image.name},
                    {'type': 'image', 'source': {'type': 'base64', 'media_type': MEDIA.get(image.suffix.lower(), 'image/png'),
                                                 'data': base64.b64encode(data).decode()}}]
    # The operator's API relay rejects --json-schema requests (403 "client anomaly"), which
    # silently sent every structured review to the GPT fallback. Default: put the schema in
    # the prompt and parse the reply; "claude_json_schema": true restores the CLI flag.
    native_schema = schema is not None and cfg.get('claude_json_schema') is True
    if schema is not None and not native_schema:
        prompt = _schema_prompt(prompt, schema)
    content.append({'type': 'text', 'text': prompt})
    line = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': content}})
    command = [binary, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
               '--model', model, '--tools', '', '--max-turns', '3']
    if native_schema:
        command += ['--json-schema', json.dumps(schema)]
    env = {k: v for k, v in os.environ.items() if not k.startswith(('CODEX_', 'PPTX_'))}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='pptx-claude-') as work:
        if observation:
            observation.prepare('claude_cli', model, prompt, schema, inline)
        try:
            done = subprocess.run(command, input=line.encode(), capture_output=True, cwd=work, env=env, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ClaudeUnavailable(f'Claude call failed: {type(error).__name__}') from error
    final = None
    for row in done.stdout.decode(errors='replace').splitlines():
        try:
            event = json.loads(row)
        except ValueError:
            continue
        if event.get('type') == 'result':
            final = event
    if done.returncode != 0 or final is None or final.get('is_error'):
        if observation and final:
            observation.finish('failed', {'text': final.get('result'), 'usage': final.get('usage')})
        raise ClaudeUnavailable(f'Claude call failed (exit {done.returncode})')
    structured = final.get('structured_output')
    if structured is None and schema is not None:
        text = final.get('result') or ''
        try:
            structured = json.loads(text[text.index('{'):text.rindex('}') + 1])
        except ValueError:
            if observation:
                observation.finish('format_error', {'text': text, 'usage': final.get('usage')})
            raise ClaudeUnavailable('Claude returned no structured report')
    return {'text': final.get('result') or '', 'structured': structured, 'usage': final.get('usage'),
            'cost_usd': final.get('total_cost_usd'), 'seconds': round(time.monotonic() - started, 1), 'model': model}
