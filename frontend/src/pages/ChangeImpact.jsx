import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import toast from 'react-hot-toast';
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  CircleDot,
  FileDiff,
  GitCompareArrows,
  HelpCircle,
  ListChecks,
  Scale,
  ShieldAlert,
} from 'lucide-react';
import Header from '../components/Header';
import CitationCard from '../components/CitationCard';
import { analyzeChangeImpact, compareChangeScenarios } from '../services/api';

const STATUS_STYLES = {
  confirmed: 'bg-success/15 text-success border-success/30',
  inferred: 'bg-glow/15 text-glow border-glow/30',
  hypothetical: 'bg-white/5 text-muted border-border',
};

const RISK_STYLES = {
  low: 'bg-success/15 text-success border-success/30',
  moderate: 'bg-glow/15 text-glow border-glow/30',
  high: 'bg-primary/20 text-primary border-primary/30',
  critical: 'bg-error/15 text-error border-error/30',
};

const statusBadge = (status) => (
  <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium capitalize border ${STATUS_STYLES[status] || STATUS_STYLES.hypothetical}`}>
    {status}
  </span>
);

const riskBadge = (level) => (
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize border ${RISK_STYLES[level] || RISK_STYLES.moderate}`}>
    {level}
  </span>
);

const SectionCard = ({ icon: Icon, title, children, accent = 'text-primary' }) => (
  <div className="glass-card p-5 rounded-2xl border border-border">
    <div className="flex items-center gap-2 mb-4">
      <Icon className={`w-4 h-4 ${accent}`} />
      <h3 className="text-sm font-semibold text-white">{title}</h3>
    </div>
    {children}
  </div>
);

const ExtractedElements = ({ extracted }) => {
  const groups = [
    { label: 'Changes', items: extracted?.changes, icon: FileDiff },
    { label: 'Assumptions', items: extracted?.assumptions, icon: HelpCircle },
    { label: 'Affected entities', items: extracted?.affected_entities, icon: CircleDot },
    { label: 'Constraints', items: extracted?.constraints, icon: Scale },
  ].filter((group) => group.items?.length);
  if (!groups.length) return null;
  return (
    <SectionCard icon={FileDiff} title="Extracted scenario elements" accent="text-glow">
      <div className="space-y-3">
        {groups.map(({ label, items, icon: Icon }) => (
          <div key={label}>
            <p className="text-[10px] uppercase tracking-widest text-muted mb-1.5 flex items-center gap-1.5">
              <Icon className="w-3 h-3" /> {label}
            </p>
            <ul className="space-y-1">
              {items.map((item, index) => (
                <li key={index} className="text-xs text-secondary-text leading-relaxed">
                  • {item}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </SectionCard>
  );
};

const ImpactTable = ({ impacts }) => {
  if (!impacts?.length) {
    return (
      <p className="text-xs text-muted">No impacts were derived from the retrieved evidence.</p>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs">
        <thead>
          <tr className="text-[10px] uppercase tracking-widest text-muted border-b border-border">
            <th className="py-2 pr-3">Affected item</th>
            <th className="py-2 pr-3">Type</th>
            <th className="py-2 pr-3">Status</th>
            <th className="py-2 pr-3">Confidence</th>
            <th className="py-2 pr-3">Reason</th>
            <th className="py-2 pr-3">Evidence</th>
            <th className="py-2 pr-3">Citation</th>
            <th className="py-2">Unresolved assumptions</th>
          </tr>
        </thead>
        <tbody>
          {impacts.map((impact) => (
            <tr key={impact.id} className="border-b border-border/50 align-top">
              <td className="py-2.5 pr-3 font-medium text-white whitespace-nowrap">{impact.affected_item}</td>
              <td className="py-2.5 pr-3 capitalize text-secondary-text">{impact.impact_type}</td>
              <td className="py-2.5 pr-3">{statusBadge(impact.status)}</td>
              <td className="py-2.5 pr-3">
                <span className="capitalize text-secondary-text">{impact.confidence}</span>
                <p className="text-[10px] text-muted mt-0.5 max-w-[180px]">{impact.confidence_reason}</p>
              </td>
              <td className="py-2.5 pr-3 text-secondary-text max-w-[220px]">{impact.reason}</td>
              <td className="py-2.5 pr-3 text-muted max-w-[260px]">
                {impact.evidence || <span className="italic">none retrieved</span>}
              </td>
              <td className="py-2.5 pr-3">
                {impact.source_citation ? (
                  <CitationCard citation={impact.source_citation} index={0} allCitations={[impact.source_citation]} />
                ) : (
                  <span className="text-muted italic">no source</span>
                )}
              </td>
              <td className="py-2.5 text-muted max-w-[220px]">
                {impact.unresolved_assumptions?.length
                  ? impact.unresolved_assumptions.join(' | ')
                  : '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

const RiskPanel = ({ risk }) => (
  <SectionCard icon={Scale} title="Risk assessment" accent="text-glow">
    <div className="flex flex-wrap items-center gap-3 mb-3">
      <span className="text-3xl font-semibold text-white tabular-nums">{risk.score}</span>
      {riskBadge(risk.level)}
    </div>
    <p className="text-[11px] text-muted font-mono leading-relaxed mb-3">{risk.formula}</p>
    <p className="text-[11px] text-secondary-text">{risk.note}</p>
  </SectionCard>
);

const ActionChecklist = ({ actions }) => (
  <SectionCard icon={ListChecks} title="Prioritized action checklist" accent="text-success">
    <ol className="space-y-2.5">
      {actions.map((action) => (
        <li key={action.id} className="flex gap-2.5">
          <CheckCircle2 className="w-3.5 h-3.5 text-success mt-0.5 shrink-0" />
          <div>
            <p className="text-xs text-white">{action.action}</p>
            <p className="text-[10px] text-muted mt-0.5">
              {action.rationale} · Owner: <span className="text-secondary-text">{action.owner}</span>
              {action.owner_evidence ? ` (from evidence: ${action.owner_evidence})` : ''}
            </p>
          </div>
        </li>
      ))}
    </ol>
  </SectionCard>
);

const Limitations = ({ limitations, conflicts }) => (
  <SectionCard icon={AlertTriangle} title="Limitations & missing evidence" accent="text-error">
    {conflicts?.length ? (
      <div className="mb-3 p-3 rounded-xl bg-error/10 border border-error/20">
        <p className="text-[10px] uppercase tracking-widest text-error mb-1">Conflicting evidence</p>
        {conflicts.map((conflict, index) => (
          <p key={index} className="text-xs text-secondary-text">
            {conflict.sources.join(' ↔ ')} disagree on: {conflict.topic}
          </p>
        ))}
      </div>
    ) : null}
    <ul className="space-y-1.5">
      {limitations.map((limitation, index) => (
        <li key={index} className="text-xs text-secondary-text leading-relaxed">• {limitation}</li>
      ))}
    </ul>
  </SectionCard>
);

const ApprovalBanner = () => (
  <div className="flex items-start gap-3 p-4 rounded-2xl bg-primary/10 border border-primary/30">
    <ShieldAlert className="w-5 h-5 text-primary shrink-0 mt-0.5" />
    <div>
      <p className="text-sm font-medium text-white">Human approval required</p>
      <p className="text-xs text-secondary-text mt-0.5">
        This analysis is advisory only. Nothing was modified and no external actions were
        taken. Any policy, record, document, permission, or system change requires explicit
        human approval.
      </p>
    </div>
  </div>
);

const AnalysisReport = ({ analysis }) => (
  <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-5">
    <ApprovalBanner />
    <div className="flex flex-wrap items-center gap-4">
      <span className="text-[10px] uppercase tracking-widest text-muted">{analysis.analysis_id}</span>
      <span className="text-[10px] text-muted">
        {analysis.evidence.situation} evidence · {analysis.evidence.retrieved_chunk_count} chunks ·{' '}
        {analysis.latency_ms.total} ms · extraction source: {analysis.extracted.source}
      </span>
    </div>
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
      <ExtractedElements extracted={analysis.extracted} />
      <RiskPanel risk={analysis.risk_assessment} />
    </div>
    <SectionCard icon={Activity} title="Impact map & table">
      <ImpactTable impacts={analysis.impact_table} />
    </SectionCard>
    <ActionChecklist actions={analysis.action_checklist} />
    <Limitations limitations={analysis.limitations} conflicts={analysis.evidence.conflicts} />
  </motion.div>
);

const ComparisonReport = ({ comparison }) => (
  <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-5">
    <ApprovalBanner />
    <SectionCard icon={GitCompareArrows} title="Scenario ranking (lowest risk first)">
      <div className="flex flex-wrap gap-2 mb-4">
        {comparison.ranking.map((label, index) => (
          <span key={label} className="px-3 py-1 rounded-full text-xs border border-border bg-white/5 text-secondary-text">
            {index + 1}. {label}
          </span>
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="text-[10px] uppercase tracking-widest text-muted border-b border-border">
              <th className="py-2 pr-3">Scenario</th>
              <th className="py-2 pr-3">Risk</th>
              <th className="py-2 pr-3">Level</th>
              <th className="py-2 pr-3">Confirmed</th>
              <th className="py-2 pr-3">Inferred</th>
              <th className="py-2 pr-3">Hypothetical</th>
              <th className="py-2">Top items</th>
            </tr>
          </thead>
          <tbody>
            {comparison.scenarios.map((scenario) => (
              <tr key={scenario.label} className="border-b border-border/50">
                <td className="py-2.5 pr-3 text-white">{scenario.label}</td>
                <td className="py-2.5 pr-3 tabular-nums">{scenario.summary.risk_score}</td>
                <td className="py-2.5 pr-3">{riskBadge(scenario.summary.risk_level)}</td>
                <td className="py-2.5 pr-3">{scenario.summary.status_counts.confirmed}</td>
                <td className="py-2.5 pr-3">{scenario.summary.status_counts.inferred}</td>
                <td className="py-2.5 pr-3">{scenario.summary.status_counts.hypothetical}</td>
                <td className="py-2.5 text-muted">{scenario.summary.top_items.join(', ') || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </SectionCard>
    <SectionCard icon={GitCompareArrows} title="Deltas vs current" accent="text-glow">
      <div className="space-y-2">
        {comparison.deltas.map((delta) => (
          <div key={delta.label} className="p-3 rounded-xl bg-white/[0.03] border border-border">
            <p className="text-xs text-white mb-1">{delta.label}</p>
            <p className="text-[11px] text-secondary-text">
              Risk delta: {delta.risk_score_delta > 0 ? '+' : ''}{delta.risk_score_delta} · Confirmed delta:{' '}
              {delta.confirmed_count_delta > 0 ? '+' : ''}{delta.confirmed_count_delta}
            </p>
            {delta.new_impacts?.length ? (
              <p className="text-[11px] text-muted mt-1">New: {delta.new_impacts.join(', ')}</p>
            ) : null}
            {delta.resolved_impacts?.length ? (
              <p className="text-[11px] text-muted mt-0.5">No longer present: {delta.resolved_impacts.join(', ')}</p>
            ) : null}
          </div>
        ))}
      </div>
    </SectionCard>
    {Object.entries(comparison.analyses).map(([label, analysis]) => (
      <details key={label} className="glass-card p-5 rounded-2xl border border-border">
        <summary className="text-sm font-semibold text-white cursor-pointer">
          {label} — {analysis.risk_assessment.score} ({analysis.risk_assessment.level})
        </summary>
        <div className="mt-4">
          <AnalysisReport analysis={analysis} />
        </div>
      </details>
    ))}
    <Limitations limitations={comparison.limitations} conflicts={[]} />
  </motion.div>
);

const ChangeImpact = () => {
  const navigate = useNavigate();
  const [mode, setMode] = useState('single');
  const [scenario, setScenario] = useState('');
  const [currentDocument, setCurrentDocument] = useState('');
  const [proposedDocument, setProposedDocument] = useState('');
  const [currentScenario, setCurrentScenario] = useState('');
  const [alternatives, setAlternatives] = useState(['', '']);
  const [loading, setLoading] = useState(false);
  const [analysis, setAnalysis] = useState(null);
  const [comparison, setComparison] = useState(null);

  const runSingle = async (event) => {
    event.preventDefault();
    if (!scenario.trim() && !(currentDocument.trim() && proposedDocument.trim())) {
      toast.error('Describe a scenario, or provide both document versions');
      return;
    }
    setLoading(true);
    setAnalysis(null);
    try {
      const result = await analyzeChangeImpact({
        scenario: scenario.trim() || undefined,
        current_document: currentDocument.trim() || undefined,
        proposed_document: proposedDocument.trim() || undefined,
      });
      setAnalysis(result);
    } catch (error) {
      toast.error(error?.response?.data?.detail || 'Impact analysis failed');
    } finally {
      setLoading(false);
    }
  };

  const runComparison = async (event) => {
    event.preventDefault();
    const filled = alternatives.filter((item) => item.trim());
    if (!currentScenario.trim() || filled.length < 2) {
      toast.error('Comparison needs the current scenario and at least two alternatives');
      return;
    }
    setLoading(true);
    setComparison(null);
    try {
      const result = await compareChangeScenarios({
        current_scenario: currentScenario.trim(),
        alternatives: filled.map((item) => item.trim()),
      });
      setComparison(result);
    } catch (error) {
      toast.error(error?.response?.data?.detail || 'Scenario comparison failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col">
      <Header workspace="enterprise" onBack={() => navigate('/chat/enterprise')} />
      <div className="flex-1 overflow-y-auto px-6 py-6 max-w-6xl w-full mx-auto space-y-6">
        <div className="flex items-center gap-3">
          <Activity className="w-6 h-6 text-primary" />
          <div>
            <h1 className="text-lg font-semibold text-white">Change Impact & Risk Analyzer</h1>
            <p className="text-xs text-muted">
              Evidence-grounded impact analysis for proposed changes and hypothetical scenarios.
              Advisory only — always read-only.
            </p>
          </div>
        </div>

        <div className="flex gap-1.5 p-1.5 rounded-2xl bg-white/[0.04] border border-border w-fit">
          {[
            { key: 'single', label: 'Single analysis' },
            { key: 'compare', label: 'Scenario comparison' },
          ].map(({ key, label }) => (
            <button
              key={key}
              onClick={() => setMode(key)}
              className={`px-3.5 py-2 rounded-xl text-xs font-medium transition-all ${
                mode === key
                  ? 'bg-primary/20 text-white border border-primary/30'
                  : 'text-muted hover:text-secondary-text border border-transparent'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {mode === 'single' ? (
          <form onSubmit={runSingle} className="glass-card p-5 rounded-2xl border border-border space-y-4">
            <div>
              <label className="text-[10px] uppercase tracking-widest text-muted mb-1.5 block">
                Proposed change or hypothetical scenario
              </label>
              <textarea
                value={scenario}
                onChange={(event) => setScenario(event.target.value)}
                rows={3}
                aria-label="Proposed change or hypothetical scenario"
                placeholder="e.g. We plan to retire the legacy reporting integration and move Project Atlas to the new platform."
                className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50 resize-y"
              />
            </div>
            <details className="text-xs">
              <summary className="text-muted cursor-pointer hover:text-secondary-text">
                Compare document versions (optional)
              </summary>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mt-3">
                <div>
                  <label className="text-[10px] uppercase tracking-widest text-muted mb-1.5 block">
                    Current version
                  </label>
                  <textarea
                    value={currentDocument}
                    onChange={(event) => setCurrentDocument(event.target.value)}
                    rows={5}
                    aria-label="Current document version"
                    className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-xs text-white focus:outline-none focus:border-primary/50 resize-y"
                  />
                </div>
                <div>
                  <label className="text-[10px] uppercase tracking-widest text-muted mb-1.5 block">
                    Proposed version
                  </label>
                  <textarea
                    value={proposedDocument}
                    onChange={(event) => setProposedDocument(event.target.value)}
                    rows={5}
                    aria-label="Proposed document version"
                    className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-xs text-white focus:outline-none focus:border-primary/50 resize-y"
                  />
                </div>
              </div>
            </details>
            <button
              type="submit"
              disabled={loading}
              className="gradient-btn px-4 py-2 rounded-xl text-xs font-medium disabled:opacity-50"
            >
              {loading ? 'Analyzing…' : 'Analyze impact'}
            </button>
          </form>
        ) : (
          <form onSubmit={runComparison} className="glass-card p-5 rounded-2xl border border-border space-y-4">
            <div>
              <label className="text-[10px] uppercase tracking-widest text-muted mb-1.5 block">
                Current scenario
              </label>
              <textarea
                value={currentScenario}
                onChange={(event) => setCurrentScenario(event.target.value)}
                rows={2}
                aria-label="Current scenario"
                className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-xs text-white focus:outline-none focus:border-primary/50 resize-y"
              />
            </div>
            {alternatives.map((alternative, index) => (
              <div key={index}>
                <label className="text-[10px] uppercase tracking-widest text-muted mb-1.5 block">
                  Alternative {index + 1}
                </label>
                <textarea
                  value={alternative}
                  onChange={(event) => {
                    const next = [...alternatives];
                    next[index] = event.target.value;
                    setAlternatives(next);
                  }}
                  rows={2}
                  aria-label={`Alternative ${index + 1}`}
                  className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-xs text-white focus:outline-none focus:border-primary/50 resize-y"
                />
              </div>
            ))}
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setAlternatives([...alternatives, ''])}
                className="ghost-btn px-3 py-1.5 rounded-lg text-xs"
              >
                + Add alternative
              </button>
              <button
                type="submit"
                disabled={loading}
                className="gradient-btn px-4 py-2 rounded-xl text-xs font-medium disabled:opacity-50"
              >
                {loading ? 'Comparing…' : 'Compare scenarios'}
              </button>
            </div>
          </form>
        )}

        {analysis && <AnalysisReport analysis={analysis} />}
        {comparison && <ComparisonReport comparison={comparison} />}
      </div>
    </div>
  );
};

export default ChangeImpact;
