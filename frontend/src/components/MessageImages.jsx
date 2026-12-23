import { useState } from 'react';
import { motion } from 'framer-motion';
import { ExternalLink, ImageOff, ImageIcon, Layers, Sparkles } from 'lucide-react';
import { API_URL } from '../services/api';

/**
 * Images attached to an assistant answer.
 *
 * A generated picture, the real knowledge-base file, and an annotated copy of
 * that file are different claims about provenance, so each one is labelled with
 * its kind and its source filename rather than shown as an anonymous thumbnail.
 */

const KIND_META = {
  generated: { label: 'Generated', icon: Sparkles, className: 'bg-violet-500/10 border-violet-500/25 text-violet-200' },
  annotated: { label: 'Annotated copy', icon: Layers, className: 'bg-amber-500/10 border-amber-500/25 text-amber-200' },
  knowledge_base: { label: 'Knowledge-base image', icon: ImageIcon, className: 'bg-primary/10 border-primary/25 text-primary' },
};

const withToken = (url) => {
  if (!url) return '';
  return `${API_URL || ''}${url}`;
};

function ImageFrame({ src, alt, caption, filename, note, onOpen, openLabel }) {
  const [state, setState] = useState('loading');

  return (
    <figure className="glass-card overflow-hidden">
      <div className="relative bg-black/40 flex items-center justify-center min-h-[140px]">
        {state === 'loading' && (
          <div className="absolute inset-0 animate-pulse bg-white/5" data-testid="image-loading" />
        )}
        {state === 'error' ? (
          <div className="flex flex-col items-center gap-2 py-8 text-muted">
            <ImageOff className="w-5 h-5" />
            <p className="text-[0.8125rem]">This image could not be loaded.</p>
          </div>
        ) : (
          <img
            src={src}
            alt={alt}
            crossOrigin="use-credentials"
            loading="lazy"
            onLoad={() => setState('loaded')}
            onError={() => setState('error')}
            className={`relative max-h-80 w-auto max-w-full object-contain transition-opacity ${
              state === 'loaded' ? 'opacity-100' : 'opacity-0'
            }`}
          />
        )}
      </div>
      {(caption || filename || note || onOpen) && (
        <figcaption className="px-3.5 py-3 space-y-1.5">
          {caption && <p className="text-sm text-secondary-text leading-relaxed">{caption}</p>}
          {filename && <p className="text-[0.8125rem] text-muted break-all">{filename}</p>}
          {note && <p className="text-[0.8125rem] text-muted/80 leading-relaxed">{note}</p>}
          {onOpen && (
            <button
              type="button"
              onClick={onOpen}
              className="flex items-center gap-1.5 text-sm font-medium text-primary hover:text-white transition-colors"
            >
              <ExternalLink className="w-3.5 h-3.5" />
              <span>{openLabel || 'Open source'}</span>
            </button>
          )}
        </figcaption>
      )}
    </figure>
  );
}

const MessageImages = ({ images = [], intent, onOpenEvidence, query }) => {
  if (!images.length) return null;

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      className="mt-3 w-full space-y-3"
      data-testid="message-images"
      data-intent={intent || ''}
    >
      {images.map((image, index) => {
        const meta = KIND_META[image.kind] || KIND_META.knowledge_base;
        const Icon = meta.icon;
        const citation = {
          documentName: image.document || image.filename,
          filename: image.document || image.filename,
        };
        return (
          <div key={image.id || `${image.filename}-${index}`} className="space-y-2">
            <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-[0.8125rem] font-medium ${meta.className}`}>
              <Icon className="w-3 h-3" />
              {meta.label}
            </span>
            <div className={`grid gap-3 ${image.original_url ? 'grid-cols-1 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]' : 'grid-cols-1'}`}>
              <ImageFrame
                src={withToken(image.url)}
                alt={image.caption || image.filename || 'Assistant image'}
                caption={image.caption}
                filename={image.filename}
                note={image.note}
                onOpen={
                  image.kind === 'knowledge_base' && onOpenEvidence
                    ? () => onOpenEvidence(citation, index, images, null, query || '')
                    : undefined
                }
                openLabel="Open in evidence viewer"
              />
              {image.original_url && (
                <ImageFrame
                  src={withToken(image.original_url)}
                  alt={`Unmodified source image ${image.original_filename || ''}`}
                  caption="Original, unmodified"
                  filename={image.original_filename}
                  onOpen={
                    onOpenEvidence
                      ? () => onOpenEvidence(citation, index, images, null, query || '')
                      : undefined
                  }
                  openLabel="Open original"
                />
              )}
            </div>
          </div>
        );
      })}
    </motion.div>
  );
};

export default MessageImages;
