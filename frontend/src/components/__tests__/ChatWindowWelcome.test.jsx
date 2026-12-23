import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import ChatWindow from '../ChatWindow';
import { MODES } from '../../context/AppContext';

const UPLOAD_HEADLINE =
  'Drop in your files, then ask anything, answered with page-level evidence.';

vi.mock('../MessageBubble', () => ({ default: () => null }));
vi.mock('../TypingIndicator', () => ({ default: () => null }));
vi.mock('../EvidenceViewer', () => ({ default: () => null }));
vi.mock('../ChatInput', () => ({
  default: ({ placeholder, isWelcome, showAttach }) => (
    <div data-testid="chat-input" data-welcome={String(isWelcome)} data-attach={String(showAttach)}>
      {placeholder}
    </div>
  ),
}));

const emptyConversation = { id: 'c1', messages: [] };

const renderWindow = (props) =>
  render(<ChatWindow conversation={emptyConversation} onSend={vi.fn()} {...props} />);

describe('ChatWindow welcome scene', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('keeps the emerald welcome scene free of decorative celestial artwork', () => {
    const enterprise = renderWindow({ workspace: MODES.COMPANY });
    expect(enterprise.container.querySelector('.welcome-moon-arc')).toBeNull();
    expect(enterprise.container.querySelector('div.querya-chat-scroll.is-welcome-scene')).toBeTruthy();
    enterprise.unmount();

    const upload = renderWindow({ workspace: MODES.UPLOAD });
    expect(upload.container.querySelector('.welcome-moon-arc')).toBeNull();
    expect(upload.container.querySelector('div.querya-chat-scroll.is-welcome-scene')).toBeTruthy();
    upload.unmount();
  });

  it('renders the upload headline with the enterprise serif-italic treatment', () => {
    const { container } = renderWindow({ workspace: MODES.UPLOAD });
    const headline = container.querySelector('h2');
    expect(headline.textContent).toBe(UPLOAD_HEADLINE);
    expect(headline.className).toContain('font-sans');
    expect(headline.className).not.toContain('italic');
    expect(headline.querySelector('.text-glow')).toBeTruthy();
    expect(headline.closest('.querya-welcome-content')).toBeTruthy();
  });

  it('gives both workspaces the identical hero styling', () => {
    const enterprise = renderWindow({ workspace: MODES.COMPANY });
    const enterpriseHeadline = enterprise.container.querySelector('h2').className;
    enterprise.unmount();

    const upload = renderWindow({ workspace: MODES.UPLOAD });
    expect(upload.container.querySelector('h2').className).toBe(enterpriseHeadline);
    upload.unmount();
  });

  it('keeps upload guidance and suggestions', () => {
    renderWindow({ workspace: MODES.UPLOAD, hasUploads: false });
    expect(screen.getByText('Upload files using the panel or paperclip, then start asking questions.')).toBeTruthy();
    expect(screen.getByText('Summarize this document')).toBeTruthy();
    expect(screen.queryByText('What is our company leave policy?')).toBeNull();
  });

  it('switches the upload guidance once files exist', () => {
    renderWindow({ workspace: MODES.UPLOAD, hasUploads: true });
    expect(screen.getByText('Your files are ready. Ask anything about them.')).toBeTruthy();
  });

  it('uses the welcome dock and attach controls for the upload mode', () => {
    renderWindow({ workspace: MODES.UPLOAD });
    const input = screen.getByTestId('chat-input');
    expect(input.dataset.welcome).toBe('true');
    expect(input.dataset.attach).toBe('true');
    expect(input.textContent).toBe('Ask about your uploaded documents...');
  });
});
