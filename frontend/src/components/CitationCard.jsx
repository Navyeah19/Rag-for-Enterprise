import { motion } from 'framer-motion';
import {
  FileText,
  ImageIcon,
  Table2,
  Presentation,
  FileCode,
  Eye,
  ExternalLink,
} from 'lucide-react';
import {
  detectSourceType,
  getLocationLabel,
  getSimilarityScore,
  formatScore,
} from '../utils/citationUtils';

const CitationCard = ({ citation, index = 0, onOpen, allCitations = [] }) => {
  const name = typeof citation === 'string' ? citation : (citation?.documentName || citation?.filename || 'Document');
  const type = detectSourceType(citation);
  const location = getLocationLabel(citation);
  const isVisual = citation?.evidenceType === 'visual' || type === 'image';
  const score = getSimilarityScore(citation);

  const getIcon = () => {
    switch (type) {
      case 'spreadsheet':
        return <Table2 className="w-3.5 h-3.5 text-emerald-400" />;
      case 'presentation':
        return <Presentation className="w-3.5 h-3.5 text-amber-400" />;
      case 'image':
        return <ImageIcon className="w-3.5 h-3.5 text-purple-400" />;
      case 'document':
        return <FileCode className="w-3.5 h-3.5 text-sky-400" />;
      default:
        return <FileText className="w-3.5 h-3.5 text-primary" />;
    }
  };

  const getIconBg = () => {
    switch (type) {
      case 'spreadsheet':
        return 'bg-emerald-500/15 border-emerald-500/20';
      case 'presentation':
        return 'bg-amber-500/15 border-amber-500/20';
      case 'image':
        return 'bg-purple-500/15 border-purple-500/20';
      case 'document':
        return 'bg-sky-500/15 border-sky-500/20';
      default:
        return 'bg-primary/15 border-primary/20';
    }
  };

  const handleClick = () => {
    if (onOpen) onOpen(citation, index, allCitations);
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: index * 0.06 }}
      onClick={handleClick}
      className={`group relative flex items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.04] border border-border/80 ${
        onOpen ? 'cursor-pointer hover:border-primary/50 hover:bg-white/[0.08] hover:shadow-lg hover:shadow-primary/5 transition-all' : ''
      }`}
    >
      <div className="flex items-center gap-2.5 min-w-0 flex-1">
        <div className={`w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0 border ${getIconBg()}`}>
          {getIcon()}
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-white truncate group-hover:text-primary-light transition-colors" title={name}>
            {name}
          </p>
          <div className="flex items-center gap-1.5 mt-0.5">
            <span className="text-[11px] text-muted truncate">
              {location}
            </span>
            {score != null && (
              <span className="text-[10px] px-1.5 py-0.2 rounded bg-white/10 text-white/70 font-mono">
                {formatScore(score)}
              </span>
            )}
          </div>
        </div>
      </div>

      {onOpen && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            handleClick();
          }}
          className="flex items-center gap-1 px-2 py-1 rounded-lg bg-primary/10 border border-primary/20 text-primary-light text-[11px] font-medium opacity-80 group-hover:opacity-100 group-hover:bg-primary group-hover:text-white transition-all flex-shrink-0"
          title="Preview evidence location"
        >
          <Eye className="w-3 h-3" />
          <span>Preview</span>
        </button>
      )}
    </motion.div>
  );
};

export default CitationCard;
