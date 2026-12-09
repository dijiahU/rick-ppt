// Reference USD/RMB cost estimation for admin visibility only (never billing).
// Public standard API token rates (2026-12) and editable subscription amortization
// assumptions (ChatGPT Pro $200/mo, Google AI Ultra 5x $100/mo).

export type UsageSource = 'api' | 'codex' | 'agy';

export type UsageGroup = {
  source: UsageSource;
  provider: string;
  model: string;
  stage: string;
  calls: number;
  reportedCalls: number;
  unpricedCalls: number;
  unpricedReportedCalls?: number | null;
  unpricedInputTokens?: number | null;
  unpricedCachedInputTokens?: number | null;
  unpricedCacheWriteTokens?: number | null;
  unpricedOutputTokens?: number | null;
  inputTokens: number | null;
  cachedInputTokens: number | null;
  cacheWriteTokens: number | null;
  outputTokens: number | null;
  reasoningTokens: number | null;
  totalTokens: number | null;
  costMicrousd: number | null;
};

export type ModelRate = {
  label: string;
  family: 'gpt' | 'gemini' | 'other';
  inputUsdPerMillion: number;
  cachedInputUsdPerMillion: number;
  cacheWriteUsdPerMillion: number;
  outputUsdPerMillion: number;
};

export type CostEstimatorConfig = {
  usdToCny: number;
  gptSubUsdPerMonth: number;
  gptSubMonthlyApiEquivUsd: number;
  geminiSubUsdPerMonth: number;
  geminiSubMonthlyApiEquivUsd: number;
};

export const DEFAULT_COST_CONFIG: CostEstimatorConfig = {
  usdToCny: 6.68,
  gptSubUsdPerMonth: 200,
  gptSubMonthlyApiEquivUsd: 2800,
  geminiSubUsdPerMonth: 100,
  geminiSubMonthlyApiEquivUsd: 2000,
};

const GEMINI_RATE_RULES: Array<{ test: RegExp; rate: ModelRate }> = [
  {
    test: /(?:^|[-_/.])neon(?:$|[-_/.])/i,
    rate: {
      label: 'Gemini 4 Neon ($3 / $0.15 / $15)',
      family: 'gemini',
      inputUsdPerMillion: 3,
      cachedInputUsdPerMillion: 0.15,
      cacheWriteUsdPerMillion: 3,
      outputUsdPerMillion: 15,
    },
  },
  {
    test: /(?:^|[-_/.])flash(?:$|[-_/.])/i,
    rate: {
      label: 'Gemini Flash ($0.50 / $0.05 / $3)',
      family: 'gemini',
      inputUsdPerMillion: 0.5,
      cachedInputUsdPerMillion: 0.05,
      cacheWriteUsdPerMillion: 0.5,
      outputUsdPerMillion: 3,
    },
  },
  {
    test: /(?:^|[-_/.])(?:gemini|carbon|argon)(?:$|[-_/.])/i,
    rate: {
      label: 'Gemini Pro/Carbon ($4 / $0.20 / $20)',
      family: 'gemini',
      inputUsdPerMillion: 4,
      cachedInputUsdPerMillion: 0.2,
      cacheWriteUsdPerMillion: 4,
      outputUsdPerMillion: 20,
    },
  },
];

const GPT_RATE_RULES: Array<{ test: RegExp; rate: ModelRate }> = [
  {
    test: /(?:^|[-_/.])astra(?:$|[-_/.])/i,
    rate: {
      label: 'GPT-6.2 Astra ($10 / $1 / $40)',
      family: 'gpt',
      inputUsdPerMillion: 10,
      cachedInputUsdPerMillion: 1,
      cacheWriteUsdPerMillion: 10,
      outputUsdPerMillion: 40,
    },
  },
  {
    test: /(?:^|[-_/.])(?:luna|mini|nano)(?:$|[-_/.])/i,
    rate: {
      label: 'GPT-6 Luna ($0.10 / $0.01 / $0.50)',
      family: 'gpt',
      inputUsdPerMillion: 0.1,
      cachedInputUsdPerMillion: 0.01,
      cacheWriteUsdPerMillion: 0.1,
      outputUsdPerMillion: 0.5,
    },
  },
  {
    test: /(?:^|[-_/.])(?:sol|gpt|codex|openai)(?:$|[-_/.])|^gpt-[0-9]/i,
    rate: {
      label: 'GPT-6.2 Sol ($2 / $0.10 / $10)',
      family: 'gpt',
      inputUsdPerMillion: 2,
      cachedInputUsdPerMillion: 0.1,
      cacheWriteUsdPerMillion: 2,
      outputUsdPerMillion: 10,
    },
  },
];

const GPT_FAMILY_HINT = /(?:^|[-_/.])(?:gpt|codex|openai|o1|o3|o4)(?:$|[-_/.])|^gpt-[0-9]/i;
const GEMINI_FAMILY_HINT = /(?:^|[-_/.])(?:gemini|google|vertex)(?:$|[-_/.])/i;

function boundedPositive(value: unknown, fallback: number, min: number, max: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return fallback;
  return Math.min(max, Math.max(min, value));
}

function safeMultiply(a: number, b: number): number {
  if (a === 0 || b === 0) return 0;
  const prod = a * b;
  return Number.isFinite(prod) ? prod : 0;
}

function safeDivide(a: number, b: number): number {
  if (a === 0 || !Number.isFinite(b) || b <= 0) return 0;
  const quot = a / b;
  return Number.isFinite(quot) ? quot : 0;
}

export function sanitizeCostConfig(raw: Partial<CostEstimatorConfig> | null | undefined): CostEstimatorConfig {
  return {
    usdToCny: boundedPositive(raw?.usdToCny, DEFAULT_COST_CONFIG.usdToCny, 0.01, 1_000),
    gptSubUsdPerMonth: boundedPositive(raw?.gptSubUsdPerMonth, DEFAULT_COST_CONFIG.gptSubUsdPerMonth, 0.01, 1_000_000),
    gptSubMonthlyApiEquivUsd: boundedPositive(raw?.gptSubMonthlyApiEquivUsd, DEFAULT_COST_CONFIG.gptSubMonthlyApiEquivUsd, 0.01, 1_000_000_000),
    geminiSubUsdPerMonth: boundedPositive(raw?.geminiSubUsdPerMonth, DEFAULT_COST_CONFIG.geminiSubUsdPerMonth, 0.01, 1_000_000),
    geminiSubMonthlyApiEquivUsd: boundedPositive(raw?.geminiSubMonthlyApiEquivUsd, DEFAULT_COST_CONFIG.geminiSubMonthlyApiEquivUsd, 0.01, 1_000_000_000),
  };
}

export function resolveModelRate(model: string, source: UsageSource): { rate: ModelRate; matched: boolean } {
  const name = model || '';
  if (source === 'codex' || (GPT_FAMILY_HINT.test(name) && !GEMINI_FAMILY_HINT.test(name))) {
    for (const entry of GPT_RATE_RULES) {
      if (entry.test.test(name)) return { rate: entry.rate, matched: true };
    }
    return { rate: GPT_RATE_RULES[2].rate, matched: false };
  }
  if (source === 'agy' || GEMINI_FAMILY_HINT.test(name)) {
    for (const entry of GEMINI_RATE_RULES) {
      if (entry.test.test(name)) return { rate: entry.rate, matched: true };
    }
    return { rate: GEMINI_RATE_RULES[0].rate, matched: false };
  }
  for (const entry of GPT_RATE_RULES) {
    if (entry.test.test(name)) return { rate: entry.rate, matched: true };
  }
  return {
    rate: {
      label: 'Unmatched third-party API model',
      family: 'other',
      inputUsdPerMillion: 0,
      cachedInputUsdPerMillion: 0,
      cacheWriteUsdPerMillion: 0,
      outputUsdPerMillion: 0,
    },
    matched: false,
  };
}

function estimateTokensUsd(
  inputTokens: number,
  cachedInputTokens: number,
  cacheWriteTokens: number,
  outputTokens: number,
  rate: ModelRate,
): number {
  const cached = Math.max(0, cachedInputTokens);
  const written = Math.max(0, cacheWriteTokens);
  const uncached = Math.max(0, inputTokens - cached - written);
  return (
    (uncached * rate.inputUsdPerMillion +
      cached * rate.cachedInputUsdPerMillion +
      written * rate.cacheWriteUsdPerMillion +
      Math.max(0, outputTokens) * rate.outputUsdPerMillion) /
    1_000_000
  );
}

export type GroupEstimate = {
  apiUsd: number | null;
  apiCny: number | null;
  subUsd: number | null;
  subCny: number | null;
  subQuotaPct: number | null;
  family: 'gpt' | 'gemini' | 'other';
  rateLabel: string;
  rateMatched: boolean;
  fromConfiguredRate: boolean;
};

export function estimateGroupCost(group: UsageGroup, configInput?: Partial<CostEstimatorConfig>): GroupEstimate {
  const cfg = sanitizeCostConfig(configInput);
  const { rate, matched } = resolveModelRate(group.model, group.source);
  const family: 'gpt' | 'gemini' | 'other' =
    group.source === 'agy' ? 'gemini' : group.source === 'codex' ? 'gpt' : rate.family;

  let apiUsd: number | null = null;
  let fromConfiguredRate = false;
  if (group.source === 'api' && group.costMicrousd !== null) {
    // Always preserve frozen configured-rate billed cost for priced receipts;
    // never re-estimate already-billed calls when an unavailable/unpriced call joins the group.
    const billedUsd = group.costMicrousd / 1_000_000;
    const unpricedReported = group.unpricedReportedCalls ?? 0;
    if (matched && unpricedReported > 0 && group.unpricedInputTokens != null && group.unpricedOutputTokens != null) {
      apiUsd =
        billedUsd +
        estimateTokensUsd(
          group.unpricedInputTokens,
          group.unpricedCachedInputTokens ?? 0,
          group.unpricedCacheWriteTokens ?? 0,
          group.unpricedOutputTokens,
          rate,
        );
      fromConfiguredRate = false;
    } else {
      apiUsd = billedUsd;
      fromConfiguredRate = true;
    }
  } else if (
    (group.source !== 'api' || matched) &&
    group.reportedCalls > 0 &&
    group.inputTokens !== null &&
    group.outputTokens !== null
  ) {
    apiUsd = estimateTokensUsd(
      group.inputTokens,
      group.cachedInputTokens ?? 0,
      group.cacheWriteTokens ?? 0,
      group.outputTokens,
      rate,
    );
  }

  let subUsd: number | null = null;
  let subQuotaPct: number | null = null;
  if (apiUsd !== null) {
    if (group.source === 'codex') {
      subQuotaPct = safeMultiply(safeDivide(apiUsd, cfg.gptSubMonthlyApiEquivUsd), 100);
      subUsd = safeMultiply(safeDivide(apiUsd, cfg.gptSubMonthlyApiEquivUsd), cfg.gptSubUsdPerMonth);
    } else if (group.source === 'agy') {
      subQuotaPct = safeMultiply(safeDivide(apiUsd, cfg.geminiSubMonthlyApiEquivUsd), 100);
      subUsd = safeMultiply(safeDivide(apiUsd, cfg.geminiSubMonthlyApiEquivUsd), cfg.geminiSubUsdPerMonth);
    }
  }

  return {
    apiUsd,
    apiCny: apiUsd === null ? null : safeMultiply(apiUsd, cfg.usdToCny),
    subUsd,
    subCny: subUsd === null ? null : safeMultiply(subUsd, cfg.usdToCny),
    subQuotaPct,
    family,
    rateLabel: rate.label,
    rateMatched: matched,
    fromConfiguredRate,
  };
}

export type BucketSummary = {
  calls: number;
  reportedCalls: number;
  inputTokens: number;
  cachedInputTokens: number;
  cacheWriteTokens: number;
  uncachedInputTokens: number;
  outputTokens: number;
  reasoningTokens: number;
  totalTokens: number;
  apiUsd: number;
  apiCny: number;
  subUsd: number;
  subCny: number;
  subQuotaPct: number;
};

function emptyBucket(): BucketSummary {
  return {
    calls: 0,
    reportedCalls: 0,
    inputTokens: 0,
    cachedInputTokens: 0,
    cacheWriteTokens: 0,
    uncachedInputTokens: 0,
    outputTokens: 0,
    reasoningTokens: 0,
    totalTokens: 0,
    apiUsd: 0,
    apiCny: 0,
    subUsd: 0,
    subCny: 0,
    subQuotaPct: 0,
  };
}

export function summarizeUsageCosts(groups: UsageGroup[], configInput?: Partial<CostEstimatorConfig>) {
  const cfg = sanitizeCostConfig(configInput);
  const buckets = {
    api: emptyBucket(),
    codex: emptyBucket(),
    agy: emptyBucket(),
    all: emptyBucket(),
  };

  for (const g of groups) {
    const est = estimateGroupCost(g, cfg);
    const targets = [buckets[g.source], buckets.all];
    const inp = g.inputTokens ?? 0;
    const cached = g.cachedInputTokens ?? 0;
    const written = g.cacheWriteTokens ?? 0;
    const uncached = Math.max(0, inp - cached - written);
    const out = g.outputTokens ?? 0;
    const reas = g.reasoningTokens ?? 0;
    const tot = g.totalTokens ?? 0;
    for (const b of targets) {
      b.calls += g.calls;
      b.reportedCalls += g.reportedCalls;
      b.inputTokens += inp;
      b.cachedInputTokens += cached;
      b.cacheWriteTokens += written;
      b.uncachedInputTokens += uncached;
      b.outputTokens += out;
      b.reasoningTokens += reas;
      b.totalTokens += tot;
      if (est.apiUsd !== null) {
        b.apiUsd += est.apiUsd;
        b.apiCny += est.apiCny ?? 0;
      }
      if (est.subUsd !== null) {
        b.subUsd += est.subUsd;
        b.subCny += est.subCny ?? 0;
      }
    }
  }
  buckets.codex.subQuotaPct = safeMultiply(safeDivide(buckets.codex.apiUsd, cfg.gptSubMonthlyApiEquivUsd), 100);
  buckets.agy.subQuotaPct = safeMultiply(safeDivide(buckets.agy.apiUsd, cfg.geminiSubMonthlyApiEquivUsd), 100);
  // Total effective cost combining subscription-amortized local usage + API direct cost.
  const combinedSubPlusApiUsd = buckets.codex.subUsd + buckets.agy.subUsd + buckets.api.apiUsd;
  const combinedSubPlusApiCny = safeMultiply(combinedSubPlusApiUsd, cfg.usdToCny);
  return { config: cfg, buckets, combinedSubPlusApiUsd, combinedSubPlusApiCny };
}
