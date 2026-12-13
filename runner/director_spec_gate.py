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
_SPEC_BUDGET = 14_000
_PROMPT_TARGET = 16_000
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
            if 'A' in source.getbands() or 'transparency' in source.info:
                rgba = source.convert('RGBA')
                bg = Image.new('RGBA', rgba.size, (234, 234, 234, 255))
                return Image.alpha_composite(bg, rgba).convert('RGB')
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


_SPEC_OVER_BUDGET_CHARS = 3800


def _compact_director_summary(brief):
    brief = brief or {}
    summary = {key: brief[key] for key in ('subject', 'audience', 'expectations', 'wrong_looks') if key in brief}
    direction = brief.get('visual_direction')
    if isinstance(direction, dict):
        summary['visual_direction'] = {key: direction[key] for key in (
            'stance_one_liner', 'sensory_anchor', 'register', 'core_concept', 'allow_warm_ground',
            'palette_hex', 'font_pairing', 'signature_devices'
        ) if key in direction}
    pages = brief.get('page_blueprint')
    fields = ('page', 'role', 'craft_intensity', 'page_tension', 'accent_break', 'image_priority', 'surface_mood')
    summary['page_blueprint'] = [
        {key: (row[key][:48] if key == 'page_tension' and isinstance(row[key], str) else row[key])
         for key in fields if key in row}
        for row in (pages if isinstance(pages, list) else []) if isinstance(row, dict)
    ]
    return summary


def _excerpt(text, limit):
    return text.encode('utf-8')[:max(0, limit)].decode('utf-8', errors='ignore')


def _spec_budget(value, *, minimum):
    try:
        return max(minimum, min(120_000, int(value))) if type(value) is not bool else _SPEC_BUDGET
    except (TypeError, ValueError, OverflowError):
        return _SPEC_BUDGET


def _prompt(specs, director_brief, *, spec_budget=_SPEC_BUDGET):
    summary = _compact_director_summary(director_brief)
    rhythm = summary.pop('page_blueprint')
    parts = [
        '你是施工前的演示设计总监。通读结构卡与联系表（REF 为参考，HERO 为主视觉）。核对六项硬标准：\n'
        '1. 同一实体道具或拟物母题全套超过 2 页即打回；检查邻页构图和色温是否连撞。\n'
        '2. **构图骨架多样性与防拥挤**：12 页内“左图右文/左文右图/左右两栏”总计不得超过 3 页且严禁连续两页同为左右分栏（超出须标 must_revise 改用上下横分、全出血浮字、全宽图解或非对称留白嵌图）；半栏文字区严禁塞超 3 层导致发挤；严禁任何文字/装饰大数字超出 16:9 画布边缘裁切出血，封面禁止带章节编号眉标。\n'
        '3. 真实满出血照片禁止叠加假中缝、折痕、邮票、封条或 L 形角标。\n'
        '4. 优先真实素材。打回失真、空白无字道具、unreviewed 草图及替代可实拍主体的 AI 假图。AI 写实主图最多 4 页；透明小插画（spot_art）与纯净氛围底图（custom_backdrop）不受 4 页上限限制，鼓励在合适页面统一画风使用。\n'
        '5. **明暗连贯与双轨设计力度**：浅色/人文/演讲类正文全程保持浅色与柔和主题色族，严禁在正文中间突然翻成纯黑/深炭底（accent_break 靠柔和主题色铺底、满出血实拍或巨型排版留白制造高潮，而非强翻黑底）；保留 breathing 呼吸感，确保强视觉锚点，打回低质退化版式。\n'
        '6. 禁止假图表、无意义图例、机器图注、上屏 CC 用户名/文件名、无意义英文和伪精确坐标。'
        '核查是否守住全局态度、感受本质与本页反差，拒绝生搬不适配真实中文字数和数据密度的参考图外壳。'
        '检查底色、眉标、font_pairing 与标点一致性；仅 spec_over_budget 超字数而无真实构图/素材硬伤时一律标 note，禁止仅因字数触发 must_revise。\n'
        '施工前必须解决的问题标 must_revise 并给出单页指令。轻量问题标 note。其余页放入 approved_pages，'
        '通用约束写入 deck_consistency_rules。',
        '全局定调\n' + _excerpt(json.dumps(summary, ensure_ascii=False), 1800),
        '跨页节奏\n' + _excerpt('\n'.join(_excerpt(json.dumps(row, ensure_ascii=False), 300) for row in rhythm), 3000),
    ]
    marker = '\n[该页设计单余文省略]'
    remaining = _spec_budget(spec_budget, minimum=1000)
    default_budget = remaining == _SPEC_BUDGET
    card_budget = 580
    if default_budget and specs:
        header_size = len('\n\n'.join(parts).encode('utf-8'))
        card_budget = min(card_budget, (_PROMPT_TARGET - header_size) // len(specs) - len(marker.encode('utf-8')) - 3)
    cards, texts = {}, {}
    for page, spec in specs.items():
        text = spec.get('spec_md')
        texts[page] = text if isinstance(text, str) else ''
        meta = {key: spec[key] for key in (
            'mode', 'surface_type', 'bg_hex', 'primary_layout_ref', 'mandatory_devices', 'hero_assets'
        ) if spec.get(key) is not None}
        chars = len(texts[page])
        flags = {'spec_chars': chars}
        if chars > _SPEC_OVER_BUDGET_CHARS:
            flags['spec_over_budget'] = True
        title = _excerpt(str(spec.get('title') or ''), min(120, card_budget // 4))
        prefix = f'## P{page:02d} {title}\n{json.dumps(flags)}\n'
        limit = min(380, card_budget - len(prefix.encode('utf-8')))
        cards[page] = prefix + _excerpt(json.dumps(meta, ensure_ascii=False), limit)
    if default_budget:
        overhead = len('\n\n'.join([*parts, *cards.values()]).encode('utf-8'))
        remaining = max(0, min(remaining, _PROMPT_TARGET - overhead - len(cards) * (len(marker.encode('utf-8')) + 1)))
    # Give short pages their full excerpt budget before dividing the rest.
    excerpts = {}
    sizes = {page: len(text.encode('utf-8')) if default_budget else len(text) for page, text in texts.items()}
    for count, page in zip(range(len(texts), 0, -1), sorted(texts, key=sizes.get)):
        limit = min(sizes[page], remaining // count)
        if default_budget:
            limit = min(limit, 1200)
        remaining -= limit
        excerpt = _excerpt(texts[page], limit) if default_budget else texts[page][:limit]
        excerpts[page] = excerpt + (marker if sizes[page] > limit else '')
    parts.extend(cards[page] + '\n' + excerpts[page] for page in cards)
    return '\n\n'.join(parts)


def _gate_slot(cfg):
    if (cfg.get('model_slots') or {}).get('director_gate') and claude_vision.available(cfg, 'director_gate'):
        return 'director_gate'
    if claude_vision.available(cfg, 'advisor'):
        return 'advisor'
    return 'director'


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
        if ask_fn is None:
            slot = _gate_slot(cfg)
            if slot == 'director' and not claude_vision.available(cfg, slot):
                raise claude_vision.ClaudeUnavailable('Director gate slot unavailable')
        spec_budget = _spec_budget(cfg.get('wave_director_gate_spec_budget', _SPEC_BUDGET), minimum=4000)
        prompt = _prompt(pages, director_brief, spec_budget=spec_budget)
        with TemporaryDirectory(prefix='rickppt-director-gate-') as temporary:
            sheet_paths = _contact_sheets(job, pages, Path(temporary))
            if ask_fn is None:
                answer = claude_vision.ask(cfg, prompt, sheet_paths, GATE_SCHEMA, timeout=timeout_seconds,
                                           slot=slot, trajectory=trajectory, stage='director_gate')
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
