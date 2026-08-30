import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, act, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ChatInput from '../ChatInput';
import {
  installFakeSpeechRecognition,
  clearSpeechInstances,
  getSpeechInstances,
} from '../../test/speechMock';

const IDLE_LABEL = 'Use microphone input';
const LISTENING_LABEL = 'Stop recording';
const STOPPED_LABEL = 'Recording stopped — click to speak again';
const ERROR_LABEL = 'Microphone unavailable — click to retry';

const renderChatInput = (props = {}) =>
  render(<ChatInput onSend={props.onSend || vi.fn()} {...props} />);

const dispatchToEngine = (type, event) =>
  act(() => {
    const instances = getSpeechInstances();
    instances[instances.length - 1].dispatch(type, event);
  });

describe('ChatInput microphone UI', () => {
  beforeEach(() => {
    installFakeSpeechRecognition();
  });

  afterEach(() => {
    clearSpeechInstances();
  });

  it('renders the microphone button next to the chat input', () => {
    renderChatInput();
    const mic = screen.getByRole('button', { name: IDLE_LABEL });
    expect(mic).toBeInTheDocument();
    expect(mic).toHaveAttribute('data-status', 'idle');
  });

  it('starts in the idle state with no recording indicator', () => {
    renderChatInput();
    expect(screen.getByRole('button', { name: IDLE_LABEL })).toHaveAttribute(
      'data-status',
      'idle'
    );
    expect(screen.queryByText(/Listening… speak now/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Recording stopped/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Microphone unavailable — type instead/)).not.toBeInTheDocument();
  });

  it('shows the recording state when the microphone is clicked', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await user.click(screen.getByRole('button', { name: IDLE_LABEL }));

    const mic = screen.getByRole('button', { name: LISTENING_LABEL });
    expect(mic).toHaveAttribute('data-status', 'listening');
    expect(screen.getByText(/Listening… speak now/)).toBeInTheDocument();

    const instances = getSpeechInstances();
    expect(instances).toHaveLength(1);
    expect(instances[0].started).toBe(true);
  });

  it('shows the stop state after the user stops recording', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await user.click(screen.getByRole('button', { name: IDLE_LABEL }));
    await user.click(screen.getByRole('button', { name: LISTENING_LABEL }));

    expect(screen.getByRole('button', { name: STOPPED_LABEL })).toHaveAttribute(
      'data-status',
      'stopped'
    );
    expect(screen.getByText(/Recording stopped/)).toBeInTheDocument();
    expect(getSpeechInstances()[0].stopped).toBe(true);
  });

  it('shows the permission-denied state and keeps normal text input usable', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    renderChatInput({ onSend });

    await user.click(screen.getByRole('button', { name: IDLE_LABEL }));
    dispatchToEngine('error', { error: 'not-allowed' });

    const mic = screen.getByRole('button', { name: ERROR_LABEL });
    expect(mic).toHaveAttribute('data-status', 'error');
    expect(screen.getByText(/Microphone unavailable — type instead/)).toBeInTheDocument();

    // The chat input remains fully usable after the denial.
    const textarea = screen.getByPlaceholderText('Ask anything...');
    expect(textarea).toBeEnabled();
    await user.type(textarea, 'what is the leave policy');
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    expect(onSend).toHaveBeenCalledWith('what is the leave policy');
    expect(textarea).toHaveValue('');
  });

  it('does not downgrade the permission error when the engine fires end', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await user.click(screen.getByRole('button', { name: IDLE_LABEL }));
    dispatchToEngine('error', { error: 'service-not-allowed' });
    dispatchToEngine('end');

    expect(screen.getByRole('button', { name: ERROR_LABEL })).toHaveAttribute(
      'data-status',
      'error'
    );
  });

  it('lets the user retry after a denial', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await user.click(screen.getByRole('button', { name: IDLE_LABEL }));
    dispatchToEngine('error', { error: 'not-allowed' });

    await user.click(screen.getByRole('button', { name: ERROR_LABEL }));
    expect(screen.getByRole('button', { name: LISTENING_LABEL })).toHaveAttribute(
      'data-status',
      'listening'
    );
    expect(getSpeechInstances()).toHaveLength(2);
  });
});

describe('ChatInput normal typed input', () => {
  afterEach(() => {
    clearSpeechInstances();
  });

  it('sends typed text through the normal path', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    renderChatInput({ onSend });

    const textarea = screen.getByPlaceholderText('Ask anything...');
    await user.type(textarea, 'hello world');
    await user.click(screen.getByRole('button', { name: 'Send message' }));

    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend).toHaveBeenCalledWith('hello world');
    expect(textarea).toHaveValue('');
  });

  it('sends typed text with the Enter key', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    renderChatInput({ onSend });

    await user.type(screen.getByPlaceholderText('Ask anything...'), 'typed query{Enter}');
    expect(onSend).toHaveBeenCalledWith('typed query');
  });

  it('does not send empty or whitespace-only input', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    renderChatInput({ onSend });

    await user.type(screen.getByPlaceholderText('Ask anything...'), '   ');
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    expect(onSend).not.toHaveBeenCalled();
  });

  it('hides the microphone button when speech recognition is unsupported', () => {
    clearSpeechInstances();
    renderChatInput();
    expect(screen.queryByRole('button', { name: /microphone/i })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Ask anything...')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send message' })).toBeInTheDocument();
  });
});

describe('ChatInput speech-to-text insertion', () => {
  beforeEach(() => {
    installFakeSpeechRecognition();
  });

  afterEach(() => {
    clearSpeechInstances();
  });

  const startRecording = async (user) => {
    await user.click(screen.getByRole('button', { name: IDLE_LABEL }));
  };

  it('inserts a successful transcription into the chat input', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await startRecording(user);
    dispatchToEngine('result', { results: [[{ transcript: 'what is the leave policy' }]] });

    const textarea = screen.getByPlaceholderText('Ask anything...');
    expect(textarea).toHaveValue('what is the leave policy');
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled();
  });

  it('appends the transcription to existing text in the input', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await user.type(screen.getByPlaceholderText('Ask anything...'), 'and also');
    await startRecording(user);
    dispatchToEngine('result', { results: [[{ transcript: 'summarize the handbook' }]] });

    expect(screen.getByPlaceholderText('Ask anything...')).toHaveValue(
      'and also summarize the handbook'
    );
  });

  it('does not duplicate overlapping cumulative results within a session', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await startRecording(user);
    dispatchToEngine('result', { results: [[{ transcript: 'hello world' }]] });
    // A later final result carries the full accumulated transcript.
    dispatchToEngine('result', {
      results: [[{ transcript: 'hello world' }], [{ transcript: 'goodbye' }]],
    });

    expect(screen.getByPlaceholderText('Ask anything...')).toHaveValue('hello world goodbye');
  });

  it('ignores empty transcriptions without touching the input', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await user.type(screen.getByPlaceholderText('Ask anything...'), 'existing note');
    await startRecording(user);
    dispatchToEngine('result', { results: [[{ transcript: '   ' }]] });

    expect(screen.getByPlaceholderText('Ask anything...')).toHaveValue('existing note');
  });

  it('keeps the input usable and shows the error on recognition failure', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    renderChatInput({ onSend });
    await startRecording(user);
    dispatchToEngine('error', { error: 'no-speech' });

    expect(screen.getByRole('button', { name: ERROR_LABEL })).toHaveAttribute(
      'data-status',
      'error'
    );
    expect(screen.getByText(/Microphone unavailable — type instead/)).toBeInTheDocument();

    const textarea = screen.getByPlaceholderText('Ask anything...');
    expect(textarea).toBeEnabled();
    await user.type(textarea, 'typed question');
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    expect(onSend).toHaveBeenCalledWith('typed question');
  });

  it('lets the user edit a transcription before sending it', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    renderChatInput({ onSend });
    await startRecording(user);
    dispatchToEngine('result', { results: [[{ transcript: 'hello world' }]] });

    const textarea = screen.getByPlaceholderText('Ask anything...');
    await user.type(textarea, '!'); // append while editing
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    expect(onSend).toHaveBeenCalledWith('hello world!');
  });

  it('starts a fresh insertion buffer on the next recording session', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await startRecording(user);
    dispatchToEngine('result', { results: [[{ transcript: 'first sentence' }]] });
    await user.click(screen.getByRole('button', { name: LISTENING_LABEL })); // stop
    await user.click(screen.getByRole('button', { name: STOPPED_LABEL })); // restart
    dispatchToEngine('result', { results: [[{ transcript: 'second sentence' }]] });

    expect(screen.getByPlaceholderText('Ask anything...')).toHaveValue(
      'first sentence second sentence'
    );
  });

  it('corrects spelling before inserting the transcript into the input', async () => {
    const user = userEvent.setup();
    renderChatInput();
    await startRecording(user);
    dispatchToEngine('result', {
      results: [[{ transcript: 'Whta is teh company policy?' }]],
    });

    const textarea = screen.getByPlaceholderText('Ask anything...');
    expect(textarea).toHaveValue('What is the company policy?');
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled();
  });

  it('keeps the corrected transcript editable before sending', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    renderChatInput({ onSend });
    await startRecording(user);
    dispatchToEngine('result', { results: [[{ transcript: 'Whta is teh policy?' }]] });

    const textarea = screen.getByPlaceholderText('Ask anything...');
    expect(textarea).toHaveValue('What is the policy?');
    // User refines the corrected text, then only the final text is sent.
    await user.type(textarea, ' for interns');
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    expect(onSend).toHaveBeenCalledWith('What is the policy? for interns');
  });
});
