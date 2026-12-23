import { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import toast from 'react-hot-toast';
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Boxes,
  Briefcase,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Download,
  ExternalLink,
  FileDiff,
  FileText,
  GitBranch,
  GitCompareArrows,
  HelpCircle,
  Layers,
  ListChecks,
  Maximize2,
  Network,
  RotateCcw,
  Scale,
  Search,
  Server,
  Shield,
  ShieldAlert,
  Upload,
  Users,
  X,
  Zap,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import Header from '../components/Header';
import CitationCard from '../components/CitationCard';
import { analyzeChangeImpact, compareChangeScenarios } from '../services/api';

const EvidenceViewer = lazy(() => import('../components/EvidenceViewer'));

const STATUS_STYLES = {
  confirmed: 'bg-success/15 text-success border-success/30',
  inferred: 'bg-glow/15 text-glow border-glow/30',
  potential: 'bg-white/5 text-muted border-border',
  unresolved: 'bg-error/10 text-error border-error/30',
  unverified: 'bg-white/5 text-muted border-border',
  evidence: 'bg-glow/10 text-glow border-glow/20',
};

const RISK_STYLES = {
  low: 'bg-success/15 text-success border-success/30',
  moderate: 'bg-glow/15 text-glow border-glow/30',
  high: 'bg-primary/20 text-primary border-primary/30',
  'very high': 'bg-primary/25 text-primary border-primary/40',
  critical: 'bg-error/15 text-error border-error/30',
  'not assessed': 'bg-white/5 text-muted border-border',
};

const CONFIDENCE_STYLES = {
  high: 'bg-success/15 text-success border-success/30',
  medium: 'bg-glow/15 text-glow border-glow/30',
  low: 'bg-primary/20 text-primary border-primary/30',
  'not assessed': 'bg-white/5 text-muted border-border',
};

const statusBadge = (status) => (
  <span className={`px-2 py-0.5 rounded-full text-[0.8125rem] font-medium capitalize border ${STATUS_STYLES[status] || STATUS_STYLES.potential}`}>
    {status}
  </span>
);

const riskBadge = (level) => {
  const label = String(level || 'not assessed').toUpperCase();
  return (
    <span className={`px-2.5 py-1 rounded-full text-sm font-semibold border ${RISK_STYLES[label.toLowerCase()] || RISK_STYLES['not assessed']}`}>
      {label}
    </span>
  );
};

const confidenceBadge = (label) => {
  const value = String(label || 'NOT ASSESSED').toUpperCase();
  return (
    <span className={`px-2 py-0.5 rounded-full text-[0.8125rem] font-semibold border ${CONFIDENCE_STYLES[value.toLowerCase()] || CONFIDENCE_STYLES['not assessed']}`}>
      {value}
    </span>
  );
};

const SectionCard = ({ icon: Icon, title, children, accent = 'text-primary' }) => (
  <div className="glass-card p-5 rounded-2xl border border-border">
    <div className="flex items-center gap-2 mb-4">
      <Icon className={`w-4 h-4 ${accent}`} />
      <h3 className="text-[1.0625rem] font-semibold text-white">{title}</h3>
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
            <p className="text-[0.8125rem] uppercase tracking-widest text-muted mb-1.5 flex items-center gap-1.5">
              <Icon className="w-3 h-3" /> {label}
            </p>
            <ul className="space-y-1">
              {items.map((item, index) => (
                <li key={index} className="text-sm text-secondary-text leading-relaxed">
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

const TYPE_ICONS = {
  policy: Shield,
  system: Server,
  integration: Layers,
  team: Users,
  project: Briefcase,
  procedure: GitBranch,
  employee: Users,
  vendor: Scale,
  deliverable: FileText,
  milestone: CircleDot,
  contractual_obligation: Scale,
  obligation: Scale,
  document: FileText,
  evidence_source: FileText,
  business_entity: Boxes,
};

const ENTITY_TYPE_LABELS = {
  employee: 'Employee',
  project: 'Project',
  team: 'Team',
  system: 'System',
  vendor: 'Vendor',
  deliverable: 'Deliverable',
  milestone: 'Milestone',
  contractual_obligation: 'Contractual obligation',
  obligation: 'Contractual obligation',
  integration: 'Integration',
  policy: 'Policy',
  procedure: 'Procedure',
  document: 'Supporting document',
  evidence_source: 'Supporting evidence',
  business_entity: 'Business entity',
};

const entityTypeLabel = (type) => (
  ENTITY_TYPE_LABELS[type] || String(type || 'entity').replaceAll('_', ' ')
);

const VisualImpactGraph = ({ impacts, scenario, onEvidenceOpen }) => {
  const [selectedItem, setSelectedItem] = useState(null);
  const [statusFilter, setStatusFilter] = useState('all');

  const filteredImpacts = (impacts || []).filter((imp) => {
    if (statusFilter === 'all') return true;
    return imp.status === statusFilter;
  });

  if (!impacts?.length) return null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1.5 p-1 rounded-xl bg-white/[0.04] border border-border">
          {['all', 'confirmed', 'inferred', 'potential', 'unresolved'].map((st) => (
            <button
              key={st}
              onClick={() => setStatusFilter(st)}
              className={`px-2.5 py-1 rounded-lg text-[0.8125rem] font-medium capitalize transition-all ${
                statusFilter === st
                  ? 'bg-primary/20 text-white border border-primary/30'
                  : 'text-muted hover:text-secondary-text border border-transparent'
              }`}
            >
              {st} ({st === 'all' ? impacts.length : impacts.filter((i) => i.status === st).length})
            </button>
          ))}
        </div>
        <div className="flex items-center gap-4 text-[0.8125rem] text-muted">
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-success inline-block shadow-[0_0_8px_rgba(16,185,129,0.5)]" />
            Confirmed
          </span>
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-glow inline-block shadow-[0_0_8px_rgba(56,189,248,0.5)]" />
            Inferred
          </span>
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-white/20 inline-block border border-border" />
            Hypothetical
          </span>
        </div>
      </div>

      <div className="relative p-5 rounded-2xl bg-white/[0.02] border border-border/70 overflow-hidden">
        {/* Central Hub */}
        <div className="flex flex-col items-center justify-center mb-6">
          <div className="flex items-center gap-2 px-4 py-2 rounded-2xl bg-primary/20 border border-primary/40 text-white text-sm font-semibold shadow-[0_0_20px_rgba(238,87,150,0.15)] max-w-md text-center">
            <Zap className="w-4 h-4 text-primary shrink-0" />
            <span className="truncate">{scenario ? `Change: ${scenario}` : 'Proposed Change / Scenario'}</span>
          </div>
          <div className="w-0.5 h-5 bg-gradient-to-b from-primary/50 to-border" />
        </div>

        {/* Nodes Grid */}
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3">
          {filteredImpacts.map((impact) => {
            const Icon = TYPE_ICONS[impact.impact_type] || FileText;
            const isSelected = selectedItem?.id === impact.id;
            const borderCol =
              impact.status === 'confirmed'
                ? 'border-success/40 hover:border-success'
                : impact.status === 'inferred'
                ? 'border-glow/40 hover:border-glow'
                : 'border-border/60 hover:border-white/30';
            const bgGlow =
              impact.status === 'confirmed'
                ? 'bg-success/5 hover:bg-success/10'
                : impact.status === 'inferred'
                ? 'bg-glow/5 hover:bg-glow/10'
                : 'bg-white/[0.02] hover:bg-white/[0.05]';

            return (
              <div
                key={impact.id}
                onClick={() => setSelectedItem(isSelected ? null : impact)}
                className={`cursor-pointer p-3 rounded-xl border transition-all ${borderCol} ${bgGlow} ${
                  isSelected ? 'ring-2 ring-primary/60 scale-[1.02]' : ''
                }`}
              >
                <div className="flex items-start justify-between gap-2 mb-2">
                  <div className="flex items-center gap-1.5 text-secondary-text min-w-0">
                    <Icon className="w-3.5 h-3.5 text-muted shrink-0" />
                    <span className="text-[0.8125rem] uppercase tracking-wider text-muted font-medium truncate">
                      {impact.impact_type}
                    </span>
                  </div>
                  {statusBadge(impact.status)}
                </div>
                <p className="text-sm font-medium text-white truncate" title={impact.affected_item}>
                  <span className="text-muted font-mono text-[0.8125rem] mr-1.5">{impact.id} ·</span>
                  <span className="font-semibold">{impact.affected_item} Impact</span>
                </p>
                <div className="mt-2 flex items-center justify-between text-[0.8125rem] text-muted">
                  <span className="capitalize">{impact.confidence} confidence</span>
                  <span className="text-[0.8125rem] text-secondary-text font-mono">{impact.id}</span>
                </div>
              </div>
            );
          })}
        </div>

        {/* Selected Node Inspector Detail */}
        {selectedItem && (
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            className="mt-5 p-4 rounded-xl bg-white/[0.04] border border-primary/30 space-y-2"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold text-white">{selectedItem.affected_item}</span>
                <span className="text-[0.8125rem] text-muted capitalize">({selectedItem.impact_type})</span>
                {statusBadge(selectedItem.status)}
              </div>
              <button
                type="button"
                onClick={() => setSelectedItem(null)}
                className="text-[0.8125rem] text-muted hover:text-white"
              >
                ✕ Close
              </button>
            </div>
            <p className="text-sm text-secondary-text leading-relaxed">
              <span className="text-muted">Reason: </span>
              {selectedItem.reason}
            </p>
            {selectedItem.evidence && (
              <div className="p-2.5 rounded-lg bg-black/30 border border-white/5 text-[0.8125rem] text-muted">
                <span className="text-secondary-text font-medium block mb-1">Evidence snippet:</span>
                "{selectedItem.evidence}"
              </div>
            )}
            {selectedItem.source_citation && (
              <div className="text-[0.8125rem] text-muted flex items-center gap-2">
                <span>Source:</span>
                <span className="text-secondary-text font-medium">{selectedItem.source_citation.documentName}</span>
                {selectedItem.source_citation.location && <span>· {selectedItem.source_citation.location}</span>}
                <button type="button" className="text-primary-light hover:text-white" onClick={() => onEvidenceOpen?.({ ...selectedItem.source_citation, evidence: selectedItem.evidence, chunk_text: selectedItem.evidence })}>Open source</button>
              </div>
            )}
          </motion.div>
        )}
      </div>
    </div>
  );
};

const GRAPH_STATUS_STYLES = {
  confirmed: {
    label: 'Confirmed',
    color: '#34d399',
    lineStyle: 'solid',
    badge: 'bg-success/15 text-success border-success/30',
  },
  inferred: {
    label: 'Inferred',
    color: '#fbbf24',
    lineStyle: 'dashed',
    badge: 'bg-[#fbbf24]/10 text-[#fbbf24] border-[#fbbf24]/30',
  },
  potential: {
    label: 'Potential',
    color: '#b79c85',
    lineStyle: 'dotted',
    badge: 'bg-[#b79c85]/10 text-[#b79c85] border-[#b79c85]/30',
  },
  unresolved: {
    label: 'Unresolved',
    color: '#94a3b8',
    lineStyle: 'unresolved',
    badge: 'bg-white/5 text-muted border-border',
  },
  unverified: {
    label: 'Unresolved',
    color: '#94a3b8',
    lineStyle: 'unresolved',
    badge: 'bg-white/5 text-muted border-border',
  },
  evidence: {
    label: 'Evidence source',
    color: '#c4b5fd',
    lineStyle: 'dashed',
    badge: 'bg-[#c4b5fd]/10 text-[#c4b5fd] border-[#c4b5fd]/30',
  },
  scenario: {
    label: 'Proposed change',
    color: '#ee5796',
    lineStyle: 'solid',
    badge: 'bg-primary/15 text-primary-light border-primary/30',
  },
};

const graphStatus = (status) => GRAPH_STATUS_STYLES[status] || GRAPH_STATUS_STYLES.unresolved;

const graphDashFor = (lineStyle) => {
  if (lineStyle === 'dashed') return '7 5';
  if (lineStyle === 'dotted') return '2 6';
  if (lineStyle === 'unresolved') return '4 6';
  return undefined;
};

const GRAPH_GROUPS = [
  { key: 'policy', label: 'Policies & documents', kinds: ['policy', 'document', 'standard', 'regulation', 'guideline'], color: '#a78bfa', icon: FileText },
  { key: 'process', label: 'Processes & workflows', kinds: ['procedure', 'workflow', 'process', 'business_process'], color: '#22d3ee', icon: GitBranch },
  { key: 'system', label: 'Systems & applications', kinds: ['system', 'integration', 'application', 'platform', 'service', 'software', 'database'], color: '#60a5fa', icon: Server },
  { key: 'people', label: 'People & organization', kinds: ['employee', 'person', 'team', 'organization', 'org', 'department', 'role'], color: '#f472b6', icon: Users },
  { key: 'dependency', label: 'Operational dependencies', kinds: ['project', 'deliverable', 'milestone', 'contractual_obligation', 'obligation', 'vendor', 'business_entity', 'dependency'], color: '#f59e0b', icon: Layers },
  { key: 'evidence', label: 'Risks & missing evidence', kinds: ['evidence', 'evidence_source', 'risk', 'missing_evidence'], color: '#94a3b8', icon: AlertTriangle },
];

const graphGroupKeyFor = (node) => {
  if (['evidence', 'evidence_source', 'missing_evidence', 'risk', 'allocation_record'].includes(node.kind)) return 'evidence';
  const match = GRAPH_GROUPS.find((group) => group.kinds.includes(node.kind));
  return match?.key || 'dependency';
};

const GRAPH_VIEW = {
  width: 1280,
  height: 680,
  nodeWidth: 186,
  nodeHeight: 64,
  nodeGapX: 22,
  nodeGapY: 16,
  groupColumns: 3,
  groupPadding: 12,
  groupHeader: 32,
  groupGap: 24,
  groupsPerRow: 1,
};
GRAPH_VIEW.groupWidth = GRAPH_VIEW.groupPadding * 2
  + GRAPH_VIEW.groupColumns * GRAPH_VIEW.nodeWidth
  + (GRAPH_VIEW.groupColumns - 1) * GRAPH_VIEW.nodeGapX;

const graphCitationLocation = (citation) => {
  if (!citation) return null;
  const parts = [];
  if (citation.location) parts.push(citation.location);
  const section = String(citation.section || '');
  if (section && !String(citation.location || '').toLowerCase().includes(section.toLowerCase())) {
    parts.push(`Section: ${section}`);
  }
  if (citation.sheetName && citation.rowNumber != null) parts.push(`${citation.sheetName}, Row ${citation.rowNumber}`);
  else if (citation.sheet && citation.row != null) parts.push(`${citation.sheet}, Row ${citation.row}`);
  if (citation.pageNumber != null && !parts.some((part) => /page\s+\d+/i.test(part))) {
    parts.push(`Page ${citation.pageNumber}`);
  }
  return parts.length ? parts.join(' · ') : null;
};

const GRAPH_STATUS_ORDER = { confirmed: 0, inferred: 1, potential: 2, evidence: 3, unresolved: 4, unverified: 4 };

const buildEvidenceGraphLayout = (graph, collapsedGroups) => {
  const nodes = graph?.nodes || [];
  const edges = graph?.edges || [];
  const root = nodes.find((node) => node.kind === 'proposed_change') || null;
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const supportedIds = new Set(
    edges
      .filter((edge) => edge.relationship !== 'supported_by' && edge.target)
      .map((edge) => edge.target),
  );
  const collapsed = new Set(Object.keys(collapsedGroups || {}).filter((key) => collapsedGroups[key]));
  const items = nodes.filter((node) => node.kind !== 'proposed_change');
  const grouped = new Map(GRAPH_GROUPS.map((group) => [group.key, []]));
  items.forEach((node) => grouped.get(graphGroupKeyFor(node)).push(node));
  grouped.forEach((list) => list.sort((a, b) => (
    (GRAPH_STATUS_ORDER[a.status] ?? 4) - (GRAPH_STATUS_ORDER[b.status] ?? 4)
    || String(a.label).localeCompare(String(b.label))
  )));
  const usedGroups = GRAPH_GROUPS
    .map((group) => ({ ...group, nodes: grouped.get(group.key) }))
    .filter((group) => group.nodes.length > 0);

  const rowCount = usedGroups.length ? Math.ceil(usedGroups.length / GRAPH_VIEW.groupsPerRow) : 0;
  const columns = Math.max(1, Math.min(GRAPH_VIEW.groupsPerRow, usedGroups.length));
  const width = Math.max(640, columns * GRAPH_VIEW.groupWidth + (columns - 1) * GRAPH_VIEW.groupGap);
  const rootRect = root
    ? { x: width / 2 - 200, y: 22, w: 400, h: 70 }
    : null;
  const rows = Array.from({ length: rowCount }, () => ({ groups: [], height: 0 }));
  usedGroups.forEach((group, index) => {
    const rowIndex = Math.floor(index / GRAPH_VIEW.groupsPerRow);
    const col = index % GRAPH_VIEW.groupsPerRow;
    const isCollapsed = collapsed.has(group.key);
    const nodeRows = isCollapsed ? 0 : Math.ceil(group.nodes.length / GRAPH_VIEW.groupColumns);
    const height = GRAPH_VIEW.groupHeader
      + GRAPH_VIEW.groupPadding * 2
      + (nodeRows
        ? nodeRows * GRAPH_VIEW.nodeHeight + (nodeRows - 1) * GRAPH_VIEW.nodeGapY
        : 18);
    rows[rowIndex].groups.push({ group, col, isCollapsed, nodeRows, height });
    rows[rowIndex].height = Math.max(rows[rowIndex].height, height);
  });

  const positions = new Map();
  const lanes = [];
  let cursorY = rootRect ? 132 : 24;
  rows.forEach((row) => {
    const rowWidth = row.groups.length * GRAPH_VIEW.groupWidth
      + (row.groups.length - 1) * GRAPH_VIEW.groupGap;
    const offset = (width - rowWidth) / 2;
    row.groups.forEach(({ group, col, isCollapsed, nodeRows, height }) => {
      const x = offset + col * (GRAPH_VIEW.groupWidth + GRAPH_VIEW.groupGap);
      const lane = { ...group, x, y: cursorY, w: GRAPH_VIEW.groupWidth, h: height, collapsed: isCollapsed, nodeRows };
      lanes.push(lane);
      if (isCollapsed) return;
      group.nodes.forEach((node, index) => {
        const rowInGroup = Math.floor(index / GRAPH_VIEW.groupColumns);
        const colInGroup = index % GRAPH_VIEW.groupColumns;
        positions.set(node.id, {
          x: x + GRAPH_VIEW.groupPadding + colInGroup * (GRAPH_VIEW.nodeWidth + GRAPH_VIEW.nodeGapX),
          y: cursorY + GRAPH_VIEW.groupHeader + GRAPH_VIEW.groupPadding + rowInGroup * (GRAPH_VIEW.nodeHeight + GRAPH_VIEW.nodeGapY),
          w: GRAPH_VIEW.nodeWidth,
          h: GRAPH_VIEW.nodeHeight,
        });
      });
    });
    cursorY += row.height + GRAPH_VIEW.groupGap;
  });

  const height = Math.max(420, cursorY + 12);
  const visibleNodes = items.filter((node) => positions.has(node.id));
  return {
    root,
    rootRect,
    width,
    height,
    lanes,
    positions,
    nodeById,
    edges,
    visibleNodes,
    items,
    supportedIds,
    counts: {
      confirmed: items.filter((node) => node.status === 'confirmed').length,
      inferred: items.filter((node) => node.status === 'inferred').length,
      potential: items.filter((node) => node.status === 'potential').length,
      unresolved: items.filter((node) => ['unresolved', 'unverified'].includes(node.status)).length,
      evidence: items.filter((node) => node.kind === 'evidence').length,
    },
  };
};

const fitGraphView = (layout, viewport = { width: GRAPH_VIEW.width, height: GRAPH_VIEW.height }) => {
  const scale = Math.min(
    1,
    Math.max(0.2, Math.min(
      (viewport.width - 32) / Math.max(layout.width, 1),
      (viewport.height - 32) / Math.max(layout.height, 1),
    )),
  );
  return {
    scale,
    x: (viewport.width - layout.width * scale) / 2,
    y: 12,
  };
};

const readableGraphView = (layout, viewport = { width: GRAPH_VIEW.width, height: GRAPH_VIEW.height }) => {
  const scale = Math.min(1, Math.max(0.2, (viewport.width - 28) / Math.max(layout.width, 1)));
  return {
    scale,
    x: (viewport.width - layout.width * scale) / 2,
    y: 14,
  };
};

const graphEdgeGeometry = (from, to) => {
  const fromCenterX = from.x + from.w / 2;
  const fromCenterY = from.y + from.h / 2;
  const toCenterX = to.x + to.w / 2;
  const toCenterY = to.y + to.h / 2;
  if (Math.abs(toCenterY - fromCenterY) < 30) {
    const startX = to.x >= from.x ? from.x + from.w + 2 : from.x - 2;
    const endX = to.x >= from.x ? to.x - 2 : to.x + to.w + 2;
    const midX = (startX + endX) / 2;
    return {
      d: `M ${startX} ${fromCenterY} C ${midX} ${fromCenterY}, ${midX} ${toCenterY}, ${endX} ${toCenterY}`,
      labelX: midX,
      labelY: toCenterY - 6,
    };
  }
  if (toCenterY > fromCenterY) {
    const startY = from.y + from.h;
    const endY = to.y;
    const midY = (startY + endY) / 2;
    return {
      d: `M ${fromCenterX} ${startY} C ${fromCenterX} ${midY}, ${toCenterX} ${midY}, ${toCenterX} ${endY}`,
      labelX: (fromCenterX + toCenterX) / 2,
      labelY: midY - 5,
    };
  }
  const startY = from.y;
  const endY = to.y + to.h;
  const midY = (startY + endY) / 2;
  return {
    d: `M ${fromCenterX} ${startY} C ${fromCenterX} ${midY}, ${toCenterX} ${midY}, ${toCenterX} ${endY}`,
    labelX: (fromCenterX + toCenterX) / 2,
    labelY: midY - 5,
  };
};

const graphShorten = (value, max = 26) => {
  const text = String(value || '');
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
};

const GraphStatusBadge = ({ status, label }) => {
  const meta = graphStatus(status);
  return (
    <span className={`px-2 py-0.5 rounded-full text-[0.8125rem] font-semibold uppercase tracking-wide border ${meta.badge}`}>
      {label || meta.label}
    </span>
  );
};

const RiskSummaryPanel = ({ risk = {}, onEvidenceOpen }) => {
  const factors = (risk.risk_factors || []).filter((factor) => factor.applicable);
  const assessed = factors.filter((factor) => factor.assessment_status === 'assessed');
  const unassessed = factors.filter((factor) => factor.assessment_status !== 'assessed');
  const score = riskDisplayScore(risk);
  return (
    <div className="rounded-2xl border border-border bg-white/[0.02] p-3.5" data-testid="cia-risk-summary">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h4 className="text-base font-semibold text-white">Risk summary</h4>
          <p className="mt-0.5 text-[0.8125rem] text-muted">Assessed alongside the graph; never combined with evidence confidence.</p>
        </div>
        {riskBadge(riskDisplayLevel(risk))}
      </div>
      <div className="mt-2 grid grid-cols-2 gap-2 text-[0.8125rem]">
        <div className="rounded-lg border border-border bg-black/20 px-2 py-1.5">
          <p className="uppercase tracking-widest text-muted">Score</p>
          <p className="mt-0.5 text-sm font-semibold text-white">{score === null || score === undefined ? 'NOT ASSESSED' : `${score} / 100`}</p>
        </div>
        <div className="rounded-lg border border-border bg-black/20 px-2 py-1.5">
          <p className="uppercase tracking-widest text-muted">Evidence confidence</p>
          <p className="mt-0.5 text-sm font-semibold text-white">{String(risk.evidence_confidence || 'NOT ASSESSED').toUpperCase()}</p>
        </div>
      </div>
      {factors.length ? (
        <ul className="mt-2 space-y-2">
          {[...assessed, ...unassessed].map((factor) => {
            const isAssessed = factor.assessment_status === 'assessed';
            return (
              <li key={factor.factor_key || factor.name} className={`rounded-xl border p-2.5 ${isAssessed ? 'border-border bg-black/20' : 'border-border/70 bg-white/[0.015]'}`}>
                <div className="flex items-start justify-between gap-2">
                  <p className="text-[0.8125rem] font-medium text-white">{factor.name}</p>
                  <span className="shrink-0 text-[0.8125rem] text-muted">weight {Math.round((factor.normalized_weight || 0) * 100)}%</span>
                </div>
                {isAssessed ? (
                  <div className="mt-1.5 grid grid-cols-3 gap-1 text-center">
                    <div className="rounded-md bg-white/[0.03] px-1 py-1">
                      <p className="text-[0.8125rem] uppercase tracking-wider text-muted">Severity</p>
                      <p className="text-[0.8125rem] font-semibold text-white">{factorValue(factor.severity)}</p>
                    </div>
                    <div className="rounded-md bg-white/[0.03] px-1 py-1">
                      <p className="text-[0.8125rem] uppercase tracking-wider text-muted">Likelihood</p>
                      <p className="text-[0.8125rem] font-semibold text-white">{factorValue(factor.likelihood)}</p>
                    </div>
                    <div className="rounded-md bg-white/[0.03] px-1 py-1">
                      <p className="text-[0.8125rem] uppercase tracking-wider text-muted">Contribution</p>
                      <p className="text-[0.8125rem] font-semibold text-white">{factorValue(factor.contribution)}</p>
                    </div>
                  </div>
                ) : (
                  <p className="mt-1 rounded-md border border-border/70 bg-white/[0.02] px-2 py-1 text-[0.8125rem] leading-relaxed text-muted">
                    <span className="font-semibold text-secondary-text">NOT ASSESSED — excluded from the score.</span> No retrieved evidence established this factor; it is <span className="font-semibold text-secondary-text">not zero risk</span>.
                  </p>
                )}
                <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[0.8125rem] text-muted">
                  <span>Evidence: {isAssessed ? supportBadge(factor) : <span className="text-muted">not assessed</span>}</span>
                  {factor.citations?.[0] && (
                    <button
                      type="button"
                      className="text-primary-light hover:text-white"
                      onClick={() => onEvidenceOpen?.({ ...factor.citations[0], evidence: factor.explanation, chunk_text: factor.explanation })}
                    >
                      Open source
                    </button>
                  )}
                </div>
                {factor.explanation && <p className="mt-1 text-[0.8125rem] leading-relaxed text-secondary-text">{factor.explanation}</p>}
                {factor.missing_information?.length > 0 && (
                  <p className="mt-1 text-[0.8125rem] leading-relaxed text-muted">
                    <span className="text-secondary-text">Missing:</span> {factor.missing_information.join('; ')}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="mt-3 text-[0.8125rem] text-muted">No applicable risk factors were returned. The risk level is NOT ASSESSED, not zero.</p>
      )}
      <p className="mt-2 border-t border-border/70 pt-2 text-[0.8125rem] leading-relaxed text-muted">
        NOT ASSESSED factors are never plotted as zero risk. Only factors with retrieved evidence contribute to the weighted score.
      </p>
    </div>
  );
};

const EvidenceInspector = ({ selection, layout, impactsById, onEvidenceOpen, onClose }) => {
  if (!selection) {
    return (
      <div className="rounded-2xl border border-border bg-white/[0.02] p-3.5" data-testid="cia-evidence-inspector">
        <h4 className="text-base font-semibold text-white">Evidence inspector</h4>
        <p className="mt-2 text-[0.8125rem] leading-relaxed text-muted">
          Select any node or relationship to inspect its impact classification, supporting excerpt, source location and validation gaps.
        </p>
        <div className="mt-3 grid grid-cols-2 gap-1.5 text-[0.8125rem] text-muted">
          <span className="rounded-lg border border-border bg-black/20 px-2 py-1">Click a node</span>
          <span className="rounded-lg border border-border bg-black/20 px-2 py-1">Click a relationship</span>
          <span className="rounded-lg border border-border bg-black/20 px-2 py-1">Drag to pan</span>
          <span className="rounded-lg border border-border bg-black/20 px-2 py-1">Scroll to zoom</span>
        </div>
      </div>
    );
  }

  const edge = selection.type === 'edge' ? layout.edges.find((item) => item.id === selection.id) : null;
  const node = selection.type === 'node' ? layout.nodeById.get(selection.id) : (edge ? layout.nodeById.get(edge.target) : null);
  const sourceNode = edge ? layout.nodeById.get(edge.source) : null;
  if (!node && !edge) return null;
  const displayNode = edge && !node ? sourceNode : node;
  const impact = displayNode ? impactsById.get(displayNode.id) : null;
  const linkedEdge = edge || layout.edges.find((item) => item.source === displayNode?.id || item.target === displayNode?.id);
  const citation = edge?.citation || displayNode?.citation || impact?.source_citation || impact?.citation || null;
  const evidenceText = edge?.evidence || edge?.explanation || displayNode?.evidence || impact?.evidence_excerpt || impact?.evidence || null;
  const explanation = edge?.explanation || displayNode?.reason || impact?.display_reason || impact?.what_this_means || impact?.reason || null;
  const confidence = String(edge?.confidence || impact?.confidence || 'not stated');
  const location = graphCitationLocation(citation);
  const isRoot = displayNode?.kind === 'proposed_change';
  const missing = isRoot ? [] : uniqueItems([
    ...(impact?.missing_information || []),
    ...(impact?.unresolved_assumptions || []),
    ...(displayNode && !displayNode.relationship_supported && displayNode.kind !== 'evidence'
      ? ['The retrieved evidence does not establish a supported relationship to the proposed change; validation is required.']
      : []),
  ]);
  const explanationText = explanation
    || (isRoot ? 'This is the proposed change exactly as submitted. Every relationship in the graph is drawn from this analysis; the root itself carries no impact classification.' : null);
  const title = edge
    ? String(edge.relationship_type || edge.relationship || 'relationship').replaceAll('_', ' ')
    : (displayNode?.label || 'Evidence');
  const meta = graphStatus(edge?.status || displayNode?.status);
  const relationshipScope = edge ? (edge.source === 'change:proposed' ? 'Direct relationship' : 'Indirect relationship') : null;

  return (
    <div className="rounded-2xl border border-border bg-white/[0.03] p-3.5" data-testid="cia-evidence-inspector">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">{edge ? 'Relationship' : entityTypeLabel(displayNode?.kind)}</p>
          <h4 className="mt-0.5 text-[1.0625rem] font-semibold capitalize text-white">{title}</h4>
        </div>
        <button type="button" onClick={onClose} aria-label="Close evidence inspector" className="rounded-md p-1 text-muted hover:bg-white/5 hover:text-white">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <GraphStatusBadge status={edge?.status || displayNode?.status} />
        {relationshipScope && <span className="rounded-full border border-border bg-white/5 px-2 py-0.5 text-[0.8125rem] uppercase tracking-wide text-muted">{relationshipScope}</span>}
        <span className="rounded-full border border-border bg-white/5 px-2 py-0.5 text-[0.8125rem] text-muted">confidence: {confidence}</span>
      </div>
      {edge && sourceNode && (
        <p className="mt-2 text-[0.8125rem] text-secondary-text">
          <span className="text-muted">Path:</span> {sourceNode.label} → {node?.label || layout.nodeById.get(edge.target)?.label || edge.target}
        </p>
      )}
      <div className="mt-3 space-y-2.5">
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Impact classification</p>
          <p className="mt-0.5 text-[0.8125rem] text-white">{meta.label}{edge ? '' : ` · ${entityTypeLabel(displayNode?.kind)}`}</p>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Evidence explanation</p>
          <p className="mt-0.5 text-[0.8125rem] leading-relaxed text-secondary-text">{explanationText || 'No explanation was returned for this record.'}</p>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Source</p>
          {citation ? (
            <p className="mt-0.5 text-[0.8125rem] text-white">
              {citation.documentName || citation.filename || 'Source'}
              {location ? <span className="text-muted"> · {location}</span> : null}
            </p>
          ) : (
            <p className="mt-0.5 text-[0.8125rem] italic text-muted">No source citation was attached to this record.</p>
          )}
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Supporting excerpt</p>
          {evidenceText ? (
            <blockquote className="mt-0.5 rounded-lg border border-white/5 bg-black/30 p-2 text-[0.8125rem] leading-relaxed text-secondary-text">
              “{evidenceText}”
            </blockquote>
          ) : (
            <p className="mt-0.5 text-[0.8125rem] italic text-muted">No supporting excerpt was returned.</p>
          )}
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Missing evidence / validation</p>
          {missing.length ? (
            <ul className="mt-0.5 space-y-1">
              {missing.map((item, index) => (
                <li key={`${item}-${index}`} className="text-[0.8125rem] leading-relaxed text-secondary-text">• {item}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-0.5 text-[0.8125rem] text-muted">{isRoot ? 'The root represents the submitted scenario; it carries no impact classification.' : 'No additional validation requirement was recorded for this record.'}</p>
          )}
        </div>
      </div>
      <button
        type="button"
        disabled={!citation}
        onClick={() => citation && onEvidenceOpen?.({ ...citation, evidence: evidenceText, chunk_text: evidenceText })}
        className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-xl border border-primary/30 bg-primary/10 px-3 py-2 text-[0.8125rem] font-medium text-primary-light transition-colors hover:bg-primary/20 hover:text-white disabled:cursor-not-allowed disabled:border-border disabled:bg-white/[0.03] disabled:text-muted"
      >
        <ExternalLink className="h-3.5 w-3.5" /> Open source evidence
      </button>
    </div>
  );
};

const EvidenceDependencyGraph = ({ analysis, onEvidenceOpen }) => {
  const graph = analysis?.dependency_graph || {};
  const [collapsedGroups, setCollapsedGroups] = useState({});
  const [selection, setSelection] = useState(null);
  const [query, setQuery] = useState('');
  const layout = useMemo(() => buildEvidenceGraphLayout(graph, collapsedGroups), [graph, collapsedGroups]);
  const [viewport, setViewport] = useState({ width: GRAPH_VIEW.width, height: GRAPH_VIEW.height });
  const [view, setView] = useState(() => readableGraphView(layout));
  const containerRef = useRef(null);
  const drag = useRef(null);
  const analysisId = analysis?.analysis_id || '';
  const layoutRef = useRef(layout);
  layoutRef.current = layout;
  const viewportRef = useRef(viewport);
  viewportRef.current = viewport;

  const impactsById = useMemo(() => {
    const map = new Map();
    (analysis?.impact_table || []).forEach((row) => map.set(row.id, row));
    (analysis?.business_impacts || []).forEach((row) => {
      if (!map.has(row.id)) map.set(row.id, row);
    });
    return map;
  }, [analysis]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return undefined;
    const measure = () => {
      const rect = element.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setViewport((previous) => (
          Math.abs(previous.width - rect.width) < 1 && Math.abs(previous.height - rect.height) < 1
            ? previous
            : { width: rect.width, height: rect.height }
        ));
      }
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    setView(readableGraphView(layoutRef.current, viewport));
  }, [viewport.width, viewport.height]);

  useEffect(() => {
    setSelection(null);
    setQuery('');
    setCollapsedGroups({});
    setView(readableGraphView(layoutRef.current, viewportRef.current));
  }, [analysisId]);

  const selectedEdge = selection?.type === 'edge'
    ? layout.edges.find((edge) => edge.id === selection.id)
    : null;

  const pathInfo = useMemo(() => {
    if (!selection) return null;
    const edge = selection.type === 'edge' ? layout.edges.find((item) => item.id === selection.id) : null;
    const anchors = edge ? [edge.source, edge.target] : [selection.id];
    if (anchors.some((anchor) => !anchor)) return null;
    const incoming = new Map();
    const outgoing = new Map();
    layout.edges.forEach((item) => {
      if (!outgoing.has(item.source)) outgoing.set(item.source, []);
      outgoing.get(item.source).push(item);
      if (!incoming.has(item.target)) incoming.set(item.target, []);
      incoming.get(item.target).push(item);
    });
    const pathNodes = new Set();
    const walk = (start, nextMap, idKey) => {
      const stack = [start];
      while (stack.length) {
        const current = stack.pop();
        if (pathNodes.has(current)) continue;
        pathNodes.add(current);
        (nextMap.get(current) || []).forEach((item) => {
          const next = item[idKey];
          if (!pathNodes.has(next)) stack.push(next);
        });
      }
    };
    anchors.forEach((anchor) => {
      walk(anchor, incoming, 'source');
      walk(anchor, outgoing, 'target');
    });
    return { nodes: pathNodes };
  }, [selection, layout.edges]);

  const searchMatches = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return null;
    const pool = layout.items.filter((node) => layout.positions.has(node.id) || node.kind === 'proposed_change');
    return new Set(pool
      .filter((node) => [node.label, node.kind, node.status, node.reason, node.evidence, node.citation?.documentName, node.citation?.filename]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
        .includes(needle))
      .map((node) => node.id));
  }, [query, layout]);

  const zoomBy = (delta) => setView((current) => {
    const nextScale = Math.min(2.6, Math.max(0.25, current.scale + delta));
    const ratio = nextScale / current.scale;
    const centerX = viewport.width / 2;
    const centerY = viewport.height / 2;
    return {
      scale: nextScale,
      x: centerX - (centerX - current.x) * ratio,
      y: centerY - (centerY - current.y) * ratio,
    };
  });

  const beginPan = (event) => {
    if (event.target.closest?.('[data-graph-interactive]')) return;
    drag.current = { x: event.clientX - view.x, y: event.clientY - view.y };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };

  const toggleGroup = (key) => setCollapsedGroups((previous) => ({ ...previous, [key]: !previous[key] }));

  const selectNode = (node) => {
    setSelection({ type: 'node', id: node.id });
    if (node.citation) {
      onEvidenceOpen?.({ ...node.citation, evidence: node.evidence, chunk_text: node.evidence });
    }
  };

  const selectEdge = (edge) => {
    setSelection({ type: 'edge', id: edge.id });
    if (edge.citation) {
      onEvidenceOpen?.({ ...edge.citation, evidence: edge.evidence || edge.explanation, chunk_text: edge.evidence || edge.explanation });
    }
  };

  const isDimmed = (nodeId) => {
    if (pathInfo && !pathInfo.nodes.has(nodeId)) return true;
    if (searchMatches && !searchMatches.has(nodeId)) return true;
    return false;
  };

  const nodeInteractiveProps = (node, label) => ({
    'data-graph-interactive': 'true',
    role: 'button',
    tabIndex: 0,
    'aria-label': label,
    onClick: () => selectNode(node),
    onKeyDown: (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectNode(node);
      }
    },
    className: 'cursor-pointer outline-none',
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[190px] flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
          <input
            type="search"
            aria-label="Search graph nodes"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search nodes, sources or classifications…"
            className="w-full rounded-xl border border-border bg-white/[0.03] py-1.5 pl-8 pr-3 text-[0.8125rem] text-white placeholder:text-muted focus:border-primary/40 focus:outline-none"
          />
        </div>
        {searchMatches && (
          <span className="text-[0.8125rem] text-muted">
            {searchMatches.size} of {layout.visibleNodes.length} visible nodes match
          </span>
        )}
        <div className="flex items-center gap-1">
          <button type="button" aria-label="Zoom out graph" onClick={() => zoomBy(-0.12)} className="rounded-lg border border-border bg-white/[0.03] p-1.5 text-muted hover:text-white"><ZoomOut className="h-3.5 w-3.5" /></button>
          <button type="button" aria-label="Zoom in graph" onClick={() => zoomBy(0.12)} className="rounded-lg border border-border bg-white/[0.03] p-1.5 text-muted hover:text-white"><ZoomIn className="h-3.5 w-3.5" /></button>
          <button type="button" aria-label="Fit graph to screen" onClick={() => setView(fitGraphView(layout, viewport))} className="flex items-center gap-1 rounded-lg border border-border bg-white/[0.03] px-2 py-1.5 text-[0.8125rem] text-muted hover:text-white"><Maximize2 className="h-3.5 w-3.5" /><span className="hidden sm:inline">Fit</span></button>
          <button type="button" aria-label="Reset graph layout" onClick={() => setView(readableGraphView(layout, viewport))} className="flex items-center gap-1 rounded-lg border border-border bg-white/[0.03] px-2 py-1.5 text-[0.8125rem] text-muted hover:text-white"><RotateCcw className="h-3.5 w-3.5" /><span className="hidden sm:inline">Reset</span></button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.8125rem] text-muted" aria-label="Graph relationship legend">
        <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-2 border-success" /> Confirmed · solid green</span>
        <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-2 border-dashed border-[#fbbf24]" /> Inferred · dashed amber</span>
        <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-2 border-dotted border-[#60a5fa]" /> Potential · dotted blue</span>
        <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-2 border-dashed border-[#94a3b8]" /> Unresolved · neutral grey</span>
        <span>Direct edge: from the proposed change</span>
        <span>Indirect edge: documented downstream link</span>
      </div>

      {graph.empty_message && (
        <p className="rounded-lg border border-border bg-white/[0.02] px-3 py-2 text-[0.8125rem] leading-relaxed text-muted">
          {graph.empty_message} Inferred and unresolved entities remain visible with their classification; no relationship is upgraded.
        </p>
      )}

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0">
          {layout.root && layout.items.length ? (
            <div ref={containerRef} className="relative h-[520px] touch-none overflow-hidden rounded-xl border border-border bg-[#07090d] sm:h-[600px]">
              <svg
                viewBox={`0 0 ${viewport.width} ${viewport.height}`}
                preserveAspectRatio="xMinYMin meet"
                className="h-full w-full select-none"
                role="img"
                aria-label="Evidence-linked change impact dependency graph"
                onPointerDown={beginPan}
                onPointerMove={(event) => {
                  if (!drag.current) return;
                  setView((current) => ({
                    ...current,
                    x: event.clientX - drag.current.x,
                    y: event.clientY - drag.current.y,
                  }));
                }}
                onPointerUp={() => { drag.current = null; }}
                onPointerCancel={() => { drag.current = null; }}
                onWheel={(event) => {
                  event.preventDefault();
                  zoomBy(event.deltaY < 0 ? 0.08 : -0.08);
                }}
              >
                <defs>
                  {Object.entries(GRAPH_STATUS_STYLES).map(([key, meta]) => (
                    <marker key={key} id={`graph-arrow-${key}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                      <path d="M 0 0 L 8 4 L 0 8 z" fill={meta.color} />
                    </marker>
                  ))}
                  <linearGradient id="graph-root-fill" x1="0" y1="0" x2="1" y2="1">
                    <stop offset="0%" stopColor="#2a1620" />
                    <stop offset="100%" stopColor="#101018" />
                  </linearGradient>
                </defs>
                <g transform={`translate(${view.x} ${view.y}) scale(${view.scale})`}>
                  {layout.lanes.map((lane) => (
                    <g key={lane.key} data-graph-group={lane.key}>
                      <rect x={lane.x} y={lane.y} width={lane.w} height={lane.h} rx="14" fill="rgba(255,255,255,0.018)" stroke="rgba(148,163,184,0.20)" strokeWidth="1" />
                      <g
                        data-graph-interactive="true"
                        role="button"
                        tabIndex={0}
                        aria-label={`${lane.collapsed ? 'Expand' : 'Collapse'} ${lane.label}`}
                        aria-expanded={!lane.collapsed}
                        onClick={() => toggleGroup(lane.key)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            toggleGroup(lane.key);
                          }
                        }}
                        className="cursor-pointer outline-none"
                      >
                        <rect x={lane.x} y={lane.y} width={lane.w} height={GRAPH_VIEW.groupHeader} rx="14" fill="transparent" />
                        <circle cx={lane.x + 16} cy={lane.y + 16} r="3.5" fill={lane.color} />
                        <text x={lane.x + 26} y={lane.y + 19.5} fill="#e2e8f0" fontSize="10" fontWeight="600">{lane.label}</text>
                        <text x={lane.x + lane.w - 42} y={lane.y + 19.5} fill="#94a3b8" fontSize="9" textAnchor="end">
                          {lane.nodes.length} {lane.collapsed ? 'hidden' : ''}
                        </text>
                        {lane.collapsed
                          ? <path d={`M ${lane.x + lane.w - 26} ${lane.y + 12} l 7 0 l -3.5 7 z`} fill="#94a3b8" />
                          : <path d={`M ${lane.x + lane.w - 26} ${lane.y + 13} l 7 0 l -3.5 6 z`} fill="#94a3b8" transform={`rotate(180 ${lane.x + lane.w - 22.5} ${lane.y + 16})`} />}
                      </g>
                      {lane.collapsed && (
                        <text x={lane.x + lane.w / 2} y={lane.y + GRAPH_VIEW.groupHeader + 22} fill="#64748b" fontSize="9" textAnchor="middle">
                          Branch collapsed · select the header to expand
                        </text>
                      )}
                    </g>
                  ))}

                  {layout.edges.map((edge) => {
                    const from = edge.source === 'change:proposed' ? layout.rootRect : layout.positions.get(edge.source);
                    const to = layout.positions.get(edge.target);
                    if (!from || !to) return null;
                    const meta = graphStatus(edge.status);
                    const isSupport = edge.relationship === 'supported_by';
                    const isDirect = edge.source === 'change:proposed';
                    const isSelected = selectedEdge?.id === edge.id;
                    const isActive = !pathInfo || (pathInfo.nodes.has(edge.source) && pathInfo.nodes.has(edge.target));
                    const opacity = isSelected ? 1 : (isActive ? (isSupport ? 0.45 : 0.82) : 0.08);
                    const geometry = graphEdgeGeometry(from, to);
                    const relationship = String(edge.relationship_type || edge.relationship || 'relationship').replaceAll('_', ' ');
                    return (
                      <g
                        key={edge.id}
                        data-edge-id={edge.id}
                        data-line-style={edge.line_style || meta.lineStyle}
                        data-relationship-scope={isDirect ? 'direct' : 'indirect'}
                        data-graph-interactive="true"
                        role="button"
                        tabIndex={0}
                        aria-label={`${relationship} relationship from ${layout.nodeById.get(edge.source)?.label || 'proposed change'} to ${layout.nodeById.get(edge.target)?.label || edge.target}, ${edge.status}. Open evidence`}
                        onClick={() => selectEdge(edge)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            selectEdge(edge);
                          }
                        }}
                        className="cursor-pointer outline-none"
                      >
                        <title>{`${relationship}: ${edge.explanation || ''}`}</title>
                        <path d={geometry.d} fill="none" stroke="transparent" strokeWidth="14" />
                        <path
                          d={geometry.d}
                          fill="none"
                          stroke={meta.color}
                          strokeWidth={isSelected ? 2.6 : (isDirect ? 2 : 1.5)}
                          strokeDasharray={isSupport ? '3 5' : graphDashFor(edge.line_style || meta.lineStyle)}
                          markerEnd={`url(#graph-arrow-${GRAPH_STATUS_STYLES[edge.status] ? edge.status : 'unresolved'})`}
                          opacity={opacity}
                        />
                        {!isSupport && (
                          <text
                            x={geometry.labelX}
                            y={geometry.labelY}
                            fill="#cbd5e1"
                            fontSize="7.5"
                            textAnchor="middle"
                            stroke="#07090d"
                            strokeWidth="3"
                            paintOrder="stroke"
                            opacity={isActive ? 0.95 : 0.15}
                          >
                            {relationship}
                          </text>
                        )}
                      </g>
                    );
                  })}

                  {layout.rootRect && layout.root && (
                    <g
                      {...nodeInteractiveProps(layout.root, `Proposed change: ${layout.root.label}. Open scenario details`)}
                      data-graph-node="true"
                    >
                      <title>{layout.root.label}</title>
                      <rect x={layout.rootRect.x} y={layout.rootRect.y} width={layout.rootRect.w} height={layout.rootRect.h} rx="18" fill="url(#graph-root-fill)" stroke="#ee5796" strokeWidth="1.7" />
                      <rect x={layout.rootRect.x + 1} y={layout.rootRect.y + 1} width={layout.rootRect.w - 2} height={layout.rootRect.h - 2} rx="17" fill="none" stroke="rgba(238,135,169,0.20)" />
                      <text x={layout.rootRect.x + layout.rootRect.w / 2} y={layout.rootRect.y + 22} fill="#f9a8c3" fontSize="8.5" fontWeight="700" letterSpacing="1.6" textAnchor="middle">PROPOSED CHANGE</text>
                      <text x={layout.rootRect.x + layout.rootRect.w / 2} y={layout.rootRect.y + 42} fill="#ffffff" fontSize="11.5" fontWeight="600" textAnchor="middle">{graphShorten(layout.root.label, 62)}</text>
                      <text x={layout.rootRect.x + layout.rootRect.w / 2} y={layout.rootRect.y + 58} fill="#94a3b8" fontSize="8.5" textAnchor="middle">
                        {layout.counts.confirmed} confirmed · {layout.counts.inferred} inferred · {layout.counts.potential} potential · {layout.counts.unresolved} unresolved
                      </text>
                    </g>
                  )}

                  {layout.lanes.flatMap((lane) => (
                    lane.collapsed ? [] : lane.nodes.map((node) => {
                      const point = layout.positions.get(node.id);
                      if (!point) return null;
                      const meta = graphStatus(node.status);
                      const selected = selection?.type === 'node' && selection.id === node.id;
                      const matches = searchMatches?.has(node.id);
                      const dimmed = isDimmed(node.id);
                      const supported = node.kind === 'evidence'
                        || (node.relationship_supported !== false && layout.supportedIds.has(node.id));
                      const scope = !supported ? 'unresolved' : (node.related_to ? 'indirect' : 'direct');
                      const sourceName = node.citation?.documentName || node.citation?.filename || 'No source attached';
                      return (
                        <g
                          key={node.id}
                          {...nodeInteractiveProps(node, `${node.label}, ${node.status}. Open evidence`)}
                          data-graph-node="true"
                          data-node-id={node.id}
                          data-search-match={matches ? 'true' : 'false'}
                          data-relationship-scope={scope}
                        >
                          <title>{node.reason || `${node.label}: ${node.status}`}</title>
                          {(selected || matches) && (
                            <rect x={point.x - 4} y={point.y - 4} width={point.w + 8} height={point.h + 8} rx="15" fill="none" stroke={selected ? '#ee5796' : '#e2e8f0'} strokeWidth="2.2" opacity="0.9" />
                          )}
                          <rect x={point.x} y={point.y} width={point.w} height={point.h} rx="12" fill="#0e1015" stroke={meta.color} strokeWidth={selected ? 2 : 1.2} strokeDasharray={node.status === 'unverified' || node.status === 'unresolved' ? '4 4' : undefined} opacity={dimmed ? 0.28 : 1} />
                          <circle cx={point.x + 13} cy={point.y + 15} r="3" fill={meta.color} opacity={dimmed ? 0.28 : 1} />
                          <text x={point.x + 22} y={point.y + 18.5} fill="#f8fafc" fontSize="10" fontWeight="600" opacity={dimmed ? 0.45 : 1}>
                            {graphShorten(node.label, 25)}
                          </text>
                          <text x={point.x + 13} y={point.y + 37} fill={meta.color} fontSize="8.5" opacity={dimmed ? 0.45 : 1}>
                            {meta.label} · {entityTypeLabel(node.kind)}
                          </text>
                          <text x={point.x + 13} y={point.y + 52} fill="#7c8799" fontSize="8" opacity={dimmed ? 0.4 : 1}>
                            {graphShorten(sourceName, 27)}
                          </text>
                        </g>
                      );
                    })
                  ))}
                </g>
              </svg>
            </div>
          ) : (
            <div className="rounded-xl border border-border bg-black/20 p-5">
              <p className="text-sm leading-relaxed text-muted">
                {graph.empty_message || 'No dependency relationships or affected entities were returned for this analysis.'}
              </p>
            </div>
          )}
        </div>

        <aside className="min-w-0 space-y-3">
          <EvidenceInspector
            selection={selection}
            layout={layout}
            impactsById={impactsById}
            onEvidenceOpen={onEvidenceOpen}
            onClose={() => setSelection(null)}
          />
          <RiskSummaryPanel risk={analysis?.risk_assessment || {}} onEvidenceOpen={onEvidenceOpen} />
        </aside>
      </div>
    </div>
  );
};

const ImpactPropagationTree = ({ tree, onEvidenceOpen }) => {
  if (!tree) return null;
  const renderItems = (items) => items?.length ? (
    <ul className="ml-4 mt-2 border-l border-border pl-3 space-y-2">
      {items.map((item) => (
        <li key={item.id}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-white">{item.affected_item}</span>{statusBadge(item.status)}
            {item.citation && <button type="button" className="text-[0.8125rem] text-primary-light hover:text-white" onClick={() => onEvidenceOpen?.({ ...item.citation, evidence: item.evidence, chunk_text: item.evidence })}>View evidence</button>}
          </div>
          <p className="text-[0.8125rem] text-muted mt-1">{item.reason}</p>
        </li>
      ))}
    </ul>
  ) : <p className="text-[0.8125rem] text-muted mt-1">No supported items.</p>;
  return (
    <SectionCard icon={Network} title="Impact propagation tree" accent="text-glow">
      <p className="text-sm text-white">Proposed change: {tree.root?.label}</p>
      <div className="grid md:grid-cols-2 gap-4 mt-3">
        <div><p className="text-[0.8125rem] uppercase tracking-widest text-muted">Direct impacts</p>{renderItems(tree.direct_impacts)}</div>
        <div><p className="text-[0.8125rem] uppercase tracking-widest text-muted">Documented secondary relationships</p>{renderItems(tree.secondary_impacts)}</div>
      </div>
      {tree.potential_downstream_impacts?.length > 0 && <div className="mt-4"><p className="text-[0.8125rem] uppercase tracking-widest text-muted">Unresolved or potential items</p>{renderItems(tree.potential_downstream_impacts)}</div>}
      <p className="text-[0.8125rem] text-muted mt-3">{tree.note}</p>
    </SectionCard>
  );
};

const exportAnalysisJSON = (analysis) => {
  const jsonString = `data:text/json;charset=utf-8,${encodeURIComponent(
    JSON.stringify(analysis, null, 2)
  )}`;
  const link = document.createElement('a');
  link.href = jsonString;
  link.download = `change-impact-${analysis.analysis_id || 'analysis'}.json`;
  link.click();
  toast.success('Exported analysis to JSON');
};

const TOP_RISK_FACTOR_LIMIT = 3;
const TOP_ACTION_LIMIT = 3;

const topAssessedRiskFactors = (risk = {}) => (risk.risk_factors || [])
  .filter((factor) => factor.applicable && factor.assessment_status === 'assessed')
  .sort((a, b) => (Number(b.contribution) || 0) - (Number(a.contribution) || 0))
  .slice(0, TOP_RISK_FACTOR_LIMIT);

const unassessedRiskFactors = (risk = {}) => (risk.risk_factors || [])
  .filter((factor) => factor.applicable && factor.assessment_status !== 'assessed');

const graphSummaryFor = (analysis) => {
  const graph = analysis?.dependency_graph || {};
  const nodes = graph.nodes || [];
  const edges = graph.edges || [];
  const isEvidenceLink = (edge) => (edge.relationship || edge.relationship_type) === 'supported_by';
  const impactEdges = edges.filter((edge) => !isEvidenceLink(edge));
  const nodeCountsByKind = nodes.reduce((counts, node) => {
    const kind = node?.kind || 'unknown';
    counts[kind] = (counts[kind] || 0) + 1;
    return counts;
  }, {});
  const edgeCountsByRelationship = edges.reduce((counts, edge) => {
    const relationship = edge.relationship || edge.relationship_type || 'unknown';
    counts[relationship] = (counts[relationship] || 0) + 1;
    return counts;
  }, {});
  const statusCounts = graph.edge_status_counts || {};
  const countStatus = (status) => (
    Number.isFinite(statusCounts[status])
      ? statusCounts[status]
      : impactEdges.filter((edge) => (edge.status || 'unresolved') === status).length
  );
  return {
    nodeCount: nodes.length,
    edgeCount: edges.length,
    verified: Number.isFinite(graph.verified_edge_count)
      ? graph.verified_edge_count
      : countStatus('confirmed'),
    inferred: countStatus('inferred'),
    possible: countStatus('potential'),
    unresolved: countStatus('unresolved'),
    evidenceLinkCount: edges.filter(isEvidenceLink).length,
    nodeCountsByKind,
    edgeCountsByRelationship,
    countNote: graph.count_note
      || 'Counts are derived from the nodes and edges below. Total edges include evidence-support links; verified relationships exclude them.',
  };
};

const joinWithAnd = (items = []) => {
  const values = (items || []).filter(Boolean);
  if (values.length <= 1) return values[0] || '';
  if (values.length === 2) return `${values[0]} and ${values[1]}`;
  return `${values.slice(0, -1).join(', ')}, and ${values[values.length - 1]}`;
};

const GRAPH_LINK_EXPLANATIONS = {
  confirmed: 'verified by retrieved evidence',
  inferred: 'inferred from the evidence',
  potential: 'a possible effect only',
  unresolved: 'not supported by retrieved evidence',
  unverified: 'not supported by retrieved evidence',
};

// Explains the dependency graph in sentences: what the change reaches first,
// how the effect travels downstream, and which links still need validation.
const graphPlainLanguageFor = (analysis = {}) => {
  const graph = analysis.dependency_graph || {};
  const nodes = graph.nodes || [];
  const edges = graph.edges || [];
  const isEvidenceLink = (edge) => (edge.relationship || edge.relationship_type) === 'supported_by';
  const impactEdges = edges.filter((edge) => !isEvidenceLink(edge));
  const root = nodes.find((node) => node.kind === 'proposed_change' || node.id === 'change:proposed');
  const rootId = root?.id || 'change:proposed';
  const labelFor = (id) => nodes.find((node) => node.id === id)?.label || id;
  const entityNodes = nodes.filter((node) => node.id !== rootId && node.kind !== 'evidence');
  const directEdges = impactEdges.filter((edge) => edge.source === rootId);
  const downstreamEdges = impactEdges.filter((edge) => edge.source !== rootId);
  const summary = graphSummaryFor(analysis);
  const linkPhrase = (edge) => GRAPH_LINK_EXPLANATIONS[edge.status] || 'not verified';
  const sentences = [];

  if (!impactEdges.length) {
    sentences.push(nodes.length
      ? 'The proposed change is shown on its own: the retrieved evidence did not establish a relationship to another business entity.'
      : 'No dependency structure was produced, so the change cannot be traced to any business entity.');
    return { sentences };
  }

  sentences.push(
    `The graph starts at the proposed change and maps ${entityNodes.length} business ${entityNodes.length === 1 ? 'entity' : 'entities'} across ${impactEdges.length} documented ${impactEdges.length === 1 ? 'relationship' : 'relationships'}.`,
  );
  if (directEdges.length) {
    const direct = directEdges.slice(0, 3).map((edge) => `${labelFor(edge.target)} (${linkPhrase(edge)})`);
    const rest = directEdges.length > 3 ? ` and ${directEdges.length - 3} more` : '';
    sentences.push(`It connects directly to ${joinWithAnd(direct)}${rest}.`);
  } else {
    sentences.push('No relationship starts directly at the proposed change.');
  }
  if (downstreamEdges.length) {
    const downstream = downstreamEdges.slice(0, 3).map((edge) => (
      `${labelFor(edge.source)} → ${labelFor(edge.target)} (${linkPhrase(edge)})`
    ));
    const rest = downstreamEdges.length > 3
      ? `, plus ${downstreamEdges.length - 3} further downstream ${downstreamEdges.length - 3 === 1 ? 'link' : 'links'}`
      : '';
    sentences.push(`Downstream links then extend the change through ${downstream.join('; ')}${rest}.`);
  }
  const linkedIds = new Set(impactEdges.flatMap((edge) => [edge.source, edge.target]));
  const unlinked = entityNodes.filter((node) => !linkedIds.has(node.id));
  if (unlinked.length) {
    const names = joinWithAnd(unlinked.slice(0, 3).map((node) => node.label));
    sentences.push(
      `${names} ${unlinked.length === 1 ? 'is' : 'are'} listed without a documented relationship, so ${unlinked.length === 1 ? 'it stays' : 'they stay'} unresolved.`,
    );
  }
  const pendingValidation = Math.max(impactEdges.length - summary.verified, 0);
  sentences.push(
    `${summary.verified} of ${impactEdges.length} impact ${impactEdges.length === 1 ? 'relationship' : 'relationships'} ${summary.verified === 1 ? 'is' : 'are'} verified by retrieved evidence; ${pendingValidation === 0 ? 'none need validation' : `${pendingValidation} still ${pendingValidation === 1 ? 'needs' : 'need'} validation`}.`,
  );
  return { sentences };
};

const keyAffectedEntitiesFor = (analysis) => {
  const order = { confirmed: 0, inferred: 1, potential: 2, unresolved: 3 };
  return [...businessImpactsFor(analysis)].sort((a, b) => (
    (order[a.status] ?? 4) - (order[b.status] ?? 4)
  ));
};

const verificationLabel = (status) => {
  const label = status === 'confirmed' ? 'Verified' : String(status || 'unresolved').replaceAll('_', ' ');
  return label.charAt(0).toUpperCase() + label.slice(1);
};

const validationSubject = (text) => String(text || '')
  .toLowerCase()
  .replace(/^(?:sources disagree about|reconcile conflicting evidence):?\s*/, '')
  .replace(/\s+(?:is not assessed|could not be assessed|cannot be verified|must be validated before approval)\b.*$/, '')
  .replace(/[^a-z0-9]+/g, ' ')
  .trim();

const validationRequirementsFor = (analysis) => {
  const risk = analysis.risk_assessment || {};
  const assessment = analysis.decision_assessment || {};
  const items = [];
  const seen = new Set();
  const covered = new Set();
  const add = (text, covers = null) => {
    const clean = String(text || '').trim();
    if (!clean || seen.has(clean)) return;
    const subject = validationSubject(covers);
    if (subject && covered.has(subject)) return;
    seen.add(clean);
    if (subject) covered.add(subject);
    items.push(clean);
  };
  unassessedRiskFactors(risk).forEach((factor) => add(
    `${factor.name} is NOT ASSESSED — no supporting evidence was retrieved, so it is excluded from the score and is not zero risk.`,
    factor.name,
  ));
  (risk.unassessed_critical_factors || []).forEach((name) => {
    add(`${name} is NOT ASSESSED — no supporting evidence was retrieved, so it is excluded from the score and is not zero risk.`, name);
  });
  businessImpactsFor(analysis)
    .filter((impact) => impact.status !== 'confirmed')
    .forEach((impact) => add(
      `Validate the ${impact.status} relationship to ${impact.affected_item} before approval.`,
      impact.affected_item,
    ));
  canonicalConflictsFor(analysis).forEach((conflict) => {
    const subject = conflictReferenceFor(conflict);
    add(
      `Reconcile conflicting evidence${subject ? `: ${subject}` : ''}.`,
      conflict.label || conflict.topic,
    );
  });
  (analysis.key_risks || [])
    .filter((entry) => ['missing', 'conflicting'].includes(entry.category) || entry.status === 'unresolved')
    .forEach((entry) => add(
      `${entry.item} must be validated before approval.${entry.evidence_required ? ` Obtain: ${entry.evidence_required}` : ''}`,
      entry.item,
    ));
  (assessment.evidence_gaps || [])
    .filter((gap) => gap.status !== 'confirmed')
    .forEach((gap) => add(`${gap.item} must be validated before approval.`, gap.item));
  (assessment.scenario_assumptions_to_validate || []).forEach((item) => add(`Assumption to validate: ${item}`));
  (analysis.resource_conflicts?.missing_information || []).forEach((item) => add(item));
  const vendor = risk.vendor_context;
  if (vendor?.is_vendor_change) {
    if (vendor.notice_period?.status !== 'VERIFIED') {
      add('The contractual notice period is NOT VERIFIED in the retrieved evidence.');
    }
    if (vendor.dependencies_unverified) {
      add('Project dependencies are documented, but active consumption is not proven.');
    }
  }
  return items;
};

const exportAnalysisMarkdown = (analysis) => {
  const assessment = analysis.decision_assessment || {};
  const risk = analysis.risk_assessment || {};
  const displayLevel = String(riskDisplayLevel(risk) || 'NOT ASSESSED').toUpperCase();
  const displayScore = riskDisplayScore(risk);
  const partialAssessment = risk.assessment_completeness === 'partial' || risk.partial_assessment === true;
  const topFactors = topAssessedRiskFactors(risk);
  const graph = graphSummaryFor(analysis);
  const graphPlain = graphPlainLanguageFor(analysis);
  const entities = keyAffectedEntitiesFor(analysis);
  const actions = (analysis.action_checklist || []).slice(0, TOP_ACTION_LIMIT);
  const actionCount = (analysis.action_checklist || []).length;
  const validation = validationRequirementsFor(analysis);
  const coveragePercent = riskCoveragePercent(risk);
  const buckets = areaBucketsFor(analysis);
  const potentialAreas = [...buckets.inferred, ...buckets.unresolved];
  const breakdown = evidenceCategoryBreakdownFor(analysis);
  const conflicts = summaryConflictsFor(analysis);
  const gaps = summaryGapsFor(analysis, risk);
  const baseline = baselineStatusFor(analysis);
  const proposedChange = proposedChangeTextFor(analysis);
  const decisionCode = String(assessment.recommendation_code || 'INSUFFICIENT EVIDENCE').toUpperCase();
  const decisionTone = decisionToneFor(decisionCode);
  const decisionReason = decisionExplanation(assessment.recommendation, assessment.recommendation_code)
    || 'No evidence-based recommendation was produced.';
  const citationLabel = (citation) => (citation
    ? `${citation.documentName || citation.filename || 'Source'}${formatEvidenceLocation(citation) ? `, ${formatEvidenceLocation(citation)}` : ''}`
    : null);
  const mdLines = [
    '# Change Impact & Risk Analysis',
    `**Analysis ID:** ${analysis.analysis_id || 'N/A'}  `,
    `**Date:** ${new Date(analysis.created_at || Date.now()).toLocaleString()}  `,
    `**Decision:** ${assessment.recommendation_code || 'INSUFFICIENT EVIDENCE'} (human approval required)  `,
    '',
    '## Summary',
    plainLanguageSummaryFor(analysis),
    '',
    '## Proposed Change',
    proposedChange,
    `- **Baseline status:** ${baseline.label}`,
    ...(baseline.assumptions.length ? baseline.assumptions.map((item) => `- **Assumption to validate:** ${item}`) : []),
    '',
    '## Verified Business Impacts',
  ];
  if (buckets.verified.length) {
    buckets.verified.forEach((area) => mdLines.push(`- ${area.name} — ${verificationLabel(area.status)}`));
  } else {
    mdLines.push('No business impact is verified by retrieved evidence.');
  }
  mdLines.push(
    '',
    '## Potential Impacts Requiring Validation',
  );
  if (potentialAreas.length) {
    potentialAreas.forEach((area) => mdLines.push(`- ${area.name} — ${impactStatusLabel(area.status)}`));
  } else {
    mdLines.push('No inferred or unresolved relationship was reported.');
  }
  mdLines.push(
    '',
    '## Risk Summary',
    `- **Overall risk score:** ${riskScoreLabel(displayScore)}${displayScore === null || displayScore === undefined ? '' : ' / 100'}${partialAssessment ? ' (PARTIAL assessment)' : ''}`,
    `- **Risk level:** ${displayLevel}`,
    `- **Evidence confidence:** ${risk.evidence_confidence || 'NOT ASSESSED'}`,
    ...(coveragePercent === null
      ? []
      : [`- **Weight coverage:** ${coveragePercent}% of the applicable factor weight; the score is not total enterprise risk and not a probability of failure.`]),
    '',
    '### Top contributing risk factors',
  );
  if (topFactors.length) {
    topFactors.forEach((factor, index) => {
      mdLines.push(
        `${index + 1}. **${factor.name}** — contribution ${factor.contribution ?? 'NOT ASSESSED'} / 100; severity ${factorValue(factor.severity)}/5; likelihood ${factorValue(factor.likelihood)}/5; weight ${Math.round((factor.normalized_weight || 0) * 100)}%; evidence ${factor.evidence_support}${factor.citations?.[0] ? ` (${citationLabel(factor.citations[0])})` : ''}`,
      );
    });
  } else {
    mdLines.push('No applicable risk factor could be assessed from the retrieved evidence; no numeric score or risk band is shown.');
  }
  mdLines.push('', '### Validate before approval');
  if (validation.length) {
    validation.forEach((item) => mdLines.push(`- ${item}`));
  } else {
    mdLines.push('- No evidence gaps were reported. Human approval is still required before any action.');
  }
  mdLines.push(
    '',
    '## Dependency Graph Summary',
    `- **Total nodes:** ${graph.nodeCount}`,
    `- **Total edges:** ${graph.edgeCount}`,
    `- **Verified relationships:** ${graph.verified}`,
    `- **Inferred relationships:** ${graph.inferred}`,
    ...(graph.possible > 0 ? [`- **Possible relationships:** ${graph.possible}`] : []),
    ...(graph.unresolved > 0 ? [`- **Unresolved relationships:** ${graph.unresolved}`] : []),
    `- **Evidence links:** ${graph.evidenceLinkCount}`,
    '',
    '### How the graph is structured',
    ...graphPlain.sentences.map((sentence) => `- ${sentence}`),
    '',
    '### Key affected entities',
  );
  if (entities.length) {
    entities.forEach((entity) => mdLines.push(
      `- ${entity.affected_item} — ${entityTypeLabel(entity.impact_type)} — ${verificationLabel(entity.status)}${entity.confidence ? ` (${entity.confidence} confidence)` : ''}`,
    ));
  } else {
    mdLines.push('The retrieved evidence did not establish an impact on a business entity.');
  }
  mdLines.push(
    '',
    '## Evidence Gaps and Conflicts',
    `- **Missing evidence:** ${categoryCountLabel(breakdown.missing.count)}`,
    `- **Conflicting evidence:** ${categoryCountLabel(breakdown.conflicting.count)}`,
    `- **Assumptions requiring validation:** ${categoryCountLabel(breakdown.assumptions.count)}`,
    `- **Inferred relationships:** ${categoryCountLabel(breakdown.inferred.count)}`,
    `- **Unresolved relationships:** ${categoryCountLabel(breakdown.unresolved.count)}`,
    '',
    '### Conflicting evidence',
  );
  if (conflicts.length) {
    conflicts.forEach((item) => mdLines.push(`- ${item}`));
  } else {
    mdLines.push('- None reported.');
  }
  mdLines.push('', '### Missing evidence');
  if (gaps.length) {
    gaps.forEach((item) => mdLines.push(`- ${item}`));
  } else {
    mdLines.push('- None reported.');
  }
  mdLines.push('', '## Recommended Actions');
  if (actions.length) {
    actions.forEach((action, index) => {
      const linkedImpact = entities.find((impact) => action.impact_ids?.includes(impact.id));
      const citation = linkedImpact?.source_citation || linkedImpact?.citation;
      mdLines.push(
        `${index + 1}. **${action.action}**`,
        `   - Priority: ${action.priority ? action.priority : 'not stated in result'}`,
        `   - Why: ${action.rationale}`,
        `   - Owner: ${action.owner_evidence ? `${action.owner || 'Owner named in evidence'} (evidence: ${action.owner_evidence})` : 'Not established by evidence — validate before approval.'}`,
        ...(citation ? [`   - Evidence: ${citationLabel(citation)}`] : []),
      );
    });
  } else {
    mdLines.push('No actions were generated; human review of the evidence gaps is required.');
  }
  if (actionCount > actions.length) {
    mdLines.push('', `_Showing the first ${actions.length} of ${actionCount} prioritized actions; the complete list is in the JSON export._`);
  }
  mdLines.push(
    '',
    '## Final Decision',
    `- **Decision:** ${decisionCode} — ${decisionTone.label}`,
    `- **Reason:** ${decisionReason}`,
    '- Human approval is required before any action.',
    '',
    '_Advisory analysis. Human approval is required before any action._',
  );

  const blob = new Blob([mdLines.join('\n')], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `change-impact-${analysis.analysis_id || 'analysis'}.md`;
  link.click();
  URL.revokeObjectURL(url);
  toast.success('Exported analysis to Markdown');
};

const exportComparisonJSON = (comparison) => {
  const jsonString = `data:text/json;charset=utf-8,${encodeURIComponent(
    JSON.stringify(comparison, null, 2)
  )}`;
  const link = document.createElement('a');
  link.href = jsonString;
  link.download = `scenario-comparison-${Date.now()}.json`;
  link.click();
  toast.success('Exported comparison to JSON');
};

const ImpactTable = ({ impacts, onEvidenceOpen }) => {
  if (!impacts?.length) {
    return (
      <p className="text-sm text-muted">No impacts were derived from the retrieved evidence.</p>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="text-[0.8125rem] uppercase tracking-widest text-muted border-b border-border">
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
              <td className="py-3.5 pr-4 font-medium text-white whitespace-nowrap">{impact.affected_item}</td>
              <td className="py-3.5 pr-4 capitalize text-secondary-text">{impact.impact_type}</td>
              <td className="py-3.5 pr-4">{statusBadge(impact.status)}</td>
              <td className="py-3.5 pr-4">
                <span className="capitalize text-secondary-text">{impact.confidence}</span>
                <p className="text-[0.8125rem] text-muted mt-0.5 max-w-[180px]">{impact.confidence_reason}</p>
              </td>
              <td className="py-3.5 pr-4 text-secondary-text max-w-[220px]">{impact.reason}</td>
              <td className="py-3.5 pr-4 text-muted max-w-[260px]">
                {impact.evidence || <span className="italic">none retrieved</span>}
              </td>
              <td className="py-3.5 pr-4">
                {impact.source_citation ? (
                  <CitationCard
                    citation={{ ...impact.source_citation, evidence: impact.evidence, chunk_text: impact.evidence }}
                    index={0}
                    allCitations={[{ ...impact.source_citation, evidence: impact.evidence, chunk_text: impact.evidence }]}
                    onOpen={(citation) => onEvidenceOpen?.(citation)}
                  />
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

const RiskPanel = ({ risk, onEvidenceOpen }) => {
  const counts = Object.entries(risk.status_counts || {});
  const maxCount = Math.max(1, ...counts.map(([, count]) => Number(count) || 0));
  const barColors = {
    confirmed: 'bg-success', inferred: 'bg-glow', potential: 'bg-white/30', unresolved: 'bg-error',
  };
  return (
    <SectionCard icon={Scale} title="Risk assessment" accent="text-glow">
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <span className="text-3xl font-semibold text-white tabular-nums">{riskScoreLabel(riskDisplayScore(risk))}</span>
        {riskBadge(riskDisplayLevel(risk))}
      </div>
      <p className="text-[0.8125rem] text-secondary-text mb-2">Evidence confidence: <span className="capitalize">{risk.evidence_confidence || 'not assessed'}</span></p>
      {counts.length > 0 && (
        <div className="mb-3 space-y-2" aria-label="Evidence status breakdown">
          {counts.map(([status, count]) => (
            <div key={status} className="grid grid-cols-[92px_1fr_24px] items-center gap-2">
              <span className="text-[0.8125rem] text-secondary-text capitalize">{status}</span>
              <div className="h-2 rounded-full bg-white/[0.06] overflow-hidden" role="img" aria-label={`${status}: ${count}`}>
                <div className={`h-full rounded-full ${barColors[status] || 'bg-white/30'}`} style={{ width: `${Math.min(100, (Number(count) / maxCount) * 100)}%` }} />
              </div>
              <span className="text-[0.8125rem] text-secondary-text text-right tabular-nums">{count}</span>
            </div>
          ))}
        </div>
      )}
      <p className="text-[0.8125rem] text-muted font-mono leading-relaxed mb-3">{risk.formula}</p>
      <p className="text-[0.8125rem] text-secondary-text">{risk.note}</p>
      {risk.evidence_uncertainty?.note && <p className="text-[0.8125rem] text-muted mt-2">{risk.evidence_uncertainty.note}</p>}
      {!!risk.contributions?.length && (
        <div className="mt-3 border-t border-border pt-2 space-y-1">
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Supported risk factors</p>
          {risk.contributions.map((factor) => (
            <button key={factor.impact_id} type="button"
              onClick={() => factor.citation && onEvidenceOpen?.({ ...factor.citation, evidence: factor.evidence, chunk_text: factor.evidence })}
              className="w-full flex justify-between gap-3 text-left text-[0.8125rem] text-secondary-text hover:text-white"
              title={factor.citation ? 'Open supporting evidence' : 'No source citation attached'}>
              <span>{factor.affected_item}</span><span className="tabular-nums">+{factor.contribution}</span>
            </button>
          ))}
        </div>
      )}
    </SectionCard>
  );
};

const ActionChecklist = ({ actions, impacts = [], onEvidenceOpen }) => (
  <SectionCard icon={ListChecks} title="Prioritized action checklist" accent="text-success">
    <ol className="space-y-2.5">
      {actions.map((action) => (
        <li key={action.id} className="flex gap-2.5">
          <CheckCircle2 className="w-3.5 h-3.5 text-success mt-0.5 shrink-0" />
          <div>
            <p className="text-sm text-white">{action.action}</p>
            <p className="text-[0.8125rem] text-muted mt-0.5">
              {action.rationale} · Owner:{' '}
              <span className="text-secondary-text">
                {action.owner_evidence
                  ? `${action.owner || 'Owner named in evidence'} (from evidence: ${action.owner_evidence})`
                  : 'Not established by evidence'}
              </span>
            </p>
            {action.impact_ids?.length > 0 && (
              <button type="button" className="text-[0.8125rem] text-primary-light hover:text-white mt-1"
                onClick={() => {
                  const linked = impacts.find((impact) => action.impact_ids.includes(impact.id));
                  if (linked?.citation) onEvidenceOpen?.({ ...linked.citation, evidence: linked.evidence, chunk_text: linked.evidence });
                }}>
                Open linked evidence
              </button>
            )}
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
        <p className="text-[0.8125rem] uppercase tracking-widest text-error mb-1">Conflicting evidence</p>
        {conflicts.map((conflict, index) => (
          <p key={index} className="text-sm text-secondary-text">
            {conflict.sources.join(' ↔ ')} disagree on: {conflict.label || conflict.description || conflict.topic}
          </p>
        ))}
      </div>
    ) : null}
    <ul className="space-y-1.5">
      {limitations.map((limitation, index) => (
        <li key={index} className="text-sm text-secondary-text leading-relaxed">• {limitation}</li>
      ))}
    </ul>
  </SectionCard>
);

const ApprovalBanner = () => (
  <div className="flex items-start gap-3 p-4 rounded-2xl bg-primary/10 border border-primary/30">
    <ShieldAlert className="w-5 h-5 text-primary shrink-0 mt-0.5" />
    <div>
      <p className="text-[0.9375rem] font-medium text-white">Human approval required</p>
      <p className="text-sm text-secondary-text mt-0.5">
        This analysis is advisory only. Nothing was modified and no external actions were
        taken. Any policy, record, document, permission, or system change requires explicit
        human approval.
      </p>
    </div>
  </div>
);

const ExecutiveSummary = ({ summary }) => {
  if (!summary) return null;
  const consequences = (summary.business_consequences || []).filter(Boolean);
  const conditions = (summary.conditions_before_approval || []).filter(Boolean);
  return (
    <section aria-labelledby="cia-executive-summary" className="glass-card p-5 sm:p-6 rounded-2xl border border-primary/25">
      <h2 id="cia-executive-summary" className="text-[1.375rem] font-semibold text-white">Final Executive Summary</h2>
      <div className="mt-3 space-y-4">
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Overall assessment</p>
          <p className="mt-1 text-sm leading-relaxed text-secondary-text">{summary.overall_assessment}</p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Final decision</p>
            <p className="mt-1 text-[1.0625rem] font-semibold text-white">{summary.final_decision || 'INSUFFICIENT EVIDENCE'}</p>
          </div>
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Main reason</p>
            <p className="mt-1 text-sm leading-relaxed text-secondary-text">{summary.main_reason}</p>
          </div>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Business consequences</p>
          <ul className="mt-1 space-y-1">
            {(consequences.length ? consequences : ['No confirmed business consequence can be stated from the available evidence.'])
              .map((item, index) => (
                <li key={`${item}-${index}`} className="text-sm leading-relaxed text-secondary-text">• {item}</li>
              ))}
          </ul>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Risk assessment</p>
          <p className="mt-1 text-sm leading-relaxed text-secondary-text">{summary.risk_assessment}</p>
        </div>
        <div>
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Conditions before approval</p>
          <ol className="mt-1 list-decimal space-y-1 pl-5">
            {(conditions.length ? conditions : ['Review the evidence gaps and obtain recorded human approval before acting.'])
              .map((item, index) => (
                <li key={`${item}-${index}`} className="text-sm leading-relaxed text-secondary-text">{item}</li>
              ))}
          </ol>
        </div>
        <div className="rounded-xl border border-primary/25 bg-primary/[0.06] p-3">
          <p className="text-[0.8125rem] uppercase tracking-widest text-primary-light">Management conclusion</p>
          <p className="mt-1 text-sm leading-relaxed text-white">{summary.management_conclusion}</p>
        </div>
      </div>
    </section>
  );
};

const VendorContext = ({ vendor, onEvidenceOpen }) => {
  if (!vendor?.is_vendor_change) return null;
  const notice = vendor.notice_period || {};
  const disruption = vendor.operational_disruption || {};
  const displayValue = (value) => String(value || 'not_assessed').replaceAll('_', ' ').toUpperCase();
  return (
    <div className="mt-4 rounded-xl border border-border bg-white/[0.03] p-3" aria-label="Vendor termination context">
      <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Vendor termination context</p>
      <dl className="mt-2 grid gap-3 sm:grid-cols-2">
        <div>
          <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Confirmed service scope</dt>
          <dd className="mt-0.5 text-sm leading-relaxed text-secondary-text">
            {vendor.confirmed_service_scope || vendor.service_scope || 'Not established in the retrieved contract.'}
          </dd>
        </div>
        <div>
          <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Operational disruption</dt>
          <dd className="mt-0.5 text-sm leading-relaxed text-secondary-text">
            <span className="font-semibold text-white">{displayValue(disruption.status)}</span>
            {disruption.potential_consequence ? ` — ${disruption.potential_consequence}` : ''}
          </dd>
        </div>
        <div>
          <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Contractual notice period</dt>
          <dd className="mt-0.5 text-sm leading-relaxed text-secondary-text">
            {notice.status === 'VERIFIED' ? (
              <>
                <span className="font-semibold text-white">{notice.duration}</span>
                {notice.clause ? ` — ${notice.clause}` : ''}
                {(notice.source || notice.location) ? ` (source: ${[notice.source, notice.location].filter(Boolean).join(', ')})` : ''}
                {notice.evidence_excerpt && (
                  <span className="mt-1 block text-[0.8125rem] text-muted">“{notice.evidence_excerpt}”</span>
                )}
                {notice.citation && (
                  <InlineEvidenceLink citation={notice.citation} evidence={notice.evidence_excerpt} onEvidenceOpen={onEvidenceOpen} />
                )}
              </>
            ) : (
              <>
                <span className="font-semibold text-white">NOT VERIFIED</span>
                {notice.note ? ` — ${notice.note}` : ''}
              </>
            )}
          </dd>
        </div>
        <div>
          <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Project dependencies</dt>
          <dd className="mt-0.5 text-sm leading-relaxed text-secondary-text">
            {vendor.project_links?.length
              ? `Documented links: ${vendor.project_links.join(', ')}. Active consumption is not proven.`
              : 'NOT FOUND IN RETRIEVED EVIDENCE — not confirmation that no dependency exists.'}
          </dd>
        </div>
      </dl>
    </div>
  );
};

const DecisionAssessment = ({ assessment, onEvidenceOpen }) => {
  if (!assessment) return null;
  const tone = assessment.evidence_sufficiency === 'strong'
    ? 'text-success'
    : assessment.evidence_sufficiency === 'conflicting'
      ? 'text-error'
      : 'text-glow';
  return (
    <SectionCard icon={Scale} title="Decision readiness" accent={tone}>
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className={`text-sm font-semibold capitalize ${tone}`}>
            {String(assessment.outcome || '').replaceAll('_', ' ')}
          </span>
          {assessment.recommendation_code && <span className="px-2 py-1 rounded-full border border-border bg-white/[0.04] text-[0.8125rem] font-medium text-white">{assessment.recommendation_code}</span>}
          <span className="text-[0.8125rem] text-muted">
            Evidence: {assessment.evidence_sufficiency}
          </span>
        </div>
        <p className="text-sm text-secondary-text leading-relaxed">{assessment.recommendation}</p>
        {assessment.verified_findings?.length > 0 && (
          <div>
            <p className="text-[0.8125rem] uppercase tracking-widest text-muted mb-1">Verified findings</p>
            <ul className="space-y-1">
              {assessment.verified_findings.map((finding, index) => (
                <li key={`${finding.item}-${index}`} className="text-sm text-secondary-text">
                  <span className="text-white">{finding.item}</span>: {finding.reason}{' '}
                  {finding.citation?.documentName && (
                    <button type="button" className="text-muted hover:text-white" onClick={() => onEvidenceOpen?.({ ...finding.citation, evidence: finding.evidence, chunk_text: finding.evidence })}>[{finding.citation.documentName}{finding.citation.location ? `, ${finding.citation.location}` : ''}]</button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {assessment.evidence_gaps?.length > 0 && (
          <div>
            <p className="text-[0.8125rem] uppercase tracking-widest text-muted mb-1">Evidence to verify</p>
            <ul className="space-y-1">
              {assessment.evidence_gaps.map((gap, index) => (
                <li key={`${gap.item}-${index}`} className="text-sm text-secondary-text">
                  <span className="text-white">{gap.item}</span> · {gap.status}: {gap.reason}
                </li>
              ))}
            </ul>
          </div>
        )}
        {assessment.scenario_assumptions_to_validate?.length > 0 && (
          <p className="text-sm text-secondary-text">
            Validate scenario assumptions: {assessment.scenario_assumptions_to_validate.join(' · ')}
          </p>
        )}
        <p className="text-[0.8125rem] text-muted">
          Feasibility is not established. Authorized human review is required.
        </p>
      </div>
    </SectionCard>
  );
};

const ResourceConflictPanel = ({ analysis }) => {
  const resource = analysis?.resource_conflicts;
  if (!resource || resource.status === 'NOT APPLICABLE') return null;
  return (
    <SectionCard icon={Users} title="Resource conflict analysis" accent={resource.status === 'POTENTIAL CONFLICT' ? 'text-glow' : 'text-error'}>
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <span className="text-sm font-semibold text-white">{resource.status}</span>
        {resource.records?.map((record, index) => <span key={`${record.employee_id}-${index}`} className="text-[0.8125rem] text-muted">{record.employee_id || record.employee_name || 'Employee'}{record.project ? ` · ${record.project}` : ''}{record.allocation_percent != null ? ` · ${record.allocation_percent}%` : ''}</span>)}
      </div>
      <p className="text-sm text-secondary-text">{resource.explanation}</p>
      {resource.missing_information?.length > 0 && <ul className="mt-2 space-y-1">{resource.missing_information.map((item, i) => <li key={i} className="text-[0.8125rem] text-muted">• {item}</li>)}</ul>}
    </SectionCard>
  );
};

const EvidenceSources = ({ sources, onEvidenceOpen }) => {
  if (!sources?.length) return null;
  return (
    <SectionCard icon={FileText} title="Supporting evidence sources" accent="text-glow">
      <p className="text-[0.8125rem] text-muted mb-3">These are retrieved sources, not separate affected business entities or risk factors.</p>
      <div className="grid sm:grid-cols-2 gap-2">
        {sources.map((source) => (
          <div key={source.id} className="p-3 rounded-xl bg-white/[0.03] border border-border">
            <p className="text-sm text-white">{source.citation?.documentName || source.affected_item}</p>
            <p className="text-[0.8125rem] text-muted mt-1">{source.evidence || source.reason}</p>
            {source.citation && <CitationCard citation={{ ...source.citation, evidence: source.evidence, chunk_text: source.evidence }} onOpen={onEvidenceOpen} allCitations={[source.citation]} />}
          </div>
        ))}
      </div>
    </SectionCard>
  );
};

const formatEvidenceLocation = (citation = {}) => (
  citation.location
  || (citation.sheet && citation.row != null ? `${citation.sheet}, Row ${citation.row}` : null)
  || (citation.row != null ? `Row ${citation.row}` : null)
  || (citation.pageNumber || citation.page ? `Page ${citation.pageNumber || citation.page}` : null)
  || (citation.line_start ? `Lines ${citation.line_start}${citation.line_end ? `–${citation.line_end}` : ''}` : null)
);

const InlineEvidenceLink = ({ citation, evidence, onEvidenceOpen }) => {
  if (!citation) return null;
  const name = citation.documentName || citation.filename || 'Source';
  const location = formatEvidenceLocation(citation);
  return (
    <button
      type="button"
      className="ml-1 inline text-[0.8125rem] text-primary-light underline decoration-primary/40 underline-offset-2 hover:text-white"
      aria-label={`Open source ${name}${location ? `, ${location}` : ''}`}
      onClick={() => onEvidenceOpen?.({ ...citation, evidence, chunk_text: evidence })}
    >
      [{name}{location ? `, ${location}` : ''}]
    </button>
  );
};

const supportingSources = (impact) => {
  const listed = (impact.supporting_sources || []).filter((source) => source?.citation || source?.documentName || source?.filename);
  if (listed.length) return listed;
  const citation = impact.source_citation || impact.citation;
  if (!citation) return [];
  return [{
    documentName: citation.documentName || citation.filename,
    filename: citation.filename || citation.documentName,
    location: formatEvidenceLocation(citation),
    excerpt: impact.evidence_excerpt || null,
    citation,
  }];
};

const ImpactCard = ({ impact, onEvidenceOpen }) => {
  const Icon = TYPE_ICONS[impact.impact_type] || CircleDot;
  const sources = supportingSources(impact);
  const known = impact.what_is_known || impact.reason;
  const meaning = impact.what_this_means || impact.business_consequence || impact.display_reason || impact.reason;
  const consequence = impact.business_consequence && impact.business_consequence !== meaning
    ? impact.business_consequence
    : null;
  const missing = uniqueItems(impact.missing_information?.length
    ? impact.missing_information
    : impact.unresolved_assumptions || []);
  return (
    <article className="rounded-2xl border border-border bg-white/[0.02] p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted" />
          <div className="min-w-0">
            <h3 className="truncate text-[1.0625rem] font-semibold text-white" title={impact.affected_item}>
              <span className="mr-1.5 text-[0.8125rem] font-normal text-muted">#{impact.id}</span>
              {impact.affected_item}
            </h3>
            <p className="mt-0.5 text-[0.8125rem] uppercase tracking-widest text-muted">
              {entityTypeLabel(impact.impact_type)}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {statusBadge(impact.status)}
          {impact.confidence && (
            <span className="text-[0.8125rem] capitalize text-muted">confidence: {impact.confidence}</span>
          )}
        </div>
      </div>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <div className="rounded-xl border border-border/60 bg-black/20 p-3">
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">What is known</p>
          <p className="mt-1 text-sm leading-relaxed text-secondary-text">{known}</p>
        </div>
        <div className="rounded-xl border border-border/60 bg-black/20 p-3">
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">What this means</p>
          <p className="mt-1 text-sm leading-relaxed text-secondary-text">{meaning}</p>
        </div>
      </div>
      {consequence && (
        <div className="mt-3">
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Business consequence</p>
          <p className="mt-1 text-sm leading-relaxed text-secondary-text">{consequence}</p>
        </div>
      )}
      <div className="mt-3">
        <p className="text-[0.8125rem] uppercase tracking-widest text-muted">What is missing</p>
        {missing.length ? (
          <ul className="mt-1 space-y-1">
            {missing.map((item, index) => (
              <li key={`${item}-${index}`} className="text-sm leading-relaxed text-secondary-text">• {item}</li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-muted">No further evidence gap was identified for this entity.</p>
        )}
      </div>
      <details className="mt-3 rounded-xl border border-border/60 bg-black/20">
        <summary className="cursor-pointer px-3 py-2 text-[0.8125rem] font-medium text-primary-light hover:text-white">
          Supporting source{sources.length === 1 ? '' : `s`} ({sources.length || 0})
        </summary>
        <div className="space-y-2 border-t border-border/60 px-3 py-2">
          {sources.length ? sources.map((source, index) => {
            const citation = source.citation || source;
            const name = source.documentName || source.filename || 'Source';
            const location = source.location || formatEvidenceLocation(citation);
            const excerpt = source.excerpt || (index === 0 ? impact.evidence_excerpt : null);
            return (
              <div key={`${name}-${location || 'source'}-${index}`} className="text-[0.8125rem] text-secondary-text">
                <span className="text-white">{name}</span>
                {location ? <span className="text-muted"> · {location}</span> : null}
                {excerpt ? <p className="mt-0.5 line-clamp-2 text-[0.8125rem] text-muted">{excerpt}</p> : null}
                <InlineEvidenceLink
                  citation={{ ...citation, location: citation.location || location }}
                  evidence={excerpt || impact.evidence}
                  onEvidenceOpen={onEvidenceOpen}
                />
              </div>
            );
          }) : <p className="text-[0.8125rem] text-muted italic">No supporting source was retrieved for this entity.</p>}
        </div>
      </details>
    </article>
  );
};

const ImpactAnalysis = ({ impacts, onEvidenceOpen }) => {
  if (!impacts?.length) {
    return (
      <p className="mt-3 text-sm leading-relaxed text-secondary-text">
        The retrieved material did not establish an impact on a business entity. Evidence gaps are identified below.
      </p>
    );
  }
  return (
    <div className="mt-3 space-y-3">
      {impacts.map((impact) => (
        <ImpactCard key={`${impact.id}-${impact.affected_item}`} impact={impact} onEvidenceOpen={onEvidenceOpen} />
      ))}
    </div>
  );
};

const uniqueItems = (items) => [...new Set((items || []).filter(Boolean).map((item) => String(item).trim()).filter(Boolean))];

const decisionExplanation = (recommendation, code) => {
  if (!recommendation) return 'No evidence-based recommendation was produced.';
  if (!code) return recommendation;
  const escaped = code.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return recommendation.replace(new RegExp(`^${escaped}\\.\\s*`), '');
};

const factorValue = (value) => (value === null || value === undefined ? '—' : value);

const riskDisplayLevel = (risk = {}) => (
  risk.display_level !== undefined ? risk.display_level : risk.level
);

const riskDisplayScore = (risk = {}) => {
  if (risk.score_assessable === false) return null;
  return risk.display_score !== undefined ? risk.display_score : risk.score;
};

const riskScoreLabel = (score) => (score === null || score === undefined ? 'NOT ASSESSED' : score);

const supportBadge = (factor) => {
  if (!factor || factor.assessment_status !== 'assessed') {
    return <span className="px-2 py-0.5 rounded-full text-[0.8125rem] font-medium border bg-white/5 text-muted border-border">NOT ASSESSED</span>;
  }
  const tone = factor.evidence_support === 'verified'
    ? 'bg-success/15 text-success border-success/30'
    : factor.evidence_support === 'partial'
      ? 'bg-glow/15 text-glow border-glow/30'
      : 'bg-error/10 text-error border-error/30';
  return <span className={`px-2 py-0.5 rounded-full text-[0.8125rem] font-medium capitalize border ${tone}`}>{factor.evidence_support}</span>;
};

const KEY_RISK_GROUPS = [
  ['confirmed', 'Confirmed risks'],
  ['potential', 'Potential impacts'],
  ['missing', 'Missing information'],
  ['conflicting', 'Conflicting evidence'],
];

const SOURCE_FILENAME_RE = /\.(pdf|docx?|xlsx?|pptx?|md|csv|txt|json|rtf|odt|ods|odp|png|jpe?g|gif|svg)$/i;

const businessImpactsFor = (analysis) => (analysis.impact_table || []).filter((row) => (
  row.item_kind !== 'evidence_source'
  && !SOURCE_FILENAME_RE.test(String(row.affected_item || '').trim())
));

const backendKeyRiskGroups = (analysis) => {
  const groups = { confirmed: [], potential: [], missing: [], conflicting: [] };
  (analysis.key_risks || []).forEach((entry) => {
    const category = groups[entry.category] ? entry.category : 'missing';
    const text = [entry.item, entry.reason].filter(Boolean).join(': ');
    if (!text) return;
    if (!groups[category].some((item) => item.text === text)) {
      groups[category].push({ text, citation: entry.citation || null });
    }
  });
  return groups;
};

const hasAnyRisk = (groups) => Object.values(groups).some((items) => items.length > 0);

const buildKeyRisks = (analysis, assessment, risk) => {
  const groups = { confirmed: [], potential: [], missing: [], conflicting: [] };
  const add = (category, text, citation = null) => {
    const clean = String(text || '').trim();
    if (!clean) return;
    if (!groups[category].some((item) => item.text === clean)) {
      groups[category].push({ text: clean, citation });
    }
  };
  (analysis.evidence?.conflicts || []).forEach((conflict) => {
    add('conflicting', `${conflict.label || conflict.description || conflict.topic}: ${(conflict.sources || []).join(' and ')} disagree.`);
  });
  (risk.risk_factors || [])
    .filter((factor) => factor.applicable && factor.assessment_status === 'assessed'
      && factor.evidence_support === 'verified' && factor.contribution > 0)
    .forEach((factor) => add('confirmed', `${factor.name}: ${factor.explanation}`, factor.citations?.[0] || null));
  businessImpactsFor(analysis).forEach((impact) => {
    const citation = impact.source_citation || impact.citation;
    const explanation = impact.display_reason || impact.reason;
    if (['inferred', 'potential'].includes(impact.status)) {
      add('potential', `${impact.affected_item} (${impact.status}): ${explanation}`, citation);
    } else if (impact.status === 'unresolved') {
      add('missing', `${impact.affected_item} cannot be verified: ${explanation}`, citation);
    }
  });
  (risk.risk_factors || [])
    .filter((factor) => factor.applicable && factor.assessment_status !== 'assessed')
    .forEach((factor) => add(
      'missing',
      `${factor.name} is NOT ASSESSED: ${(factor.missing_information || []).join('; ') || factor.explanation || 'no evidence establishes it.'}`,
      factor.citations?.[0] || null,
    ));
  (assessment.evidence_gaps || []).forEach((gap) => add(
    'missing', `${gap.item}: ${gap.reason}`, gap.citation || null,
  ));
  (analysis.resource_conflicts?.missing_information || []).forEach((item) => add('missing', item));
  return groups;
};

const DECISION_TONE_STYLES = {
  PROCEED: {
    badge: 'bg-success/15 text-success border-success/30',
    dot: 'bg-success',
    node: 'border-success/30 bg-success/10 text-success',
    label: 'Cleared to proceed',
  },
  'PROCEED WITH MITIGATION': {
    badge: 'bg-primary/20 text-primary border-primary/30',
    dot: 'bg-primary',
    node: 'border-primary/30 bg-primary/10 text-primary',
    label: 'Proceed with mitigation',
  },
  'DEFER PENDING VALIDATION': {
    badge: 'bg-glow/15 text-glow border-glow/30',
    dot: 'bg-glow',
    node: 'border-glow/30 bg-glow/10 text-glow',
    label: 'Defer until validation completes',
  },
  'DO NOT PROCEED': {
    badge: 'bg-error/15 text-error border-error/30',
    dot: 'bg-error',
    node: 'border-error/30 bg-error/10 text-error',
    label: 'Do not proceed',
  },
  'INSUFFICIENT EVIDENCE': {
    badge: 'bg-white/5 text-muted border-border',
    dot: 'bg-muted',
    node: 'border-border bg-white/[0.04] text-muted',
    label: 'Insufficient evidence',
  },
};

const decisionToneFor = (code) => (
  DECISION_TONE_STYLES[String(code || '').toUpperCase()] || DECISION_TONE_STYLES['INSUFFICIENT EVIDENCE']
);

const PROPOSED_CHANGE_FALLBACK = 'Document comparison submitted for review.';

const proposedChangeTextFor = (analysis = {}) => {
  const scenario = String(analysis.scenario || '').trim();
  if (scenario) return scenario;
  const changes = (analysis.extracted?.changes || []).filter(Boolean);
  return changes.length ? changes.join(' ') : PROPOSED_CHANGE_FALLBACK;
};

const IMPACT_STATUS_LABELS = {
  confirmed: 'Verified',
  inferred: 'Likely',
  potential: 'Possible',
  unresolved: 'Needs validation',
  unverified: 'Needs validation',
};

const impactStatusLabel = (status) => IMPACT_STATUS_LABELS[status] || IMPACT_STATUS_LABELS.unresolved;

const summaryAreasFor = (analysis = {}) => {
  const source = keyAffectedEntitiesFor(analysis);
  const rows = source.length ? source : (analysis.business_impacts || []);
  const seen = new Set();
  return rows.reduce((areas, row) => {
    const name = String(row.affected_item || row.item || '').trim();
    if (!name || seen.has(name.toLowerCase())) return areas;
    seen.add(name.toLowerCase());
    areas.push({ name, type: row.impact_type, status: row.status || 'unresolved' });
    return areas;
  }, []);
};

const conflictClassFor = (conflict) => String(conflict?.conflict_class || 'genuine').toLowerCase();

// One canonical record per genuine conflict. Compatible, complementary and
// unresolved differences never count as conflicting evidence, and duplicate
// records are referenced by the same id instead of being rendered again.
const canonicalConflictsFor = (analysis = {}) => {
  const seen = new Set();
  return (analysis.evidence?.conflicts || []).filter((conflict) => {
    if (!conflict) return false;
    if (typeof conflict === 'string') {
      if (seen.has(conflict)) return false;
      seen.add(conflict);
      return true;
    }
    if (conflictClassFor(conflict) !== 'genuine') return false;
    const key = conflict.canonical_conflict_id
      || conflict.conflict_id
      || conflict.topic_key
      || conflict.description
      || conflict.topic;
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
};

const summaryConflictText = (conflict) => {
  if (typeof conflict === 'string') return conflict;
  // Grounded descriptions already name the documents, values and pages.
  if (conflict?.description) return String(conflict.description).trim();
  const subject = conflictSubjectFor(conflict);
  if (!subject) return null;
  const sources = (conflict.sources || []).filter(Boolean);
  return sources.length >= 2 ? `${subject} — ${sources.slice(0, 2).join(' vs ')}` : subject;
};

const summaryConflictsFor = (analysis = {}) => uniqueItems(
  canonicalConflictsFor(analysis).map(summaryConflictText),
);

// Concise reference used in the summary and decision sections; the canonical
// record with its excerpts is rendered once under Evidence Gaps and Conflicts.
const conflictReferenceFor = (conflict) => {
  if (typeof conflict === 'string') return conflict;
  const label = String(conflict.label || conflict.topic_label || '').trim();
  if (label) return label;
  const topic = String(conflict.topic || '').trim();
  const sources = (conflict.sources || []).filter(Boolean);
  if (topic) {
    return sources.length >= 2 ? `${topic} — ${sources.slice(0, 2).join(' vs ')}` : topic;
  }
  return String(conflict.description || conflict.summary || '').trim();
};

const conflictSiteLabel = (statement = {}) => {
  const source = statement.source_file || statement.source || 'Source';
  const location = statement.location
    || (statement.page_number ? `Page ${statement.page_number}` : '');
  const section = statement.section ? `section ${statement.section}` : '';
  return [source, location, section].filter(Boolean).join(', ');
};

const summaryGapsFor = (analysis = {}, risk = {}) => uniqueItems([
  ...(analysis.missing_information || []),
  ...(risk.unassessed_critical_factors || []).map(
    (name) => `${name} has not been assessed — no supporting evidence was found.`,
  ),
]);

// One row per affected relationship. The impact table carries the relationship
// flags; the business-impact copy can add contextual-only rows, which are
// context for the analysis and never counted as a proposed impact.
const relationshipImpactsFor = (analysis = {}) => {
  const businessById = new Map(
    (Array.isArray(analysis.business_impacts) ? analysis.business_impacts : [])
      .map((row) => [row.id, row]),
  );
  const source = Array.isArray(analysis.impact_table) && analysis.impact_table.length
    ? analysis.impact_table
    : (Array.isArray(analysis.business_impacts) ? analysis.business_impacts : []);
  const seen = new Set();
  return source.reduce((rows, row) => {
    const merged = { ...(businessById.get(row.id) || {}), ...row };
    const name = String(merged.affected_item || '').trim();
    if (!name || merged.contextual) return rows;
    if (merged.item_kind === 'evidence_source' || SOURCE_FILENAME_RE.test(name)) return rows;
    const key = `${name.toLowerCase()}|${String(merged.related_to || '').trim().toLowerCase()}`;
    if (seen.has(key)) return rows;
    seen.add(key);
    rows.push(merged);
    return rows;
  }, []);
};

const relationshipBucketFor = (status) => {
  if (status === 'confirmed') return 'verified';
  if (status === 'inferred') return 'inferred';
  return 'unresolved';
};

const RELATIONSHIP_STATUSES = new Set(['confirmed', 'inferred', 'potential', 'unresolved', 'unverified']);

// The dependency graph is the source for relationship status when it is
// present. Evidence nodes, the proposed change and contextual rows are not
// business impacts and are never counted as affected areas.
const graphAreasFor = (analysis = {}) => {
  const nodes = Array.isArray(analysis.dependency_graph?.nodes)
    ? analysis.dependency_graph.nodes
    : [];
  const statusByImpact = new Map(
    relationshipImpactsFor(analysis).map((row) => [
      String(row.affected_item || '').trim().toLowerCase(),
      row.status,
    ]),
  );
  const areas = [];
  const seen = new Set();
  nodes.forEach((node) => {
    if (!node || node.kind === 'proposed_change' || node.kind === 'evidence') return;
    if (node.contextual || node.item_kind === 'evidence_source') return;
    const name = String(node.label || node.affected_item || '').trim();
    if (!name || SOURCE_FILENAME_RE.test(name)) return;
    if (seen.has(name.toLowerCase())) return;
    const status = String(
      statusByImpact.get(name.toLowerCase())
      || node.classification
      || node.status
      || '',
    ).toLowerCase();
    if (!RELATIONSHIP_STATUSES.has(status)) return;
    seen.add(name.toLowerCase());
    areas.push({ name, type: node.kind, status });
  });
  return areas.length ? areas : null;
};

const areaBucketsFor = (analysis = {}) => {
  const graphAreas = graphAreasFor(analysis);
  const rows = relationshipImpactsFor(analysis);
  const all = graphAreas || rows.reduce((areas, row) => {
    const name = String(row.affected_item || '').trim();
    if (!name) return areas;
    areas.push({ name, type: row.impact_type, status: row.status || 'unresolved' });
    return areas;
  }, []);
  return {
    all,
    verified: all.filter((area) => relationshipBucketFor(area.status) === 'verified'),
    inferred: all.filter((area) => relationshipBucketFor(area.status) === 'inferred'),
    unresolved: all.filter((area) => relationshipBucketFor(area.status) === 'unresolved'),
  };
};

const assumptionsFor = (analysis = {}) => {
  const extracted = Array.isArray(analysis.extracted?.assumptions)
    ? analysis.extracted.assumptions
    : [];
  const decision = Array.isArray(analysis.decision_assessment?.scenario_assumptions_to_validate)
    ? analysis.decision_assessment.scenario_assumptions_to_validate
    : [];
  return uniqueItems([...extracted, ...decision]);
};

const baselineStatusFor = (analysis = {}) => {
  const assumptions = assumptionsFor(analysis);
  const diffProvided = analysis.inputs?.document_diff_provided === true;
  if (assumptions.length) {
    return {
      assumptions,
      label: 'Assumption-based — unverified',
      text: 'The current-state baseline is based on assumptions, not approved records. They are not established policy:',
    };
  }
  if (diffProvided) {
    return {
      assumptions,
      label: 'Document diff supplied — unverified',
      text: 'The baseline is the submitted current document. It has not been verified against an approved record.',
    };
  }
  return {
    assumptions,
    label: 'Not verified',
    text: 'No approved current-state record was supplied, so the baseline remains unverified.',
  };
};

const conflictSubjectFor = (conflict = {}) => (
  typeof conflict === 'string'
    ? conflict
    : String(
      conflict.label
      || conflict.topic_label
      || conflict.description
      || conflict.summary
      || conflict.topic
      || '',
    ).trim()
);

const conflictDescriptionFor = (conflict = {}) => {
  if (typeof conflict === 'string') return conflict;
  return String(
    conflict.description
    || conflict.summary
    || conflict.label
    || conflict.topic_label
    || conflict.topic
    || '',
  ).trim();
};

const evidenceCategoryBreakdownFor = (analysis = {}) => {
  const risk = analysis.risk_assessment || {};
  const factors = Array.isArray(risk.risk_factors) ? risk.risk_factors : null;
  const resourceGaps = Array.isArray(analysis.resource_conflicts?.missing_information)
    ? analysis.resource_conflicts.missing_information
    : null;
  const conflicts = Array.isArray(analysis.evidence?.conflicts)
    ? analysis.evidence.conflicts
    : null;
  const canonicalConflicts = conflicts ? canonicalConflictsFor(analysis) : null;
  const impactsKnown = Array.isArray(analysis.impact_table)
    || Array.isArray(analysis.business_impacts);
  const assumptionsKnown = Array.isArray(analysis.extracted?.assumptions)
    || Array.isArray(analysis.decision_assessment?.scenario_assumptions_to_validate);

  const areas = areaBucketsFor(analysis);
  const inferredItems = areas.inferred.map((area) => area.name);
  const unresolvedItems = areas.unresolved.map((area) => area.name);
  const assumptions = assumptionsKnown ? assumptionsFor(analysis) : null;

  // Missing evidence is everything that is not a relationship status, a
  // conflict or an assumption, so one item cannot appear in two categories.
  const excluded = new Set(
    [...areas.all.map((area) => area.name), ...(assumptions || [])]
      .map((item) => String(item).trim().toLowerCase()),
  );
  const missingItems = uniqueItems([
    ...(analysis.missing_information || []),
    ...(resourceGaps || []),
    ...(factors || [])
      .filter((factor) => factor.applicable && factor.assessment_status !== 'assessed')
      .map((factor) => factor.name),
    ...(risk.unassessed_critical_factors || []).map(
      (name) => `${name} has not been assessed — no supporting evidence was found.`,
    ),
  ]).filter((item) => !excluded.has(String(item).trim().toLowerCase()));

  return {
    missing: {
      count: factors || resourceGaps || Array.isArray(analysis.missing_information)
        ? missingItems.length
        : null,
      items: missingItems,
    },
    conflicting: { count: canonicalConflicts ? canonicalConflicts.length : null, items: canonicalConflicts || [] },
    assumptions: { count: assumptions ? assumptions.length : null, items: assumptions || [] },
    inferred: { count: impactsKnown ? inferredItems.length : null, items: inferredItems },
    unresolved: { count: impactsKnown ? unresolvedItems.length : null, items: unresolvedItems },
  };
};

const riskCoveragePercent = (risk = {}) => {
  const value = risk.weight_coverage;
  if (value === null || value === undefined || Number.isNaN(Number(value))) return null;
  return Math.round(Number(value) * 100);
};

const isPartialAssessment = (risk = {}) => risk.partial_assessment === true
  || risk.assessment_completeness === 'partial'
  || (
    riskDisplayScore(risk) !== null
    && riskDisplayScore(risk) !== undefined
    && (risk.unassessed_critical_factors || []).length > 0
  );

const missingCriticalFactorsFor = (risk = {}) => uniqueItems([
  ...(risk.unassessed_critical_factors || []),
  ...unassessedRiskFactors(risk)
    .filter((factor) => factor.severity === null || factor.severity === undefined)
    .map((factor) => factor.name),
]);

const categoryCountLabel = (count) => (
  count === null || count === undefined ? 'NOT ASSESSED' : String(count)
);


// A short, plain-language reading of the result. Every sentence is derived from
// the decision, risk assessment, impacts and checklist already in the response
// so it cannot introduce a new claim, score or piece of evidence.
const plainLanguageSummaryFor = (analysis = {}) => {
  const risk = analysis.risk_assessment || {};
  const assessment = analysis.decision_assessment || {};
  const areas = summaryAreasFor(analysis);
  const confirmed = areas.filter((area) => area.status === 'confirmed');
  const unverified = areas.filter((area) => area.status !== 'confirmed');
  const unassessed = (risk.unassessed_critical_factors || []).filter(Boolean);
  const breakdown = evidenceCategoryBreakdownFor(analysis);
  const actionCount = (analysis.action_checklist || []).length;
  const displayScore = riskDisplayScore(risk);
  const displayLevel = String(riskDisplayLevel(risk) || 'NOT ASSESSED').toUpperCase();
  const partial = risk.partial_assessment === true
    || risk.assessment_completeness === 'partial'
    || (displayScore !== null && displayScore !== undefined && unassessed.length > 0);
  const decisionCode = String(assessment.recommendation_code || 'INSUFFICIENT EVIDENCE').toUpperCase();
  const sentences = [];

  if (!areas.length) {
    sentences.push('The retrieved evidence did not identify a business area that this change reaches.');
  } else if (confirmed.length) {
    const names = joinWithAnd(confirmed.slice(0, 3).map((area) => area.name));
    const rest = confirmed.length > 3 ? ` and ${confirmed.length - 3} more` : '';
    sentences.push(`The retrieved evidence confirms that the change reaches ${names}${rest}.`);
  } else {
    sentences.push(`The change is linked to ${areas.length} business ${areas.length === 1 ? 'area' : 'areas'}, but none of those relationships is directly confirmed by the retrieved evidence.`);
  }
  if (areas.length && unverified.length) {
    sentences.push(
      unverified.length === 1
        ? 'One further area is linked but not yet verified, so it needs validation before the impact can be relied on.'
        : `${unverified.length} further areas are linked but not yet verified, so they need validation before the impact can be relied on.`,
    );
  }

  if (displayScore === null || displayScore === undefined) {
    sentences.push(`No evidence-supported risk score could be calculated, so the risk band is ${displayLevel}.`);
  } else {
    const coverage = partial
      ? ` (partial: it covers ${Math.round((risk.weight_coverage || 0) * 100)}% of the applicable factor weight)`
      : '';
    sentences.push(`Risk is assessed as ${displayLevel} at ${displayScore}/100${coverage}.`);
  }
  if (unassessed.length) {
    sentences.push(
      `Factors without retrieved evidence, such as ${joinWithAnd(unassessed.slice(0, 3).map((name) => String(name).toLowerCase()))}, are excluded rather than treated as low risk.`,
    );
  }
  const openItems = [
    [breakdown.missing.count, 'missing-evidence item', 'missing-evidence items'],
    [breakdown.conflicting.count, 'conflicting-evidence topic', 'conflicting-evidence topics'],
    [breakdown.assumptions.count, 'assumption to validate', 'assumptions to validate'],
    [breakdown.inferred.count, 'inferred relationship', 'inferred relationships'],
    [breakdown.unresolved.count, 'unresolved relationship', 'unresolved relationships'],
  ]
    .filter(([count]) => Number(count) > 0)
    .map(([count, singular, plural]) => `${count} ${Number(count) === 1 ? singular : plural}`);
  if (openItems.length) {
    sentences.push(`Open evidence items: ${joinWithAnd(openItems)}.`);
  }
  if (actionCount) {
    sentences.push(`${actionCount} prioritized ${actionCount === 1 ? 'action is' : 'actions are'} recommended before any change is executed.`);
  }
  sentences.push(`The overall recommendation is ${decisionCode}.`);
  return sentences.join(' ');
};

const WORKFLOW_STEP_ACCENTS = [
  'border-glow/25 bg-glow/[0.06] text-glow',
  'border-primary/25 bg-primary/[0.06] text-primary',
  'border-primary/25 bg-primary/[0.06] text-primary',
  'border-glow/25 bg-glow/[0.06] text-glow',
  'border-success/25 bg-success/[0.06] text-success',
];

const ProposedChangePanel = ({ analysis }) => {
  const proposedChange = proposedChangeTextFor(analysis);
  const baseline = baselineStatusFor(analysis);
  const conflicts = canonicalConflictsFor(analysis);
  return (
    <section aria-labelledby="cia-proposed-change-heading" data-testid="cia-proposed-change" className="glass-card p-5 sm:p-6 rounded-2xl border border-glow/25">
      <h2 id="cia-proposed-change-heading" className="text-[1.375rem] font-semibold text-white">Proposed Change &amp; Baseline</h2>
      <p className="mt-1 text-[0.8125rem] text-muted">Read from the submitted scenario and the retrieved evidence. Assumptions are never treated as established policy.</p>
      <div className="mt-4 rounded-xl border border-glow/25 bg-glow/[0.06] p-3">
        <p className="text-[0.8125rem] uppercase tracking-widest text-glow">Proposed change</p>
        <p data-testid="cia-proposed-change-text" className="mt-1 text-sm leading-relaxed text-white">{proposedChange}</p>
      </div>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <div data-testid="cia-baseline-status" className="rounded-xl border border-border bg-white/[0.03] p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Baseline status</p>
            <span className="rounded-full border border-glow/40 bg-glow/15 px-2 py-0.5 text-[0.8125rem] font-semibold uppercase tracking-wider text-glow">{baseline.label}</span>
          </div>
          <p className="mt-2 text-[0.8125rem] leading-relaxed text-secondary-text">{baseline.text}</p>
          {baseline.assumptions.length > 0 && (
            <ul className="mt-1.5 space-y-1">
              {baseline.assumptions.map((item) => (
                <li key={item} className="text-[0.8125rem] leading-snug text-secondary-text">• {item}</li>
              ))}
            </ul>
          )}
          {baseline.assumptions.length > 0 && (
            <p className="mt-2 text-[0.8125rem] text-muted">These assumptions are unverified. Confirm them against an approved record before relying on this baseline.</p>
          )}
        </div>
        <div data-testid="cia-conflicting-evidence" className="rounded-xl border border-border bg-white/[0.03] p-3">
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Conflicting evidence</p>
          {conflicts.length ? (
            <ul className="mt-2 space-y-2">
              {conflicts.slice(0, 3).map((conflict, index) => (
                <li key={conflict.conflict_id || `${conflict.topic || 'conflict'}-${index}`} className="text-[0.8125rem] leading-snug text-secondary-text">
                  {conflictDescriptionFor(conflict)}
                  {(conflict.sources || []).length > 0 && (
                    <span className="mt-0.5 block text-[0.8125rem] text-muted">{conflict.sources.join(' · ')}</span>
                  )}
                </li>
              ))}
            </ul>
          ) : <p className="mt-2 text-[0.8125rem] text-muted">No conflicting evidence was detected in the retrieved sources.</p>}
          {conflicts.length > 3 && (
            <p className="mt-1.5 text-[0.8125rem] text-muted">{conflicts.length - 3} more conflicting topics are listed under Evidence Gaps and Conflicts.</p>
          )}
        </div>
      </div>
    </section>
  );
};

const EVIDENCE_CATEGORIES = [
  ['missing', 'Missing evidence'],
  ['conflicting', 'Conflicting evidence'],
  ['assumptions', 'Assumptions requiring validation'],
  ['inferred', 'Inferred relationships'],
  ['unresolved', 'Unresolved relationships'],
];

const EvidenceGapsSection = ({ analysis }) => {
  const breakdown = evidenceCategoryBreakdownFor(analysis);
  const areas = areaBucketsFor(analysis);
  const conflicts = canonicalConflictsFor(analysis);
  const listBlock = (title, items, tone = 'text-secondary-text') => (
    <div className="rounded-xl border border-border bg-white/[0.03] p-3">
      <p className="text-[0.8125rem] uppercase tracking-widest text-muted">{title}</p>
      {items.length ? (
        <ul className="mt-2 space-y-1">
          {items.slice(0, 4).map((item) => (
            <li key={item} className={`text-[0.8125rem] leading-snug ${tone}`}>• {item}</li>
          ))}
          {items.length > 4 && <li className="text-[0.8125rem] text-muted">+{items.length - 4} more in the JSON export.</li>}
        </ul>
      ) : <p className="mt-2 text-[0.8125rem] text-muted">None reported.</p>}
    </div>
  );
  return (
    <section aria-labelledby="cia-evidence-gaps-heading" data-testid="cia-evidence-gaps" className="glass-card p-5 sm:p-6 rounded-2xl border border-border">
      <h2 id="cia-evidence-gaps-heading" className="text-[1.375rem] font-semibold text-white">Evidence Gaps &amp; Conflicts</h2>
      <p className="mt-1 text-[0.8125rem] text-muted">Counts come from the analysis result. Each item is counted once; NOT ASSESSED means the result did not contain enough information to count it.</p>
      <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
        {EVIDENCE_CATEGORIES.map(([key, label]) => (
          <div key={key} data-testid={`cia-count-${key}`} className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase leading-tight tracking-widest text-muted">{label}</dt>
            <dd className={`mt-1 text-lg font-semibold tabular-nums ${breakdown[key].count === null ? 'text-muted text-sm uppercase' : 'text-white'}`}>
              {categoryCountLabel(breakdown[key].count)}
            </dd>
          </div>
        ))}
      </dl>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        {listBlock('Missing evidence', breakdown.missing.items)}
        <div data-testid="cia-conflict-records" className="rounded-xl border border-border bg-white/[0.03] p-3">
          <p className="text-[0.8125rem] uppercase tracking-widest text-muted">Conflicting evidence</p>
          {conflicts.length ? (
            <div className="mt-2 space-y-1.5">
              {conflicts.slice(0, 4).map((conflict, index) => {
                const key = conflict.canonical_conflict_id
                  || conflict.conflict_id
                  || `${conflict.topic || 'conflict'}-${index}`;
                const statements = conflict.statements || [];
                return (
                  <details key={key} className="rounded-lg border border-border/60 bg-white/[0.02] px-2 py-1.5">
                    <summary className="cursor-pointer text-[0.8125rem] leading-snug text-glow">
                      • {conflictReferenceFor(conflict)}
                    </summary>
                    <p className="mt-1 text-[0.8125rem] leading-snug text-secondary-text">
                      {conflictDescriptionFor(conflict)}
                    </p>
                    {statements.length > 0 && (
                      <ul className="mt-1 space-y-1">
                        {statements.map((statement, statementIndex) => (
                          <li key={`${key}-statement-${statementIndex}`} className="text-[0.8125rem] leading-snug text-muted">
                            <span className="text-secondary-text">{conflictSiteLabel(statement)}</span>
                            {`: “${statement.excerpt || statement.conflict_sentence || ''}”`}
                          </li>
                        ))}
                      </ul>
                    )}
                  </details>
                );
              })}
              {conflicts.length > 4 && (
                <p className="text-[0.8125rem] text-muted">+{conflicts.length - 4} more conflicting topics in the JSON export.</p>
              )}
            </div>
          ) : <p className="mt-2 text-[0.8125rem] text-muted">None reported.</p>}
        </div>
        {listBlock('Assumptions requiring validation', breakdown.assumptions.items)}
        {listBlock('Inferred relationships', areas.inferred.map((area) => `${area.name} (inferred)`))}
        {listBlock('Unresolved relationships', areas.unresolved.map((area) => `${area.name} (${verificationLabel(area.status)})`))}
      </div>
    </section>
  );
};

const SummaryBlock = ({ index, title, children, full = false }) => (
  <div className={`rounded-xl border border-border bg-white/[0.03] p-3 ${full ? 'lg:col-span-2' : ''}`}>
    <p className="text-[0.8125rem] uppercase tracking-widest text-muted">{index}. {title}</p>
    <div className="mt-1.5 space-y-1">{children}</div>
  </div>
);

const FinalImpactSummary = ({ analysis }) => {
  const risk = analysis.risk_assessment || {};
  const assessment = analysis.decision_assessment || {};
  const decisionCode = String(assessment.recommendation_code || 'INSUFFICIENT EVIDENCE').toUpperCase();
  const tone = decisionToneFor(decisionCode);
  const displayLevel = riskDisplayLevel(risk);
  const displayScore = riskDisplayScore(risk);
  const partial = isPartialAssessment(risk);
  const coveragePercent = riskCoveragePercent(risk);
  const topFactors = topAssessedRiskFactors(risk);
  const buckets = areaBucketsFor(analysis);
  const potentialAreas = [...buckets.inferred, ...buckets.unresolved];
  const breakdown = evidenceCategoryBreakdownFor(analysis);
  const missingCritical = missingCriticalFactorsFor(risk);
  const missingCriticalNames = missingCritical.map((name) => String(name).toLowerCase());
  const conflicts = canonicalConflictsFor(analysis);
  const gaps = summaryGapsFor(analysis, risk).filter((item) => (
    !missingCriticalNames.some((name) => String(item).toLowerCase().startsWith(name))
  ));
  const actions = (analysis.action_checklist || []).slice(0, TOP_ACTION_LIMIT);
  const chunkCount = analysis.evidence?.retrieved_chunk_count;
  const changeCount = (analysis.extracted?.changes || []).filter(Boolean).length;
  const proposedChange = proposedChangeTextFor(analysis);
  const baseline = baselineStatusFor(analysis);
  const graph = graphSummaryFor(analysis);
  const decisionReason = decisionExplanation(assessment.recommendation, assessment.recommendation_code)
    || 'No evidence-based recommendation was produced.';
  const riskDetail = displayScore === null || displayScore === undefined
    ? 'Not assessed — no scored risk factor'
    : `${String(displayLevel || 'NOT ASSESSED')} · ${displayScore}/100${partial ? ' · partial' : ''}`;
  const steps = [
    { label: 'Proposed Change', icon: FileDiff, detail: `${changeCount || 1} change${changeCount === 1 ? '' : 's'} captured for analysis.` },
    {
      label: 'Enterprise Evidence Retrieval',
      icon: Search,
      detail: chunkCount === undefined || chunkCount === null
        ? 'Evidence search run against enterprise sources.'
        : `${chunkCount} evidence chunk${chunkCount === 1 ? '' : 's'} retrieved.`,
    },
    {
      label: 'Impact & Dependency Analysis',
      icon: Network,
      detail: `${buckets.all.length} affected area${buckets.all.length === 1 ? '' : 's'} · ${graph.nodeCount} node${graph.nodeCount === 1 ? '' : 's'}, ${graph.edgeCount} link${graph.edgeCount === 1 ? '' : 's'}.`,
    },
    { label: 'Risk Assessment + Evidence Validation', icon: ShieldAlert, detail: riskDetail },
    {
      label: 'Prioritized Recommendations',
      icon: ListChecks,
      detail: `${actions.length} action${actions.length === 1 ? '' : 's'} before approval.`,
    },
    {
      label: 'Human Decision & Approval',
      icon: Scale,
      detail: `${decisionCode} · human approval required.`,
      decision: true,
    },
  ];

  return (
    <section aria-labelledby="cia-final-summary-heading" data-testid="cia-final-summary" className="glass-card p-5 sm:p-6 rounded-2xl border border-border">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="cia-final-summary-heading" className="text-[1.375rem] font-semibold text-white">Final Impact Summary</h2>
          <p className="mt-1 text-[0.8125rem] text-muted">The seven-point wrap-up of this analysis. It adds no new scoring and changes no evidence.</p>
        </div>
        <div className="flex items-center gap-2 text-[0.8125rem] text-muted">
          {partial && <span className="px-2 py-0.5 rounded-full border border-primary/40 bg-primary/15 text-primary-light text-[0.8125rem] font-semibold uppercase tracking-wider">PARTIAL</span>}
          <span>{analysis.analysis_id}</span>
        </div>
      </div>

      <div className="mt-4 grid gap-3 lg:grid-cols-2">
        <SummaryBlock index="1" title="Proposed Change">
          <p className="line-clamp-3 text-sm leading-relaxed text-white">{proposedChange}</p>
          <p className="text-[0.8125rem] leading-relaxed text-secondary-text">
            Baseline: <span className="text-white">{baseline.label}</span>
            {baseline.assumptions.length > 0 && ` · ${baseline.assumptions.length} assumption${baseline.assumptions.length === 1 ? '' : 's'} require validation.`}
          </p>
        </SummaryBlock>

        <SummaryBlock index="2" title="Verified Business Impacts">
          {buckets.verified.length ? (
            <ul className="space-y-1">
              {buckets.verified.slice(0, 5).map((area) => (
                <li key={area.name} className="text-[0.8125rem] leading-snug text-secondary-text">
                  <span className="text-white">{area.name}</span>
                  <span className="text-muted"> · {verificationLabel(area.status)}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-[0.8125rem] text-muted">No business impact is verified by retrieved evidence.</p>
          )}
        </SummaryBlock>

        <SummaryBlock index="3" title="Potential Impacts Requiring Validation">
          {potentialAreas.length ? (
            <ul className="space-y-1">
              {potentialAreas.slice(0, 5).map((area) => (
                <li key={area.name} className="text-[0.8125rem] leading-snug text-secondary-text">
                  <span className="text-white">{area.name}</span>
                  <span className="text-glow"> · </span>
                  <span className="text-glow">{impactStatusLabel(area.status)}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-[0.8125rem] text-muted">No inferred or unresolved relationship was reported.</p>
          )}
          <p className="text-[0.8125rem] text-muted">
            {`${potentialAreas.length} of ${buckets.all.length} still need validation.`}
          </p>
          <p className="text-[0.8125rem] text-muted">
            {`${buckets.inferred.length} inferred, ${buckets.unresolved.length} unresolved.`}
          </p>
        </SummaryBlock>

        <SummaryBlock index="4" title="Main Risks">
          {displayScore === null || displayScore === undefined ? (
            <>
              <p className="text-sm text-white">No evidence-supported score could be calculated.</p>
              <p className="text-[0.8125rem] text-secondary-text">No risk factor could be assessed.</p>
            </>
          ) : (
            <>
              <p className="text-sm text-white">
                Risk score <span className="font-semibold tabular-nums">{displayScore}/100</span>
                {coveragePercent !== null && <span className="text-secondary-text"> · covers {coveragePercent}% of applicable weight</span>}
              </p>
              <p className="text-[0.8125rem] text-muted">This is not total enterprise risk and not a probability of failure. NOT ASSESSED factors are excluded from the score.</p>
            </>
          )}
          {topFactors.length ? (
            <ul className="space-y-1">
              {topFactors.map((factor) => (
                <li key={factor.factor_key || factor.name} className="text-[0.8125rem] leading-snug text-secondary-text">
                  {factor.name} <span className="text-muted">(contribution {factorValue(factor.contribution)})</span>
                </li>
              ))}
            </ul>
          ) : null}
          {missingCritical.length > 0 && (
            <ul className="space-y-1">
              {missingCritical.map((name) => (
                <li key={name} className="text-[0.8125rem] leading-snug text-primary-light">
                  {name} has not been assessed — excluded from the score, not treated as low risk.
                </li>
              ))}
            </ul>
          )}
        </SummaryBlock>

        <SummaryBlock index="5" title="Evidence Gaps and Conflicts">
          <ul className="flex flex-wrap gap-1.5">
            {EVIDENCE_CATEGORIES.map(([key, label]) => (
              <li key={key} className="rounded-full border border-border bg-white/[0.04] px-2 py-0.5 text-[0.8125rem] text-muted">
                {label} <span className="font-semibold text-white">{categoryCountLabel(breakdown[key].count)}</span>
              </li>
            ))}
          </ul>
          {conflicts.length > 0 && (
            <ul className="space-y-0.5">
              {conflicts.slice(0, 2).map((item, index) => (
                <li key={`conflict-${item.canonical_conflict_id || item.conflict_id || index}`} className="text-[0.8125rem] leading-snug text-glow">Conflict · {conflictReferenceFor(item)}</li>
              ))}
            </ul>
          )}
          {gaps.length > 0 && (
            <ul className="space-y-0.5">
              {gaps.slice(0, 3).map((item) => (
                <li key={`gap-${item}`} className="text-[0.8125rem] leading-snug text-secondary-text">• {item}</li>
              ))}
            </ul>
          )}
          {conflicts.length + gaps.length > 5 && (
            <p className="text-[0.8125rem] text-muted">More items are listed under Evidence Gaps and Conflicts.</p>
          )}
        </SummaryBlock>

        <SummaryBlock index="6" title="Priority Actions">
          {actions.length ? (
            <ol className="space-y-1.5">
              {actions.map((action, index) => (
                <li key={action.id} className="text-[0.8125rem] leading-snug text-secondary-text">
                  <span className="block text-white">{`${index + 1}. ${action.action}`}</span>
                  <span className="mt-0.5 block text-[0.8125rem] uppercase tracking-wide text-muted">
                    {action.priority ? `Priority ${action.priority}` : 'Priority not stated in result'}
                  </span>
                </li>
              ))}
            </ol>
          ) : <p className="text-[0.8125rem] text-muted">No action was generated; human review is required.</p>}
        </SummaryBlock>

        <SummaryBlock index="7" title="Final Decision" full>
          <div data-testid="cia-final-decision" className={`rounded-xl border p-3.5 ${tone.badge}`}>
            <div className="flex flex-wrap items-center gap-2">
              <span className={`h-2.5 w-2.5 rounded-full ${tone.dot}`} aria-hidden="true" />
              <span className="text-[0.8125rem] uppercase tracking-widest opacity-80">Final decision</span>
              <span className="text-base font-semibold">{`${decisionCode} · ${tone.label}`}</span>
            </div>
            <p className="mt-1.5 line-clamp-3 text-[0.8125rem] leading-relaxed text-secondary-text">{decisionReason}</p>
            {conflicts.some((conflict) => (conflict.statements || []).length > 0) && (
              <details data-testid="cia-decision-evidence" className="mt-2 rounded-lg border border-border/60 bg-white/[0.02] px-2.5 py-1.5">
                <summary className="cursor-pointer text-[0.8125rem] uppercase tracking-wider opacity-80">
                  Source evidence ({conflicts.filter((conflict) => (conflict.statements || []).length > 0).length})
                </summary>
                <ul className="mt-1.5 space-y-1.5">
                  {conflicts.filter((conflict) => (conflict.statements || []).length > 0).slice(0, 3).map((conflict, index) => (
                    <li
                      key={`decision-conflict-${conflict.canonical_conflict_id || conflict.conflict_id || index}`}
                      className="text-[0.8125rem] leading-snug text-secondary-text"
                    >
                      <ul className="space-y-0.5 text-muted">
                        {conflict.statements.map((statement, statementIndex) => (
                          <li key={`decision-statement-${index}-${statementIndex}`}>
                            {conflictSiteLabel(statement)}: “{statement.excerpt || statement.conflict_sentence || ''}”
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            <p className="mt-1 text-[0.8125rem] opacity-80">Human approval is required before any action.</p>
          </div>
        </SummaryBlock>
      </div>

      <div className="mt-5">
        <h3 className="text-[0.9375rem] font-semibold uppercase tracking-wider text-muted">How this analysis was produced</h3>
        <ol data-testid="cia-impact-workflow" className="mt-2 flex flex-col gap-1.5 lg:flex-row lg:items-stretch">
          {steps.map((step, index) => {
            const Icon = step.icon;
            const accent = step.decision ? tone.node : WORKFLOW_STEP_ACCENTS[index];
            return (
              <li key={step.label} className="flex flex-col lg:min-w-0 lg:flex-1 lg:flex-row lg:items-center">
                <div className={`flex-1 rounded-2xl border p-2.5 ${accent}`}>
                  <div className="flex items-center gap-1.5">
                    <Icon className="h-3.5 w-3.5 shrink-0" />
                    <p className="text-[0.8125rem] font-semibold uppercase leading-tight tracking-wide text-white">{step.label}</p>
                  </div>
                  <p className="mt-1.5 line-clamp-2 text-[0.8125rem] leading-snug text-secondary-text">{step.detail}</p>
                </div>
                {index < steps.length - 1 && (
                  <span aria-hidden="true" className="flex items-center justify-center py-0.5 text-muted lg:px-1 lg:py-0">
                    <ChevronDown className="h-4 w-4 lg:hidden" />
                    <ChevronRight className="hidden h-4 w-4 lg:block" />
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
};

const AnalysisReport = ({ analysis, onEvidenceOpen }) => {
  const assessment = analysis.decision_assessment || {};
  const risk = analysis.risk_assessment || {};
  const entities = keyAffectedEntitiesFor(analysis);
  const recommendation = assessment.recommendation_code || 'INSUFFICIENT EVIDENCE';
  const displayLevel = riskDisplayLevel(risk);
  const displayScore = riskDisplayScore(risk);
  const partialAssessment = isPartialAssessment(risk);
  const coveragePercent = riskCoveragePercent(risk);
  const missingCriticalFactors = missingCriticalFactorsFor(risk);
  const topFactors = topAssessedRiskFactors(risk);
  const graph = graphSummaryFor(analysis);
  const graphPlain = graphPlainLanguageFor(analysis);
  const plainSummary = plainLanguageSummaryFor(analysis);
  const actions = (analysis.action_checklist || []).slice(0, TOP_ACTION_LIMIT);
  const actionCount = (analysis.action_checklist || []).length;
  const validation = validationRequirementsFor(analysis);

  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-[0.8125rem] text-muted">
          <span className="uppercase tracking-widest">Analysis</span>
          <span aria-hidden="true">·</span>
          <span>{analysis.analysis_id}</span>
          <span aria-hidden="true">·</span>
          <span>Decision: <span className="text-white">{recommendation}</span></span>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => exportAnalysisJSON(analysis)} className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] border border-border text-sm text-secondary-text hover:text-white hover:bg-white/[0.08] transition-all" title="Download complete analysis JSON">
            <Download className="w-3.5 h-3.5" /><span>Export JSON</span>
          </button>
          <button type="button" onClick={() => exportAnalysisMarkdown(analysis)} className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-primary/10 border border-primary/25 text-sm text-primary hover:text-white hover:bg-primary/20 transition-all font-medium" title="Download concise Markdown summary">
            <FileText className="w-3.5 h-3.5" /><span>Export Markdown</span>
          </button>
        </div>
      </div>

      <section aria-labelledby="cia-plain-summary-heading" data-testid="cia-plain-summary" className="glass-card p-4 sm:p-5 rounded-2xl border border-glow/25 bg-glow/[0.04]">
        <div className="flex items-center gap-2">
          <Activity className="w-4 h-4 text-glow" />
          <h2 id="cia-plain-summary-heading" className="text-[1.125rem] font-semibold uppercase tracking-wider text-glow">Summary</h2>
        </div>
        <p className="mt-2 text-[0.9375rem] sm:text-base leading-relaxed text-white">{plainSummary}</p>
        <p className="mt-2 text-[0.8125rem] leading-relaxed text-muted">Read from this analysis&apos;s decision, risk assessment and dependency graph. It adds no new evidence and changes no score.</p>
      </section>

      <ProposedChangePanel analysis={analysis} />

      {/* 1. Risk summary */}
      <section aria-labelledby="cia-risk-summary-heading" data-testid="cia-risk-summary" className="glass-card p-5 sm:p-6 rounded-2xl border border-border">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h2 id="cia-risk-summary-heading" className="text-[1.375rem] font-semibold text-white">Risk Summary</h2>
              {partialAssessment && <span className="px-2 py-0.5 rounded-full border border-primary/40 bg-primary/15 text-primary-light text-[0.8125rem] font-semibold uppercase tracking-wider">PARTIAL</span>}
            </div>
            <p className="mt-1 text-[0.8125rem] text-muted">Only applicable, evidence-supported factors contribute to the score. The score is not total enterprise risk and is never a probability of failure. NOT ASSESSED factors are excluded, not treated as low risk.</p>
          </div>
          {riskBadge(displayLevel)}
        </div>
        <dl className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">{risk.score_label || 'Overall risk score'}</dt>
            <dd className="mt-1 text-lg font-semibold text-white tabular-nums">
              {riskScoreLabel(displayScore)}
              {displayScore !== null && displayScore !== undefined && <span className="text-sm font-normal text-muted"> / 100</span>}
            </dd>
          </div>
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Risk level</dt>
            <dd className="mt-1">{riskBadge(displayLevel)}</dd>
          </div>
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Applicable weight assessed</dt>
            <dd className={`mt-1 font-semibold tabular-nums ${coveragePercent === null ? 'text-sm uppercase text-muted' : 'text-lg text-white'}`}>
              {riskScoreLabel(coveragePercent)}{coveragePercent === null ? '' : '%'}
            </dd>
          </div>
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Evidence confidence</dt>
            <dd className="mt-1">{confidenceBadge(risk.evidence_confidence)}</dd>
          </div>
        </dl>
        {partialAssessment && (
          <p className="mt-2 text-[0.8125rem] text-primary-light">
            PARTIAL assessment: the score reflects {Math.round((risk.weight_coverage || 0) * 100)}% of the applicable factor weight and is not total business risk.
            {(risk.unassessed_critical_factors || []).length > 0 && ` Not assessed: ${(risk.unassessed_critical_factors || []).join(', ')}.`}
          </p>
        )}
        <div className="mt-4">
          <h3 className="text-[0.9375rem] font-semibold uppercase tracking-wider text-muted">Top contributing risk factors</h3>
          {topFactors.length ? (
            <ol className="mt-2 space-y-2">
              {topFactors.map((factor) => (
                <li key={factor.factor_key || factor.name} className="rounded-xl border border-border bg-white/[0.03] p-3">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <p className="text-sm font-medium text-white">{factor.name}</p>
                    <span className="text-[0.8125rem] font-semibold tabular-nums text-white">contribution {factorValue(factor.contribution)}</span>
                  </div>
                  <p className="mt-1 text-[0.8125rem] leading-relaxed text-secondary-text">
                    Severity {factorValue(factor.severity)}/5 · Likelihood {factorValue(factor.likelihood)}/5 · Weight {Math.round((factor.normalized_weight || 0) * 100)}% · Evidence {supportBadge(factor)}
                    {factor.citations?.[0] && <InlineEvidenceLink citation={factor.citations[0]} evidence={factor.explanation} onEvidenceOpen={onEvidenceOpen} />}
                  </p>
                </li>
              ))}
            </ol>
          ) : (
            <p className="mt-2 text-sm text-secondary-text">No applicable risk factor could be assessed from the retrieved evidence; no numeric score or risk band is shown.</p>
          )}
        </div>
        {missingCriticalFactors.length > 0 && (
          <div data-testid="cia-missing-critical-factors" className="mt-4 rounded-xl border border-primary/25 bg-primary/[0.06] p-3">
            <h3 className="text-[0.9375rem] font-semibold uppercase tracking-wider text-primary-light">Missing critical risk factors</h3>
            <ul className="mt-1.5 space-y-1">
              {missingCriticalFactors.map((name) => (
                <li key={name} className="text-[0.8125rem] leading-relaxed text-secondary-text">
                  {name} — excluded from the score because no retrieved evidence supports an assessment.
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="mt-4 rounded-xl border border-primary/25 bg-primary/[0.06] p-3">
          <h3 className="text-[0.9375rem] font-semibold uppercase tracking-wider text-primary-light">Validate before approval</h3>
          {validation.length ? (
            <ul className="mt-1.5 space-y-1">
              {validation.map((item, index) => (
                <li key={`${item}-${index}`} className="text-[0.8125rem] leading-relaxed text-secondary-text">• {item}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-1.5 text-[0.8125rem] leading-relaxed text-secondary-text">No evidence gaps were reported. Human approval is still required before any action.</p>
          )}
        </div>
        <p className="mt-3 text-[0.8125rem] text-muted">Advisory analysis. Human approval is required before any action.</p>
      </section>

      {/* 2. Dependency graph summary */}
      <section aria-labelledby="cia-graph-summary-heading" className="glass-card p-5 sm:p-6 rounded-2xl border border-border">
        <h2 id="cia-graph-summary-heading" className="text-[1.375rem] font-semibold text-white">Dependency Graph Summary</h2>
        <p className="mt-1 text-[0.8125rem] text-muted">Verified relationships are confirmed by retrieved evidence. Inferred relationships are drawn from the evidence but are not directly established.</p>
        <div data-testid="cia-graph-plain-summary" className="mt-3 rounded-xl border border-glow/25 bg-glow/[0.05] p-3.5">
          <p className="text-[0.8125rem] uppercase tracking-widest text-glow">Structure in plain language</p>
          {graphPlain.sentences.map((sentence, index) => (
            <p key={`${index}-${sentence}`} className={`mt-1 leading-relaxed ${index === 0 ? 'text-sm text-white' : 'text-[0.8125rem] text-secondary-text'}`}>
              {sentence}
            </p>
          ))}
          <p className="mt-2 border-t border-border/60 pt-2 text-[0.8125rem] leading-relaxed text-muted">
            Direct links start at the proposed change; downstream links are relationships documented between affected items. A link is either verified by retrieved evidence, inferred from it, possible, or unresolved.
          </p>
        </div>
        <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Total nodes</dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-white">{graph.nodeCount}</dd>
          </div>
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Total edges</dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-white">{graph.edgeCount}</dd>
          </div>
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Verified relationships</dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-white">{graph.verified}</dd>
          </div>
          <div className="rounded-xl border border-border bg-white/[0.03] p-3">
            <dt className="text-[0.8125rem] uppercase tracking-widest text-muted">Inferred relationships</dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-white">{graph.inferred}</dd>
          </div>
        </dl>
        {(graph.possible > 0 || graph.unresolved > 0) && (
          <p data-testid="cia-graph-status-breakdown" className="mt-2 text-[0.8125rem] text-muted">
            {graph.possible > 0 && `${graph.possible} possible relationship${graph.possible === 1 ? '' : 's'} ${graph.possible === 1 ? 'needs' : 'need'} validation.`}
            {graph.possible > 0 && graph.unresolved > 0 ? ' ' : ''}
            {graph.unresolved > 0 && `${graph.unresolved} relationship${graph.unresolved === 1 ? '' : 's'} remain unresolved.`}
          </p>
        )}
        {graph.evidenceLinkCount > 0 && (
          <p className="mt-2 text-[0.8125rem] text-muted">{graph.evidenceLinkCount} evidence link{graph.evidenceLinkCount === 1 ? '' : 's'} connect impacts to their retrieved sources.</p>
        )}
        {graph.nodeCount > 0 && (
          <p data-testid="cia-graph-count-note" className="mt-2 text-[0.8125rem] leading-relaxed text-muted">
            {graph.countNote}
            {' '}Nodes: {Object.entries(graph.nodeCountsByKind).map(([kind, count]) => `${count} ${kind.replace(/_/g, ' ')}`).join(', ')}.
            {' '}Edges: {Object.entries(graph.edgeCountsByRelationship).map(([relationship, count]) => `${count} ${relationship.replace(/_/g, ' ')}`).join(', ') || 'none'}.
          </p>
        )}
        {graph.edgeCount === 0 && (
          <p className="mt-2 text-[0.8125rem] text-muted">{analysis.dependency_graph?.empty_message || 'No verified dependency relationships were found in the available evidence.'}</p>
        )}
        <h3 className="mt-4 text-[0.9375rem] font-semibold uppercase tracking-wider text-muted">Key affected entities</h3>
        {entities.length ? (
          <ul className="mt-2 flex flex-wrap gap-2">
            {entities.map((entity) => (
              <li key={`${entity.id}-${entity.affected_item}`} className="inline-flex items-center gap-2 rounded-full border border-border bg-white/[0.03] px-3 py-1">
                <span className="text-sm text-white">{entity.affected_item}</span>
                <span className="text-[0.8125rem] text-muted">{entityTypeLabel(entity.impact_type)}</span>
                <span className={`px-2 py-0.5 rounded-full text-[0.8125rem] font-medium capitalize border ${STATUS_STYLES[entity.status] || STATUS_STYLES.potential}`}>{verificationLabel(entity.status)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-sm text-secondary-text">The retrieved evidence did not establish an impact on a business entity.</p>
        )}
      </section>

      <EvidenceGapsSection analysis={analysis} />

      {/* 3. Recommended actions */}
      <section aria-labelledby="cia-next-actions" className="glass-card p-5 sm:p-6 rounded-2xl border border-primary/25">
        <h2 id="cia-next-actions" className="text-[1.375rem] font-semibold text-white">Recommended Actions</h2>
        <p className="mt-1 text-[0.8125rem] text-muted">The top 3 prioritized actions. An owner is shown only when the retrieved evidence names one.</p>
        {actions.length ? (
          <ol className="mt-3 space-y-3">
            {actions.map((action) => {
              const linkedImpact = entities.find((impact) => action.impact_ids?.includes(impact.id));
              const citation = linkedImpact?.source_citation || linkedImpact?.citation;
              return (
                <li key={action.id} className="rounded-xl border border-border bg-white/[0.03] p-3">
                  <div className="flex items-start gap-2">
                    <CheckCircle2 className="w-4 h-4 text-success mt-0.5 shrink-0" />
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-white">{action.action}</p>
                      <p className="mt-0.5 text-[0.8125rem] uppercase tracking-wide text-muted">
                        {action.priority ? `Priority ${action.priority}` : 'Priority not stated in result'}
                      </p>
                      <p className="mt-1 text-[0.8125rem] leading-relaxed text-secondary-text"><span className="text-muted">Why:</span> {action.rationale}</p>
                      <p className="mt-0.5 text-[0.8125rem] leading-relaxed text-secondary-text">
                        <span className="text-muted">Owner:</span>{' '}
                        {action.owner_evidence
                          ? <>{action.owner || 'Owner named in evidence'} <span className="text-muted">(evidence: {action.owner_evidence})</span></>
                          : 'Not established by evidence — validate before approval.'}
                      </p>
                      {citation && (
                        <p className="mt-0.5 text-[0.8125rem] text-secondary-text">
                          <span className="text-muted">Evidence:</span>
                          <InlineEvidenceLink citation={citation} evidence={linkedImpact?.evidence} onEvidenceOpen={onEvidenceOpen} />
                        </p>
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ol>
        ) : <p className="mt-3 text-sm text-secondary-text">No actions were generated; human review of the evidence gaps is required.</p>}
        {actionCount > actions.length && (
          <p className="mt-3 text-[0.8125rem] text-muted">
            Showing the first {actions.length} of {actionCount} prioritized actions; the complete list is in the JSON export.
          </p>
        )}
        <p className="mt-4 border-t border-border/70 pt-3 text-[0.8125rem] text-muted">Human approval is required. This analysis does not establish feasibility or authorize changes.</p>
      </section>

      {/* 4. Final impact summary */}
      <FinalImpactSummary analysis={analysis} />
    </motion.div>
  );
};

const DocumentVersionField = ({
  label,
  value,
  onValueChange,
  fileInputRef,
  onPickFile,
  onFileSelected,
  textareaAriaLabel,
  uploadAriaLabel,
}) => (
  <div>
    <div className="flex items-center justify-between mb-1.5">
      <label className="text-[0.8125rem] uppercase tracking-widest text-muted block">{label}</label>
      <input
        type="file"
        ref={fileInputRef}
        onChange={onFileSelected}
        className="hidden"
        aria-label={uploadAriaLabel}
      />
      <button
        type="button"
        onClick={onPickFile}
        className="flex items-center gap-1 text-[0.8125rem] text-primary hover:text-white transition-all font-medium"
      >
        <Upload className="w-3 h-3" />
        Upload file
      </button>
    </div>
    <textarea
      value={value}
      onChange={(event) => onValueChange(event.target.value)}
      rows={4}
      aria-label={textareaAriaLabel}
      className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-primary/50 resize-y"
    />
  </div>
);

const ComparisonReport = ({ comparison, onEvidenceOpen }) => (
  <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-5">
    <ApprovalBanner />
    <div className="flex justify-end">
      <button
        type="button"
        onClick={() => exportComparisonJSON(comparison)}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] border border-border text-sm text-secondary-text hover:text-white hover:bg-white/[0.08] transition-all"
        title="Download complete comparison JSON"
      >
        <Download className="w-3.5 h-3.5" />
        <span>Export Comparison JSON</span>
      </button>
    </div>
    <SectionCard icon={GitCompareArrows} title="Scenario ranking (lowest assessed risk first)">
      <div className="flex flex-wrap gap-2 mb-2">
        {comparison.ranking.map((label, index) => (
          <span key={label} className="px-3 py-1 rounded-full text-sm border border-border bg-white/5 text-secondary-text">
            {index + 1}. {label}
          </span>
        ))}
      </div>
      {comparison.ranking_note && (
        <p className="mb-4 text-[0.8125rem] text-muted">{comparison.ranking_note}</p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="text-[0.8125rem] uppercase tracking-widest text-muted border-b border-border">
              <th className="py-2 pr-3">Scenario</th>
              <th className="py-2 pr-3">Decision</th>
              <th className="py-2 pr-3">Risk</th>
              <th className="py-2 pr-3">Level</th>
              <th className="py-2 pr-3">Evidence confidence</th>
              <th className="py-2 pr-3">Confirmed</th>
              <th className="py-2 pr-3">Inferred</th>
              <th className="py-2 pr-3">Potential</th>
              <th className="py-2 pr-3">Unresolved</th>
              <th className="py-2">Top items</th>
            </tr>
          </thead>
          <tbody>
            {comparison.scenarios.map((scenario) => {
              const score = scenario.summary.risk_score_assessable === false
                ? null
                : scenario.summary.risk_score_display !== undefined
                  ? scenario.summary.risk_score_display
                  : scenario.summary.risk_score;
              const level = scenario.summary.risk_level_display !== undefined
                ? scenario.summary.risk_level_display
                : scenario.summary.risk_level;
              return (
              <tr key={scenario.label} className="border-b border-border/50">
                <td className="py-3.5 pr-4 text-white">{scenario.label}</td>
                <td className="py-3.5 pr-4 text-secondary-text">{scenario.summary.recommendation_code || '—'}</td>
                <td className="py-3.5 pr-4 tabular-nums">
                  {riskScoreLabel(score)}
                  {score !== null && score !== undefined && scenario.summary.risk_assessment_completeness === 'partial' && (
                    <span className="ml-1 text-[0.8125rem] uppercase tracking-wide text-primary-light">partial</span>
                  )}
                </td>
                <td className="py-3.5 pr-4">{riskBadge(level)}</td>
                <td className="py-3.5 pr-4">{confidenceBadge(scenario.summary.evidence_confidence)}</td>
                <td className="py-3.5 pr-4">{scenario.summary.status_counts.confirmed}</td>
                <td className="py-3.5 pr-4">{scenario.summary.status_counts.inferred}</td>
                <td className="py-3.5 pr-4">{scenario.summary.status_counts.potential}</td>
                <td className="py-3.5 pr-4">{scenario.summary.status_counts.unresolved || 0}</td>
                <td className="py-2.5 text-muted">{scenario.summary.top_items.join(', ') || '—'}</td>
              </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </SectionCard>
    <SectionCard icon={GitCompareArrows} title="Deltas vs current" accent="text-glow">
      <div className="space-y-3">
        {comparison.deltas.map((delta) => {
          const changedFactors = (delta.factor_deltas || []).filter((factor) => factor.change !== 'unchanged');
          return (
            <div key={delta.label} className="p-3 rounded-xl bg-white/[0.03] border border-border">
              <p className="text-sm text-white mb-1">{delta.label}</p>
              <p className="text-[0.8125rem] text-secondary-text">
                Risk delta: {delta.risk_score_delta === null || delta.risk_score_delta === undefined
                  ? 'NOT ASSESSED'
                  : `${delta.risk_score_delta > 0 ? '+' : ''}${delta.risk_score_delta}`}
                {' '}· Confirmed delta:{' '}
                {delta.confirmed_count_delta > 0 ? '+' : ''}{delta.confirmed_count_delta}
                {' '}· Evidence confidence: {delta.evidence_confidence_change?.current || 'NOT ASSESSED'} → {delta.evidence_confidence_change?.alternative || 'NOT ASSESSED'}
              </p>
              {delta.recommendation_change && (
                <p className="mt-1 text-[0.8125rem] text-secondary-text">
                  <span className="text-white">Decision:</span> {delta.recommendation_change.current || '—'} → {delta.recommendation_change.alternative || '—'}.
                  {' '}{delta.recommendation_change.reason}
                </p>
              )}
              {changedFactors.length > 0 && (
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full text-left text-[0.8125rem]">
                    <thead>
                      <tr className="text-muted uppercase tracking-widest border-b border-border/60">
                        <th className="py-1 pr-3">Risk factor</th>
                        <th className="py-1 pr-3">Current</th>
                        <th className="py-1 pr-3">Alternative</th>
                        <th className="py-1">Change</th>
                      </tr>
                    </thead>
                    <tbody>
                      {changedFactors.map((factor) => (
                        <tr key={factor.factor_key} className="border-b border-border/30">
                          <td className="py-1 pr-3 text-secondary-text">{factor.factor}</td>
                          <td className="py-1 pr-3 tabular-nums">{factor.current_contribution ?? 'NOT ASSESSED'}</td>
                          <td className="py-1 pr-3 tabular-nums">{factor.alternative_contribution ?? 'NOT ASSESSED'}</td>
                          <td className="py-1 capitalize text-secondary-text">
                            {factor.change.replaceAll('_', ' ')}
                            {factor.delta != null ? ` (${factor.delta > 0 ? '+' : ''}${factor.delta})` : ''}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {delta.content_changes?.length ? (
                <p className="text-[0.8125rem] text-muted mt-2">Content changes: {delta.content_changes.join(', ')}</p>
              ) : null}
              {delta.new_impacts?.length ? (
                <p className="text-[0.8125rem] text-muted mt-1">New downstream impacts: {delta.new_impacts.join(', ')}</p>
              ) : null}
              {delta.resolved_impacts?.length ? (
                <p className="text-[0.8125rem] text-muted mt-0.5">Downstream impacts no longer present: {delta.resolved_impacts.join(', ')}</p>
              ) : null}
            </div>
          );
        })}
      </div>
    </SectionCard>
    {Object.entries(comparison.analyses).map(([label, analysis]) => (
      <details key={label} className="glass-card p-5 rounded-2xl border border-border">
        <summary className="text-base font-semibold text-white cursor-pointer">
          {label} — {riskScoreLabel(riskDisplayScore(analysis.risk_assessment))} ({String(riskDisplayLevel(analysis.risk_assessment) || 'NOT ASSESSED').toUpperCase()})
        </summary>
        <div className="mt-4">
          <AnalysisReport analysis={analysis} onEvidenceOpen={onEvidenceOpen} />
        </div>
      </details>
    ))}
    <Limitations limitations={comparison.limitations} conflicts={[]} />
  </motion.div>
);

const ChangeImpact = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [mode, setMode] = useState('single');
  const [scenario, setScenario] = useState('');
  const [currentDocument, setCurrentDocument] = useState('');
  const [proposedDocument, setProposedDocument] = useState('');
  const [currentScenario, setCurrentScenario] = useState('');
  const [alternatives, setAlternatives] = useState(['', '']);
  const [comparisonCurrentDocument, setComparisonCurrentDocument] = useState('');
  const [comparisonProposedDocs, setComparisonProposedDocs] = useState(['', '']);
  const [loading, setLoading] = useState(false);
  const [analysis, setAnalysis] = useState(null);
  const [comparison, setComparison] = useState(null);
  const [evidence, setEvidence] = useState(null);

  const currentFileInputRef = useRef(null);
  const proposedFileInputRef = useRef(null);
  const comparisonCurrentFileInputRef = useRef(null);
  const comparisonFileInputRefs = useRef({});

  // The app shell normally locks document scrolling for the chat workspace.
  // CIA is a full page, so temporarily restore document scrolling while it is
  // mounted and return the shell to its previous behavior when leaving.
  useEffect(() => {
    const scrollRoots = [document.documentElement, document.body, document.getElementById('root')].filter(Boolean);
    scrollRoots.forEach((element) => element.classList.add('document-scroll'));
    return () => scrollRoots.forEach((element) => element.classList.remove('document-scroll'));
  }, []);

  const openEvidence = (citation) => {
    if (!citation) return;
    const normalized = {
      ...citation,
      evidence: citation.evidence || citation.chunk_text || citation.preview || '',
      chunk_text: citation.chunk_text || citation.evidence || citation.preview || '',
    };
    setEvidence({
      citation: normalized,
      citations: [normalized],
      currentIndex: 0,
      file: null,
      page: normalized.pageNumber || normalized.page || 1,
      highlights: [],
      mode: 'enterprise',
      conversationId: undefined,
      evidenceContract: null,
      question: analysis?.scenario || scenario,
    });
  };

  useEffect(() => {
    const urlScenario = searchParams.get('scenario');
    if (urlScenario && !scenario) {
      setScenario(urlScenario);
    }
  }, [searchParams]);

  const handleFileUpload = (event, setter) => {
    const file = event.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (e) => {
      setter(e.target.result || '');
      toast.success(`Loaded ${file.name}`);
    };
    reader.onerror = () => {
      toast.error(`Could not read ${file.name}`);
    };
    reader.readAsText(file);
    event.target.value = '';
  };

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

  const setComparisonProposedDoc = (index) => (value) => {
    setComparisonProposedDocs((prev) => {
      const next = [...prev];
      next[index] = value;
      return next;
    });
  };

  const runComparison = async (event) => {
    event.preventDefault();
    const filledIndexes = alternatives
      .map((item, index) => (item.trim() ? index : null))
      .filter((index) => index !== null);
    if (!currentScenario.trim() || filledIndexes.length < 2) {
      toast.error('Comparison needs the current scenario and at least two alternatives');
      return;
    }
    setLoading(true);
    setComparison(null);
    try {
      // proposed_documents[i] maps to scenario i: 0 is the current scenario,
      // i > 0 is alternative i. Empty strings mark "no version given" so the
      // positional mapping survives partially filled inputs.
      const proposedDocuments = [
        comparisonProposedDocs[0] || '',
        ...filledIndexes.map((index) => comparisonProposedDocs[index + 1] || ''),
      ].map((doc) => doc.trim());
      const payload = {
        current_scenario: currentScenario.trim(),
        alternatives: filledIndexes.map((index) => alternatives[index].trim()),
      };
      if (comparisonCurrentDocument.trim()) payload.current_document = comparisonCurrentDocument.trim();
      if (proposedDocuments.some(Boolean)) payload.proposed_documents = proposedDocuments;
      const result = await compareChangeScenarios(payload);
      setComparison(result);
    } catch (error) {
      toast.error(error?.response?.data?.detail || 'Scenario comparison failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="cia-page min-h-screen flex flex-col">
      <Header workspace="enterprise" onBack={() => navigate('/chat/enterprise')} />
      <main className="cia-page-content px-5 sm:px-8 lg:px-10 py-6 sm:py-8 max-w-[1440px] w-full mx-auto space-y-8">
        <div className="flex items-center gap-3">
          <Activity className="w-6 h-6 text-primary" />
          <div>
            <h1 className="text-[1.75rem] sm:text-[2rem] font-semibold tracking-tight text-white">Change Impact & Risk Analyzer</h1>
            <p className="text-sm text-muted">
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
              className={`px-3.5 py-2 rounded-xl text-sm font-medium transition-all ${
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
              <label className="text-[0.8125rem] uppercase tracking-widest text-muted mb-1.5 block">
                Proposed change or hypothetical scenario
              </label>
              <textarea
                value={scenario}
                onChange={(event) => setScenario(event.target.value)}
                rows={3}
                aria-label="Proposed change or hypothetical scenario"
                placeholder="e.g. We plan to retire the legacy reporting integration and move Project Atlas to the new platform."
                className="w-full bg-white/[0.03] border border-border rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50 resize-y leading-relaxed"
              />
            </div>
            <details className="text-sm">
              <summary className="text-muted cursor-pointer hover:text-secondary-text">
                Compare document versions (optional)
              </summary>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mt-3">
                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label className="text-[0.8125rem] uppercase tracking-widest text-muted block">
                      Current version
                    </label>
                    <input
                      type="file"
                      ref={currentFileInputRef}
                      onChange={(e) => handleFileUpload(e, setCurrentDocument)}
                      className="hidden"
                      aria-label="Upload current version file"
                    />
                    <button
                      type="button"
                      onClick={() => currentFileInputRef.current?.click()}
                      className="flex items-center gap-1 text-[0.8125rem] text-primary hover:text-white transition-all font-medium"
                    >
                      <Upload className="w-3 h-3" />
                      Upload file
                    </button>
                  </div>
                  <textarea
                    value={currentDocument}
                    onChange={(event) => setCurrentDocument(event.target.value)}
                    rows={5}
                    aria-label="Current document version"
                    className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-primary/50 resize-y"
                  />
                </div>
                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label className="text-[0.8125rem] uppercase tracking-widest text-muted block">
                      Proposed version
                    </label>
                    <input
                      type="file"
                      ref={proposedFileInputRef}
                      onChange={(e) => handleFileUpload(e, setProposedDocument)}
                      className="hidden"
                      aria-label="Upload proposed version file"
                    />
                    <button
                      type="button"
                      onClick={() => proposedFileInputRef.current?.click()}
                      className="flex items-center gap-1 text-[0.8125rem] text-primary hover:text-white transition-all font-medium"
                    >
                      <Upload className="w-3 h-3" />
                      Upload file
                    </button>
                  </div>
                  <textarea
                    value={proposedDocument}
                    onChange={(event) => setProposedDocument(event.target.value)}
                    rows={5}
                    aria-label="Proposed document version"
                    className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-primary/50 resize-y"
                  />
                </div>
              </div>
            </details>
            <button
              type="submit"
              disabled={loading}
              className="gradient-btn px-4 py-2 rounded-xl text-sm font-medium disabled:opacity-50"
            >
              {loading ? 'Analyzing…' : 'Analyze impact'}
            </button>
          </form>
        ) : (
          <form onSubmit={runComparison} className="glass-card p-5 rounded-2xl border border-border space-y-4">
            <div>
              <label className="text-[0.8125rem] uppercase tracking-widest text-muted mb-1.5 block">
                Current scenario
              </label>
              <textarea
                value={currentScenario}
                onChange={(event) => setCurrentScenario(event.target.value)}
                rows={2}
                aria-label="Current scenario"
                className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-primary/50 resize-y"
              />
            </div>
            {alternatives.map((alternative, index) => (
              <div key={index}>
                <label className="text-[0.8125rem] uppercase tracking-widest text-muted mb-1.5 block">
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
                  className="w-full bg-white/[0.03] border border-border rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-primary/50 resize-y"
                />
              </div>
            ))}
            <details className="text-sm">
              <summary className="text-muted cursor-pointer hover:text-secondary-text">
                Compare document versions (optional)
              </summary>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mt-3">
                <DocumentVersionField
                  label="Baseline version (applies to all scenarios)"
                  value={comparisonCurrentDocument}
                  onValueChange={setComparisonCurrentDocument}
                  fileInputRef={comparisonCurrentFileInputRef}
                  onPickFile={() => comparisonCurrentFileInputRef.current?.click()}
                  onFileSelected={(e) => handleFileUpload(e, setComparisonCurrentDocument)}
                  textareaAriaLabel="Baseline document version for comparison"
                  uploadAriaLabel="Upload baseline version for comparison"
                />
                <DocumentVersionField
                  label="Proposed version — scenario 1 (current)"
                  value={comparisonProposedDocs[0] || ''}
                  onValueChange={setComparisonProposedDoc(0)}
                  fileInputRef={(el) => { comparisonFileInputRefs.current[0] = el; }}
                  onPickFile={() => comparisonFileInputRefs.current[0]?.click()}
                  onFileSelected={(e) => handleFileUpload(e, setComparisonProposedDoc(0))}
                  textareaAriaLabel="Proposed document version for scenario 1"
                  uploadAriaLabel="Upload proposed version for scenario 1"
                />
                {alternatives.map((_, index) => (
                  <DocumentVersionField
                    key={index}
                    label={`Proposed version — scenario ${index + 2} (alternative ${index + 1})`}
                    value={comparisonProposedDocs[index + 1] || ''}
                    onValueChange={setComparisonProposedDoc(index + 1)}
                    fileInputRef={(el) => { comparisonFileInputRefs.current[index + 1] = el; }}
                    onPickFile={() => comparisonFileInputRefs.current[index + 1]?.click()}
                    onFileSelected={(e) => handleFileUpload(e, setComparisonProposedDoc(index + 1))}
                    textareaAriaLabel={`Proposed document version for scenario ${index + 2}`}
                    uploadAriaLabel={`Upload proposed version for scenario ${index + 2}`}
                  />
                ))}
              </div>
            </details>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => {
                  setAlternatives([...alternatives, '']);
                  setComparisonProposedDocs([...comparisonProposedDocs, '']);
                }}
                className="ghost-btn px-3 py-1.5 rounded-lg text-sm"
              >
                + Add alternative
              </button>
              <button
                type="submit"
                disabled={loading}
                className="gradient-btn px-4 py-2 rounded-xl text-sm font-medium disabled:opacity-50"
              >
                {loading ? 'Comparing…' : 'Compare scenarios'}
              </button>
            </div>
          </form>
        )}

        {analysis && <AnalysisReport analysis={analysis} onEvidenceOpen={openEvidence} />}
        {comparison && <ComparisonReport comparison={comparison} onEvidenceOpen={openEvidence} />}
      </main>
      {evidence && (
        <Suspense fallback={<div className="fixed inset-0 z-[100] grid place-items-center bg-black/70 text-sm text-secondary-text">Opening evidence…</div>}>
          <EvidenceViewer {...evidence} onClose={() => setEvidence(null)} />
        </Suspense>
      )}
    </div>
  );
};

export default ChangeImpact;
