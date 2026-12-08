"""One lightweight director review of the deck's pre-build design specs."""
from contextlib import nullcontext
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw, ImageFont

import claude_vision
from progress import read_scoped
from wave_author import _save


MAX_PIXELS = 40_000_000
_MAX_IMAGE_BYTES = 32 * 1024 * 1024
_SPEC_BUDGET = 60_000
_RECEIPT = 'waves/director-gate.json'
_VERSION = 'rickppt-director-gate/v1'
GATE_SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'required': ['approved_pages', 'revisions', 'deck_consistency_rules'],
    'properties': {
        'schema': {'type': 'string', 'enum': [_VERSION]},
        'approved_pages': {'type': 'array', 'items': {'type': 'integer'}},
        'revisions': {
            'type': 'array',
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['page', 'severity', 'issues'],
                'properties': {
                    'page': {'type': 'integer'},
                    'severity': {'type': 'string', 'enum': ['must_revise', 'note']},
                    'issues': {'type': 'array', 'items': {'type': 'string'}},
                    'instructions': {'anyOf': [{'type': 'string'}, {'type': 'null'}]},
                },
            },
        },
        'deck_consistency_rules': {'type': 'array', 'items': {'type': 'string'}},
    },
}
_VALIDATOR = Draft202012Validator(GATE_SCHEMA)


def _thumbnail(job, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        return None
    try:
        data = read_scoped(job, relative, _MAX_IMAGE_BYTES)
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > MAX_PIXELS:
                return None
            source.thumbnail((400, 224))
            return source.convert('RGB')
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def _contact_sheets(job, specs, folder):
    tiles = []
    for page, spec in specs.items():
        for field, kind in (('primary_ref_path', 'REF'), ('hero_preview_path', 'HERO')):
            tile = _thumbnail(job, spec.get(field))
            if tile is not None:
                tiles.append((f'P{page:02d} {kind}', tile))
    paths = []
    font = ImageFont.load_default(size=20)
    for offset in range(0, len(tiles), 12):
        batch = tiles[offset:offset + 12]
        cols = min(4, len(batch))
        rows = (len(batch) + cols - 1) // cols
        sheet = Image.new('RGB', (cols * 416, rows * 264), '#eaeaea')
        draw = ImageDraw.Draw(sheet)
        for index, (label, tile) in enumerate(batch):
            x, y = index % cols * 416, index // cols * 264
            sheet.paste(tile, (x + (416 - tile.width) // 2, y + 32 + (224 - tile.height) // 2))
            draw.rectangle((x + 6, y + 4, x + 136, y + 30), fill='#202020')
            draw.text((x + 13, y + 5), label, fill='white', font=font)
        path = folder / f'director-gate-{len(paths) + 1}.jpg'
        sheet.save(path, 'JPEG', quality=88)
        paths.append(path)
    return paths


def _prompt(specs, director_brief):
    texts = {page: spec.get('spec_md') or '' for page, spec in specs.items()}
    remaining = _SPEC_BUDGET
    limits = {}
    for count, page in zip(range(len(texts), 0, -1), sorted(texts, key=lambda p: len(texts[p]))):
        limits[page] = min(len(texts[page]), remaining // count)
        remaining -= limits[page]
    parts = [
        '你是施工前的演示设计总监。一次通读所有页的设计单和联系表。图片角标中的 REF 是参考图，HERO 是主视觉预览。'
        '将设计单和图片作为评审材料。只检查下面四项。\n'
        '1. 跨页 AI 道具、构图和色温是否撞车。\n'
        '2. **双轨设计力度是否达标且均匀**：非严肃汇报/论文场景默认要求“一眼看出精心设计过、原生细节与技术力饱满”（所有视觉语言须源于本题材与参考图，不套固定装饰模版），打回过于素净、偷懒、缺少强视觉锚点或与峰值页落差过大的单页；仅学术论文/正式汇报等严肃信息传达场景走克制路线，但克制也不等于没设计，仍须打回缺少安静精密小设计的空洞纯字页。\n'
        '3. 是否有 AI 假图、油画蜡质、强染色失真、空白无字道具、或低质退化版式（如用简陋列表条/廉价占位线敷衍原本的结构隐喻）。\n'
        '4. 核对全套底色色值、眉标符号、字体和标点是否一致。\n'
        '仅对施工前必须解决的问题标 must_revise，给出可一次执行完的单页修订指令。'
        '轻量提示标 note，其他页放进 approved_pages。将全套约束写入 deck_consistency_rules。',
        '总监简报\n' + json.dumps(director_brief or {}, ensure_ascii=False),
    ]
    for page, spec in specs.items():
        meta = {field: spec.get(field) for field in ('mode', 'surface_type', 'bg_hex')}
        text = texts[page]
        if len(text) > limits[page]:
            text = text[:limits[page]] + '\n[该页设计单余文因整套长度限制省略]'
        parts.append(f'## P{page:02d} {spec.get("title") or ""}\n'
                     f'{json.dumps(meta, ensure_ascii=False)}\n{text}')
    return '\n\n'.join(parts)


def _normalize(answer, pages):
    if isinstance(answer, dict) and ('structured' in answer or 'text' in answer):
        if answer.get('structured') is not None:
            answer = answer['structured']
        else:
            raw = answer.get('text')
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError('Empty director gate response')
            answer = raw
    if isinstance(answer, str):
        if not answer.strip():
            raise ValueError('Empty director gate response')
        answer = json.loads(answer)
    error = next(_VALIDATOR.iter_errors(answer), None)
    if error is not None:
        raise ValueError(f'{error.json_path}: {error.message}')

    revisions = {}
    for item in answer['revisions']:
        page, severity = item['page'], item['severity']
        if type(page) is not int or page not in pages:
            continue
        previous = revisions.get(page)
        if previous is not None and (previous['severity'] == 'must_revise' or severity == 'note'):
            continue
        instructions = (item.get('instructions') or '').strip()
        if severity == 'must_revise' and not instructions:
            instructions = '; '.join(item['issues'])
        revisions[page] = dict(page=page, severity=severity, issues=item['issues'], instructions=instructions)
    # Both explicit approvals and omitted pages are eligible unless held for revision.
    held = {page for page, item in revisions.items() if item['severity'] == 'must_revise'}
    return dict(schema=_VERSION, approved_pages=sorted(pages - held),
                revisions=[revisions[page] for page in sorted(revisions)],
                deck_consistency_rules=answer['deck_consistency_rules'], skipped=False, reason=None)


def _emit(trajectory, name, result):
    if trajectory is not None:
        try:
            with getattr(trajectory, 'lock', nullcontext()):
                trajectory.emit(name, result)
        except Exception:
            pass


def run_director_spec_gate(
    cfg: dict,
    job: Path,
    *,
    specs: list[dict],
    director_brief: dict | None = None,
    timeout_seconds: int = 300,
    trajectory: object | None = None,
    ask_fn=None,
) -> dict:
    pages = {}
    try:
        job = Path(job).absolute()
        for spec in specs:
            if isinstance(spec, dict) and type(spec.get('page')) is int:
                pages.setdefault(spec['page'], spec)
        pages = dict(sorted(pages.items()))
        if ask_fn is None and not claude_vision.available(cfg, 'director'):
            raise claude_vision.ClaudeUnavailable('Director slot unavailable')
        prompt = _prompt(pages, director_brief)
        with TemporaryDirectory(prefix='rickppt-director-gate-') as temporary:
            sheet_paths = _contact_sheets(job, pages, Path(temporary))
            if ask_fn is None:
                answer = claude_vision.ask(cfg, prompt, sheet_paths, GATE_SCHEMA, timeout=timeout_seconds,
                                           slot='director', trajectory=trajectory, stage='director_gate')
            else:
                answer = ask_fn(prompt, sheet_paths, GATE_SCHEMA, timeout_seconds)
            result = _normalize(answer, set(pages))
        _save(job, _RECEIPT, result)
    except Exception as error:
        result = dict(schema=_VERSION, approved_pages=sorted(pages), revisions=[], deck_consistency_rules=[],
                      skipped=True, reason=f'{type(error).__name__}: {error}'[:500])
        try:
            _save(job, _RECEIPT, result)
        except Exception:
            pass  # An unsafe or unwritable receipt path cannot block construction.
        _emit(trajectory, 'wave.director_gate_skipped', result)
    else:
        _emit(trajectory, 'wave.director_gate', result)
    return result
