import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

vi.mock('../../services/api', () => ({
  API_URL: 'http://api.test',
  getAccessToken: () => 'token-123',
}));

import MessageImages from '../MessageImages';

const GENERATED = {
  id: 'asset-1',
  kind: 'generated',
  filename: 'generated-rag-architecture-1.png',
  url: '/images/assets/asset-1',
  caption: 'an enterprise RAG architecture',
  prompt: 'an enterprise RAG architecture',
  provider: 'pollinations',
  note: 'Generated for this request. Not retrieved from the knowledge base.',
};

const ANNOTATED = {
  id: 'asset-2',
  kind: 'annotated',
  filename: 'annotated-floor_plan-2.png',
  url: '/images/assets/asset-2',
  caption: 'floor_plan.png — Engineering highlighted',
  document: 'floor_plan.png',
  original_url: '/knowledge/file/floor_plan.png',
  original_filename: 'floor_plan.png',
  note: 'Annotated copy of floor_plan.png; the original file is unchanged.',
};

const KNOWLEDGE_BASE = {
  id: 'kb:01_architecture.png',
  kind: 'knowledge_base',
  filename: '01_architecture.png',
  url: '/knowledge/file/01_architecture.png',
  caption: 'Enterprise RAG system architecture diagram',
  document: '01_architecture.png',
};

const srcOf = (alt) => screen.getByRole('img', { name: alt }).getAttribute('src');

describe('MessageImages', () => {
  beforeEach(() => vi.clearAllMocks());

  it('renders nothing when the answer has no images', () => {
    const { container } = render(<MessageImages images={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('labels a generated image as generated and names its file', () => {
    render(<MessageImages images={[GENERATED]} intent="image_generation" />);

    expect(screen.getByText('Generated')).toBeInTheDocument();
    expect(screen.getByText(GENERATED.filename)).toBeInTheDocument();
    expect(screen.getByText(/Not retrieved from the knowledge base/)).toBeInTheDocument();
  });

  it('loads images through the session cookie without a URL token', () => {
    render(<MessageImages images={[GENERATED]} />);

    expect(srcOf(GENERATED.caption)).toBe('http://api.test/images/assets/asset-1');
  });

  it('shows an annotated copy beside the unmodified original', () => {
    render(<MessageImages images={[ANNOTATED]} intent="image_annotation" />);

    expect(screen.getByText('Annotated copy')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Unmodified source image/ })).toBeInTheDocument();
    expect(srcOf(/Unmodified source image/)).toContain('/knowledge/file/floor_plan.png');
    expect(screen.getByText('Original, unmodified')).toBeInTheDocument();
  });

  it('offers the evidence viewer for a knowledge-base image', () => {
    const onOpenEvidence = vi.fn();
    render(<MessageImages images={[KNOWLEDGE_BASE]} intent="image_retrieval" onOpenEvidence={onOpenEvidence} query="show me" />);

    fireEvent.click(screen.getByText('Open in evidence viewer'));

    expect(onOpenEvidence).toHaveBeenCalledWith(
      expect.objectContaining({ documentName: '01_architecture.png' }),
      0,
      [KNOWLEDGE_BASE],
      null,
      'show me'
    );
  });

  it('keeps a placeholder while the image loads and reports a failure', () => {
    const { rerender } = render(<MessageImages images={[GENERATED]} />);
    expect(screen.getByTestId('image-loading')).toBeInTheDocument();

    rerender(<MessageImages images={[GENERATED]} />);
    fireEvent.load(screen.getByRole('img', { name: GENERATED.caption }));
    expect(screen.queryByTestId('image-loading')).not.toBeInTheDocument();

    rerender(<MessageImages images={[ANNOTATED]} />);
    fireEvent.error(screen.getByRole('img', { name: ANNOTATED.caption }));
    expect(screen.getByText('This image could not be loaded.')).toBeInTheDocument();
  });

  it('falls back to a neutral label for an unknown kind', () => {
    render(<MessageImages images={[{ ...GENERATED, kind: 'screenshot', note: undefined }]} />);
    expect(screen.getByText('Knowledge-base image')).toBeInTheDocument();
  });
});
