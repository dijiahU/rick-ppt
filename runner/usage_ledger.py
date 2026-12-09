"""Private, durable usage receipts. Never inferred from text or exposed to a task.

API receipts are counted once per upstream response. Codex and Gemini turn
receipts are separate non-API series. Prices are optional host-owned contract rates, frozen
with each receipt; absence of a price/receipt is never represented as zero cost.
"""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlsplit

_LOG = logging.getLogger(__name__)
AGY_USAGE_FIELDS = ('input_tokens', 'output_tokens', 'cache_read_tokens',
                    'cache_creation_tokens', 'thinking_tokens', 'total_tokens')


def marker(value, limit=200):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,'+str(limit)+'}', value) else None


def count(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def normalize_usage(usage, *, exclusive_input=False):
    if not isinstance(usage, dict) or not usage:
        return None
    if exclusive_input or 'cache_read_tokens' in usage or 'thinking_tokens' in usage:
        if not usage.keys() & {'input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_creation_tokens',
                               'thinking_tokens', 'cached_input_tokens', 'cache_write_tokens', 'reasoning_output_tokens'}:
            return None
        cached = count(usage.get('cache_read_tokens', usage.get('cached_input_tokens', 0)))
        written = count(usage.get('cache_creation_tokens', usage.get('cache_write_tokens', 0)))
        fresh = count(usage.get('input_tokens', 0))
        out = count(usage.get('output_tokens', 0))
        reasoning = count(usage.get('thinking_tokens', usage.get('reasoning_output_tokens', 0)))
        if None in (fresh, cached, written, out, reasoning):
            return None
        inp = fresh + cached + written
        out = max(out, reasoning)
        return dict(inputTokens=inp, outputTokens=out, cachedInputTokens=cached,
                    cacheWriteTokens=written, reasoningTokens=reasoning, totalTokens=inp+out)
    inp = count(usage.get('input_tokens', usage.get('prompt_tokens')))
    out = count(usage.get('output_tokens', usage.get('completion_tokens')))
    details = usage.get('input_tokens_details', usage.get('prompt_tokens_details')) or {}
    output_details = usage.get('output_tokens_details', usage.get('completion_tokens_details')) or {}
    if not isinstance(details, dict) or not isinstance(output_details, dict):
        return None
    cached = count(usage.get('cached_input_tokens', details.get('cached_tokens', 0)))
    written = count(details.get('cache_write_tokens', 0))
    reasoning = count(usage.get('reasoning_output_tokens', output_details.get('reasoning_tokens', 0)))
    # Native Anthropic input_tokens excludes cache reads/writes, unlike OpenAI.
    if 'cache_read_input_tokens' in usage or 'cache_creation_input_tokens' in usage:
        cached = count(usage.get('cache_read_input_tokens', 0))
        written = count(usage.get('cache_creation_input_tokens', 0))
        if inp is not None and cached is not None and written is not None:
            inp += cached + written
    if any(x is None for x in (inp, out, cached, written, reasoning)) or cached+written > inp or reasoning > out:
        return None
    return dict(inputTokens=inp, outputTokens=out, cachedInputTokens=cached,
                cacheWriteTokens=written, reasoningTokens=reasoning, totalTokens=inp+out)


def price_usage(usage, provider, model, tier, prices):
    if usage is None:
        return None
    for rate in prices.get('rates', []):
        if not isinstance(rate, dict):
            continue
        if (rate.get('provider'), rate.get('model'), rate.get('serviceTier', 'default')) != (provider, model, tier):
            continue
        try:
            fields = ('inputUsdPerMillion', 'cachedInputUsdPerMillion', 'cacheWriteUsdPerMillion', 'outputUsdPerMillion')
            values = [Decimal(str(rate[k])) for k in fields]
            if any(not v.is_finite() or v < 0 or v > 1000000 for v in values):
                return None
            units = (usage['inputTokens']-usage['cachedInputTokens']-usage['cacheWriteTokens'],
                     usage['cachedInputTokens'], usage['cacheWriteTokens'], usage['outputTokens'])
            # USD per million tokens * tokens = micro-USD. Reasoning is already
            # included in output, and cached tokens are already included in input.
            amount = int(sum(v*n for v, n in zip(values, units)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            if not marker(prices.get('version')) or amount > 10**15:
                return None
            return {'costMicrousd': amount, 'priceVersion': prices['version'],
                    'priceSnapshot': {k: format(v, 'f') for k, v in zip(fields, values)}}
        except (KeyError, TypeError, ValueError, InvalidOperation):
            return None
    return None


class UsageLedger:
    def __init__(self, cfg, task, send):
        self.cfg, self.task, self.send = cfg, task, send
        self.root = Path(cfg.get('state_directory', Path(__file__).parent/'state'))/task['id']/'usage'
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.send_locks = {source: threading.Lock() for source in ('api', 'codex', 'agy')}
        self.records, self.pending = {}, {}
        self.prices = {}
        path = cfg.get('usage_pricing_file')
        if path:
            self.prices = json.loads(Path(path).read_text())
            if not isinstance(self.prices, dict) or not isinstance(self.prices.get('rates', []), list):
                raise ValueError('Invalid host usage price configuration')
        for file in self.root.glob('*.json'):
            row = json.loads(file.read_text())
            self.records[row['id']] = row
            self.pending[row['id']] = row
        self.attempt = hashlib.sha256(task['lease'].encode()).hexdigest()[:16]
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True, name='pptx-usage-upload')
        self.thread.start()

    def _save(self, row):
        with self.lock:
            previous = self.records.get(row['id'])
            if previous:
                if previous['source'] == 'api':
                    return  # Immutable upstream receipt, including its rate snapshot.
                row['attempt'], row['stage'] = previous['attempt'], previous['stage']
                if row['source'] == 'agy':
                    row['model'] = previous['model']
                    if row['rawUsage'] is None:
                        row['rawUsage'] = previous.get('rawUsage')
                if previous['usageStatus'] == 'reported':
                    for key in ('inputTokens','outputTokens','cachedInputTokens','cacheWriteTokens','reasoningTokens'):
                        row[key] = max(previous[key], row[key] or 0)
                    if row['source'] == 'agy':
                        row['inputTokens'] = max(row['inputTokens'], row['cachedInputTokens'] + row['cacheWriteTokens'])
                    row['totalTokens'] = row['inputTokens']+row['outputTokens']
                    row['usageStatus'] = 'reported'
                if previous.get('outcome') == 'completed':
                    row['outcome'] = 'completed'
                if all(row.get(k) == v for k, v in previous.items() if k not in ('version', 'at')):
                    return
                row['at'] = previous['at']
            row['version'] = previous['version']+1 if previous else 1
            temporary = self.root/('.pending-'+uuid.uuid4().hex)
            with os.fdopen(os.open(temporary, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600), 'w') as stream:
                json.dump(row, stream, ensure_ascii=False, separators=(',', ':'))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.root/(row['id']+'.json'))
            self.records[row['id']] = row
            self.pending[row['id']] = row

    def _base(self, identity, stage, source, provider, model, protocol, usage):
        row = dict(id=hashlib.sha256(identity.encode()).hexdigest(), attempt=self.attempt,
                   stage=marker(stage, 100) or 'unknown', source=source,
                   provider=marker(provider, 253) or 'unknown', model=marker(model) or 'unknown',
                   protocol=protocol, usageStatus='reported' if usage else 'unavailable',
                   at=int(time.time()*1000), version=1, costMicrousd=None,
                   costSource='unpriced' if source == 'api' else 'not_api', priceVersion=None,
                   priceSnapshot=None, serviceTier='default')
        row.update(usage or dict.fromkeys(('inputTokens', 'outputTokens', 'cachedInputTokens',
                                         'cacheWriteTokens', 'reasoningTokens', 'totalTokens')))
        return row

    def api_sink(self, stage, profile):
        provider = urlsplit(profile['base_url']).netloc
        # Origin/path hash separates different accounts/routes on the same host
        # without retaining keys, URLs or account identities in the receipt.
        route = hashlib.sha256((profile['base_url']+'\0'+profile['api_key']).encode()).hexdigest()
        def observe(call):
            if call.get('cache_hit'):
                return  # Adapter replay protection is not an upstream request.
            response_id = marker(call.get('response_id'))
            request_id = marker(call.get('request_id'))
            identity = 'api:'+route+':'+(response_id or request_id or uuid.uuid4().hex)
            usage = normalize_usage(call.get('usage'))
            model = call.get('response_model') or profile['model']
            row = self._base(identity, stage, 'api', provider, model, profile.get('wire_api', 'responses'), usage)
            outcome = call.get('response_status')
            if outcome not in ('completed','failed','incomplete'):
                outcome = 'completed' if call.get('finish_reason') in ('stop','tool_calls') else 'incomplete' if call.get('finish_reason') == 'length' else 'unknown'
            row.update(responseId=response_id, requestId=request_id, outcome=outcome)
            # The sink receives the proxy's allowlisted numerical usage only.
            # Preserve provider field names for later invoice reconciliation.
            row['rawUsage'] = call.get('usage') or None
            tier = call.get('actual_service_tier') or profile.get('service_tier', 'default')
            row['serviceTier'] = 'priority' if tier == 'fast' else tier
            priced = price_usage(usage, provider, model, row['serviceTier'], self.prices)
            if priced:
                row.update(priced, costSource='configured_rate')
            self._save(row)
        return observe

    def codex_sink(self, stage, model, service_tier=None):
        # The configured tier of this Codex session (task Fast choice or worker
        # default). app-server does not report a provider-confirmed tier.
        tier = service_tier if service_tier in ('auto', 'default', 'fast', 'priority') else 'default'
        def observe(event):
            thread, turn = marker(event.get('thread_id')), marker(event.get('turn_id'))
            if not thread or not turn:
                return
            usage = normalize_usage(event.get('usage'))
            identity = 'codex:'+thread+':'+turn
            row = self._base(identity, stage, 'codex', 'codex', model, 'codex', usage)
            row['outcome'] = event.get('status') if event.get('status') in ('completed','failed','interrupted') else 'unknown'
            row['serviceTier'] = tier
            self._save(row)
        return observe

    def record_agy(self, stage, model, usage, *, outcome='completed', identity=None, raw_usage=None):
        identity = 'agy:' + (uuid.uuid4().hex if identity is None or identity == '' else str(identity))
        row = self._base(identity, stage, 'agy', 'agy_cli', model, 'agy_cli',
                         normalize_usage(usage, exclusive_input=True))
        row['outcome'] = outcome if outcome in ('completed', 'failed', 'incomplete', 'interrupted', 'unknown') else 'unknown'
        raw = raw_usage if isinstance(raw_usage, dict) else {}
        row['rawUsage'] = {key: raw[key] for key in AGY_USAGE_FIELDS if count(raw.get(key)) is not None} or None
        self._save(row)

    def summary(self) -> dict:
        fields = {'input_tokens': 'inputTokens', 'cached_input_tokens': 'cachedInputTokens',
                  'output_tokens': 'outputTokens', 'reasoning_tokens': 'reasoningTokens', 'total_tokens': 'totalTokens'}
        counts = dict.fromkeys(('calls', 'reported_calls', 'uncached_input_tokens', *fields), 0)
        families = {'codex': 'gpt', 'agy': 'gemini', 'api': 'api'}
        totals = {family: dict(counts, unavailable_calls=0) for family in families.values()}
        totals['api']['cost_microusd'] = None
        groups = {}
        dimensions = ('source', 'provider', 'model', 'stage')
        with self.lock:
            for row in self.records.values():
                family = totals[families[row['source']]]
                key = tuple(row[field] for field in dimensions)
                group = groups.setdefault(key, {**dict(zip(dimensions, key)), **counts})
                family['calls'] += 1
                group['calls'] += 1
                if row['usageStatus'] != 'reported':
                    family['unavailable_calls'] += 1
                    continue
                values = {field: row[token] for field, token in fields.items()}
                values['uncached_input_tokens'] = max(0, row['inputTokens'] - row['cachedInputTokens'] - row['cacheWriteTokens'])
                for bucket in (family, group):
                    bucket['reported_calls'] += 1
                    for field, value in values.items():
                        bucket[field] += value
                if row['source'] == 'api' and row['costMicrousd'] is not None:
                    family['cost_microusd'] = (family['cost_microusd'] or 0) + row['costMicrousd']
        return {**totals, 'by_stage': [groups[key] for key in sorted(groups)]}

    def flush(self, *, blocking=False, timeout=None, sources=('api', 'codex', 'agy')):
        accepted = 0
        deadline = (time.monotonic() + timeout) if (blocking and timeout is not None) else None
        for source in sources:
            lock = self.send_locks[source]
            if blocking:
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        continue
                    acquired = lock.acquire(timeout=left)
                else:
                    acquired = lock.acquire()
            else:
                acquired = lock.acquire(blocking=False)
            if not acquired:
                continue
            try:
                with self.lock:
                    rows = [row for row in self.pending.values() if row['source'] == source][:25]
                if not rows:
                    continue
                try:
                    result = self.send(self.cfg, f'/api/worker/{self.task["id"]}/usage?action=usage',
                                       json.dumps({'version': 1, 'records': rows}).encode(), self.task['lease'])
                except Exception as error:
                    _LOG.debug('Usage upload for %s remains pending (%s)', source, type(error).__name__)
                    continue
                if not isinstance(result, dict) or result.get('ok') is not True:
                    _LOG.debug('Usage upload for %s was not accepted and remains pending', source)
                    continue
                with self.lock:
                    for row in rows:
                        if self.pending.get(row['id']) == row:
                            self.pending.pop(row['id'], None)
                            accepted += 1
            finally:
                lock.release()
        return accepted

    def _loop(self):
        while not self.stop.wait(5):
            try:
                self.flush()
            except Exception:
                pass  # Durable rows remain pending; telemetry never reruns a task.

    def close(self, timeout=5.0):
        self.stop.set()
        deadline = time.monotonic() + max(0.5, float(timeout))
        # Drain api & codex immediately using per-source locks so a slow/rejected agy upload never stalls them.
        try:
            for source_group in (('api', 'codex'), ('agy',)):
                for _ in range(8):
                    with self.lock:
                        has_pending = any(row['source'] in source_group for row in self.pending.values())
                    if not has_pending:
                        break
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    accepted = self.flush(blocking=True, timeout=left, sources=source_group)
                    if accepted <= 0:
                        break
        except Exception:
            print('Usage upload pending; private receipts retained for recovery.', flush=True)
        self.thread.join(timeout=max(0.05, min(1.0, deadline - time.monotonic())))
