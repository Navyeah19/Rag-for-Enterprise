import { useEffect, useState } from 'react';
import { useReducedMotion } from 'framer-motion';

const parseNumericValue = (value) => {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return { target: value, prefix: '', suffix: '', decimals: 0 };
  }

  const match = String(value ?? '').trim().match(/^([^\d-]*)(-?\d[\d,]*(?:\.\d+)?)(.*)$/);
  if (!match) return null;

  const decimals = match[2].split('.')[1]?.length || 0;
  const target = Number(match[2].replaceAll(',', ''));
  return Number.isFinite(target)
    ? { target, prefix: match[1], suffix: match[3], decimals }
    : null;
};

const CountUp = ({ value, duration = 720, className = '' }) => {
  const reduceMotion = useReducedMotion();
  const parsed = parseNumericValue(value);
  const [display, setDisplay] = useState(value ?? '—');

  useEffect(() => {
    if (!parsed || reduceMotion || typeof window.requestAnimationFrame !== 'function') {
      setDisplay(value ?? '—');
      return undefined;
    }

    let frameId;
    const startTime = performance.now();
    const tick = (now) => {
      const progress = Math.min(1, (now - startTime) / duration);
      const eased = 1 - (1 - progress) ** 3;
      const current = parsed.target * eased;
      const formatted = current.toLocaleString(undefined, {
        minimumFractionDigits: parsed.decimals,
        maximumFractionDigits: parsed.decimals,
      });
      setDisplay(`${parsed.prefix}${formatted}${parsed.suffix}`);
      if (progress < 1) frameId = window.requestAnimationFrame(tick);
    };

    frameId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(frameId);
  }, [duration, parsed?.decimals, parsed?.prefix, parsed?.suffix, parsed?.target, reduceMotion, value]);

  return <span className={className}>{display}</span>;
};

export default CountUp;
