import { useCallback, useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import { Check, Cpu, RefreshCw } from 'lucide-react';
import { adminModelUsage, adminSetActiveModel, adminSetModelLimit } from '../services/api';

const number = (value) => new Intl.NumberFormat().format(Number(value) || 0);
const modelKey = (item) => `${(item.provider || '').toLowerCase()}:${item.model || ''}`;

const PROVIDER_LABELS = {
  groq: 'Groq',
  gemini: 'Gemini',
  ollama: 'Ollama',
};

const formatProvider = (provider) => {
  const key = (provider || '').trim().toLowerCase();
  return PROVIDER_LABELS[key] || (provider ? provider.charAt(0).toUpperCase() + provider.slice(1) : 'Model');
};

const formatPercent = (value) => {
  const rounded = Math.round(Number(value) * 10) / 10;
  return Number.isInteger(rounded) ? `${rounded}%` : `${rounded.toFixed(1)}%`;
};

const ModelUsageTab = () => {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [switchingKey, setSwitchingKey] = useState('');
  const [savingLimitKey, setSavingLimitKey] = useState('');
  const [draftLimits, setDraftLimits] = useState({});

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const result = await adminModelUsage();
      setData(result);
    } catch (error) {
      toast.error(`Could not load model usage: ${error.message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const models = useMemo(() => {
    const map = new Map();
    const todayMap = new Map((data?.today || []).map((row) => [modelKey(row), row]));
    const allTimeMap = new Map((data?.all_time || []).map((row) => [modelKey(row), row]));
    const configuredSet = new Set((data?.available_models || []).map((item) => modelKey(item)));
    const dailyLimits = data?.daily_limits || {};
    const defaultLimits = data?.default_limits || { groq: 1000, gemini: 1500, ollama: 500 };

    const addEntry = (item) => {
      const key = modelKey(item);
      if (!item?.provider || !item?.model || map.has(key)) return;
      const todayRow = todayMap.get(key) || {};
      const allTimeRow = allTimeMap.get(key) || {};
      const providerKey = item.provider.trim().toLowerCase();
      const limit = Number(dailyLimits[key] ?? defaultLimits[providerKey] ?? 1000);
      const usedToday = Number(todayRow.requests || 0);
      const usedPct = limit > 0 ? Math.min(100, (usedToday / limit) * 100) : 0;
      const remainingPct = Math.max(0, 100 - usedPct);
      const remainingCount = Math.max(0, limit - usedToday);

      map.set(key, {
        key,
        provider: item.provider,
        providerLabel: formatProvider(item.provider),
        model: item.model,
        isConfigurable: configuredSet.has(key),
        isActive:
          data?.active_model?.provider?.toLowerCase() === providerKey &&
          data?.active_model?.model === item.model,
        dailyLimit: limit,
        usedToday,
        successfulToday: Number(todayRow.successful_requests || 0),
        inputTokensToday: Number(todayRow.input_tokens || 0),
        outputTokensToday: Number(todayRow.output_tokens || 0),
        usedPct,
        remainingPct,
        remainingCount,
        allTimeRequests: Number(allTimeRow.requests || 0),
        allTimeSuccessful: Number(allTimeRow.successful_requests || 0),
        allTimeTokens: Number(allTimeRow.input_tokens || 0) + Number(allTimeRow.output_tokens || 0),
        tokenSource: allTimeRow.estimated_token_requests ? 'Estimated' : 'Provider-reported',
      });
    };

    if (data?.active_model) addEntry(data.active_model);
    (data?.available_models || []).forEach(addEntry);
    (data?.today || []).forEach(addEntry);
    (data?.all_time || []).forEach(addEntry);

    return Array.from(map.values());
  }, [data]);

  const summary = useMemo(() => {
    const usedToday = models.reduce((sum, m) => sum + m.usedToday, 0);
    const totalLimit = models.reduce((sum, m) => sum + m.dailyLimit, 0);
    const tokensToday = models.reduce((sum, m) => sum + m.inputTokensToday + m.outputTokensToday, 0);
    const usedPct = totalLimit > 0 ? Math.min(100, (usedToday / totalLimit) * 100) : 0;
    return {
      usedToday,
      totalLimit,
      tokensToday,
      usedPct,
      remainingPct: Math.max(0, 100 - usedPct),
    };
  }, [models]);

  const handleActivate = async (entry) => {
    if (entry.isActive || !entry.isConfigurable || switchingKey) return;
    setSwitchingKey(entry.key);
    try {
      await adminSetActiveModel({ provider: entry.provider, model: entry.model });
      toast.success(`Switched to ${entry.providerLabel} · ${entry.model}`);
      await refresh();
    } catch (error) {
      toast.error(`Model switch failed: ${error.message}`);
    } finally {
      setSwitchingKey('');
    }
  };

  const handleLimitCommit = async (entry, nextLimit) => {
    const numericLimit = Number(nextLimit);
    if (!Number.isFinite(numericLimit) || numericLimit === entry.dailyLimit) return;
    setSavingLimitKey(entry.key);
    try {
      await adminSetModelLimit({
        provider: entry.provider,
        model: entry.model,
        daily_limit: numericLimit,
      });
      setDraftLimits((prev) => {
        const copy = { ...prev };
        delete copy[entry.key];
        return copy;
      });
      toast.success(`${entry.providerLabel} daily limit set to ${number(numericLimit)} requests`);
      await refresh();
    } catch (error) {
      toast.error(`Could not update limit: ${error.message}`);
    } finally {
      setSavingLimitKey('');
    }
  };

  return (
    <div className="w-full max-w-6xl mx-auto pb-14 space-y-10">
      {/* Clean header — no surrounding box */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-border/20 pb-6">
        <div>
          <p className="micro-label mb-2">Enterprise · Model Control</p>
          <h2 className="text-[1.75rem] sm:text-[2rem] font-semibold tracking-tight text-white flex items-center gap-3">
            <Cpu className="w-7 h-7 text-glow shrink-0" />
            Models &amp; usage
          </h2>
          <p className="text-[0.9375rem] sm:text-base text-secondary-text mt-2 max-w-2xl leading-relaxed">
            Track how much capacity each LLM has used today, how much percentage remains available, and adjust each model&apos;s daily request limit with its slider.
          </p>
        </div>

        <button
          type="button"
          onClick={refresh}
          className="ghost-btn inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm font-medium self-start sm:self-auto shrink-0"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </header>

      {/* Flat inline metrics strip — no grid of boxes */}
      <section aria-label="Today usage summary" className="grid grid-cols-2 lg:grid-cols-4 gap-6 border-b border-border/15 pb-7">
        <div>
          <p className="text-[0.8125rem] uppercase tracking-[0.08em] text-muted">Active model</p>
          <p className="text-[1.125rem] font-semibold text-white mt-1 truncate">
            {data?.active_model ? `${formatProvider(data.active_model.provider)} · ${data.active_model.model}` : 'Loading…'}
          </p>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-[0.08em] text-muted">Used today</p>
          <p className="text-[1.5rem] font-semibold text-white tabular-nums mt-0.5">
            {loading ? '—' : formatPercent(summary.usedPct)}
          </p>
          <p className="text-[0.8125rem] text-muted tabular-nums">
            {number(summary.usedToday)} of {number(summary.totalLimit)} requests
          </p>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-[0.08em] text-muted">Available to use</p>
          <p className="text-[1.5rem] font-semibold text-success tabular-nums mt-0.5">
            {loading ? '—' : formatPercent(summary.remainingPct)}
          </p>
          <p className="text-[0.8125rem] text-muted tabular-nums">
            {number(Math.max(0, summary.totalLimit - summary.usedToday))} requests remaining
          </p>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-[0.08em] text-muted">Tokens today</p>
          <p className="text-[1.5rem] font-semibold text-white tabular-nums mt-0.5">
            {loading ? '—' : number(summary.tokensToday)}
          </p>
          <p className="text-[0.8125rem] text-muted">Input + output tokens</p>
        </div>
      </section>

      {/* Per-LLM usage & slider bars — clean flat rows separated by hairlines */}
      <section aria-label="Per-model usage and quota sliders" className="space-y-2">
        <div className="flex flex-wrap items-baseline justify-between gap-2 pb-3 border-b border-border/15">
          <h3 className="text-[1.25rem] font-semibold text-white">LLM Capacity &amp; Usage</h3>
          <span className="text-[0.8125rem] text-muted">
            Tracked since {data?.tracking_started_at ? new Date(data.tracking_started_at).toLocaleDateString() : 'first request'}
          </span>
        </div>

        {loading && models.length === 0 ? (
          <div className="py-10 text-sm text-muted">Loading model usage…</div>
        ) : models.length === 0 ? (
          <div className="py-10 text-sm text-muted">
            No models configured or observed yet.
          </div>
        ) : (
          <div className="divide-y divide-border/15">
            {models.map((entry) => {
              const effectiveLimit = draftLimits[entry.key] ?? entry.dailyLimit;
              const liveUsedPct = effectiveLimit > 0 ? Math.min(100, (entry.usedToday / effectiveLimit) * 100) : 0;
              const liveRemainingPct = Math.max(0, 100 - liveUsedPct);
              const liveRemainingCount = Math.max(0, effectiveLimit - entry.usedToday);
              const barColor =
                liveUsedPct >= 90
                  ? 'bg-error'
                  : liveUsedPct >= 75
                    ? 'bg-warning'
                    : 'bg-white';

              return (
                <div key={entry.key} className="py-6 space-y-4">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2.5 min-w-0">
                      <span className="text-[1.0625rem] font-semibold text-white">
                        {entry.providerLabel}
                      </span>
                      <span className="text-muted">/</span>
                      <span className="text-[1rem] text-secondary-text break-all">{entry.model}</span>
                      {entry.isActive && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-success/15 px-2.5 py-0.5 text-[0.8125rem] font-medium text-success">
                          <Check className="w-3.5 h-3.5" />
                          Active
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-4 shrink-0">
                      <div className="text-right tabular-nums">
                        <span className="text-[1rem] font-semibold text-white">
                          {formatPercent(liveUsedPct)} used
                        </span>
                        <span className="text-muted mx-2">·</span>
                        <span className="text-[1rem] font-semibold text-success">
                          {formatPercent(liveRemainingPct)} remaining
                        </span>
                      </div>

                      {entry.isConfigurable && !entry.isActive && (
                        <button
                          type="button"
                          onClick={() => handleActivate(entry)}
                          disabled={switchingKey === entry.key}
                          className="ghost-btn rounded-lg px-3.5 py-1.5 text-sm font-medium whitespace-nowrap disabled:opacity-50"
                        >
                          {switchingKey === entry.key ? 'Switching…' : 'Use model'}
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Used vs Remaining percentage bar */}
                  <div
                    className="h-2.5 w-full rounded-full bg-white/[0.08] overflow-hidden"
                    role="progressbar"
                    aria-label={`${entry.providerLabel} ${entry.model} usage`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Math.round(liveUsedPct)}
                  >
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${barColor}`}
                      style={{ width: `${liveUsedPct}%` }}
                    />
                  </div>

                  {/* Interactive daily quota slider + stats */}
                  <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pt-1">
                    <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[0.875rem] text-secondary-text tabular-nums">
                      <span>
                        Today: <strong className="text-white">{number(entry.usedToday)}</strong> / {number(effectiveLimit)} reqs
                      </span>
                      <span>
                        Left: <strong className="text-white">{number(liveRemainingCount)}</strong> reqs
                      </span>
                      <span>
                        Tokens today: <strong className="text-white">{number(entry.inputTokensToday + entry.outputTokensToday)}</strong>
                      </span>
                      <span className="text-muted">
                        All-time: {number(entry.allTimeRequests)} calls ({number(entry.allTimeTokens)} tokens · {entry.tokenSource})
                      </span>
                    </div>

                    <div className="flex items-center gap-3 min-w-[260px] sm:min-w-[320px]">
                      <label
                        htmlFor={`limit-slider-${entry.key}`}
                        className="text-[0.8125rem] text-muted whitespace-nowrap"
                      >
                        Daily limit
                      </label>
                      <input
                        id={`limit-slider-${entry.key}`}
                        type="range"
                        min={50}
                        max={5000}
                        step={50}
                        value={effectiveLimit}
                        disabled={savingLimitKey === entry.key}
                        onChange={(e) =>
                          setDraftLimits((prev) => ({
                            ...prev,
                            [entry.key]: Number(e.target.value),
                          }))
                        }
                        onMouseUp={(e) => handleLimitCommit(entry, e.currentTarget.value)}
                        onTouchEnd={(e) => handleLimitCommit(entry, e.currentTarget.value)}
                        onKeyUp={(e) => handleLimitCommit(entry, e.currentTarget.value)}
                        className="flex-1 accent-white cursor-pointer"
                      />
                      <span className="text-sm font-medium text-white tabular-nums w-16 text-right">
                        {number(effectiveLimit)}
                      </span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <p className="text-[0.8125rem] text-muted pt-4 leading-relaxed">
          Used and remaining percentages are calculated from today&apos;s locally tracked requests against each model&apos;s daily limit slider.
        </p>
      </section>
    </div>
  );
};

export default ModelUsageTab;
