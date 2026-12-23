/**
 * The chat bubble is the last hop for an image answer.
 *
 * Images arrive inside the persisted message metadata (the send path refetches
 * the conversation rather than trusting the POST body), so this guards that
 * `metadata.images` reaches the rendered bubble, keeps its provenance label, and
 * that ordinary text answers are unaffected.
 */
import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import MessageBubble from '../MessageBubble';
import e2ePayloads from './fixtures/e2eImagePayloads.json';

vi.mock('../../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getAccessToken: () => 'mock-token',
}));

const answer = (over = {}) => ({
  id: 'm1',
  role: 'assistant',
  content: 'Here is the architecture.',
  timestamp: '2026-10-23T10:00:00Z',
  citations: [],
  ...over,
});

describe('MessageBubble with images', () => {
  it('renders an annotated copy next to its original', () => {
    render(
      <MessageBubble
        message={answer({
          images: [
            {
              id: 'asset-9',
              kind: 'annotated',
              filename: 'annotated-floor_plan-9.png',
              url: '/images/assets/asset-9',
              caption: 'floor_plan.png — Engineering highlighted',
              original_url: '/knowledge/file/floor_plan.png',
              original_filename: 'floor_plan.png',
            },
          ],
          imageIntent: 'image_annotation',
        })}
      />
    );

    expect(screen.getByTestId('message-images')).toHaveAttribute('data-intent', 'image_annotation');
    expect(screen.getByText('Annotated copy')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Unmodified source image/ })).toHaveAttribute(
      'src',
      'http://127.0.0.1:8000/knowledge/file/floor_plan.png'
    );
  });

  it('renders no image section for a plain text answer', () => {
    render(<MessageBubble message={answer()} />);
    expect(screen.queryByTestId('message-images')).not.toBeInTheDocument();
  });

  it('never shows an image block on the user bubble', () => {
    render(
      <MessageBubble
        message={answer({
          role: 'user',
          images: [{ id: 'a', kind: 'generated', filename: 'x.png', url: '/images/assets/a', caption: 'x' }],
        })}
      />
    );
    expect(screen.queryByTestId('message-images')).not.toBeInTheDocument();
  });
});

const LABEL_BY_KIND = {
  generated: 'Generated',
  annotated: 'Annotated copy',
  knowledge_base: 'Knowledge-base image',
};

/**
 * Payloads below were captured from the running backend, so they pin what the
 * chat UI actually receives for each image capability.
 */
describe('MessageBubble with images captured from the real backend', () => {
  it.each(e2ePayloads.cases)('$name', (testCase) => {
    const [image] = testCase.images;

    render(
      <MessageBubble
        message={answer({ content: testCase.answer, images: testCase.images, imageIntent: testCase.intent })}
      />
    );

    expect(screen.getByTestId('message-images')).toHaveAttribute('data-intent', testCase.intent);
    expect(screen.getByText(LABEL_BY_KIND[image.kind])).toBeInTheDocument();
    // Backend captions can carry markdown line breaks, which queries compare collapsed.
    expect(screen.getByAltText(image.caption.replace(/\s+/g, ' '))).toHaveAttribute(
      'src',
      `http://127.0.0.1:8000${image.url}`
    );
    expect(screen.getByText(image.filename)).toBeInTheDocument();
  });

  it('labels the refused annotation as the unmodified source, not an edit', () => {
    const testCase = e2ePayloads.cases.find((item) => item.name === 'annotation_refused_unmodified_source');

    render(
      <MessageBubble
        message={answer({ content: testCase.answer, images: testCase.images, imageIntent: testCase.intent })}
      />
    );

    expect(screen.getByText(/Shown without any highlight/)).toBeInTheDocument();
    expect(screen.queryByText('Annotated copy')).not.toBeInTheDocument();
  });
});
