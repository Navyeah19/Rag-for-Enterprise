import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import toast from 'react-hot-toast';
import EmailTab from '../EmailTab';
import * as api from '../../services/api';

vi.mock('../../services/api', () => ({
  getEmailConfigStatus: vi.fn(),
  generateEmailDraft: vi.fn(),
  sendEmail: vi.fn(),
  getEmailLog: vi.fn(),
}));

vi.mock('react-hot-toast', () => {
  const toastFn = vi.fn();
  toastFn.success = vi.fn();
  toastFn.error = vi.fn();
  toastFn.loading = vi.fn();
  return {
    default: toastFn,
  };
});

describe('EmailTab Component', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getEmailConfigStatus.mockResolvedValue({
      configured: true,
      host: 'smtp.gmail.com',
      port: 587,
      use_tls: true,
      masked_username: 't***r@gmail.com',
      from_address: 'testuser@gmail.com',
    });
    api.getEmailLog.mockResolvedValue({
      emails: [
        {
          id: 1,
          recipient: 'recipient@gmail.com',
          subject: 'HR Policy',
          status: 'sent',
          timestamp: '2026-10-08T00:00:00Z',
        },
      ],
    });
  });

  it('renders Gmail Email Assistant header and SMTP configuration card', async () => {
    render(<EmailTab />);

    expect(screen.getByText(/Gmail Email Assistant/i)).toBeInTheDocument();
    expect(screen.getByText(/Natural Language Email Agent/i)).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText(/Gmail SMTP Configured/i)).toBeInTheDocument();
      expect(screen.getByText('smtp.gmail.com')).toBeInTheDocument();
      expect(screen.getByText('587 (STARTTLS)')).toBeInTheDocument();
    });
  });

  it('generates email preview when command is submitted without sending immediately', async () => {
    const user = userEvent.setup();
    api.generateEmailDraft.mockResolvedValue({
      recipient: 'abc@gmail.com',
      subject: 'HR Leave Policy',
      body: 'Employees receive 20 days paid leave per year.',
      citations: ['HR_Policy.pdf (Page 3)'],
      topic: 'HR leave policy',
    });

    render(<EmailTab />);

    const input = screen.getByPlaceholderText(/Send the HR policy to abc@gmail.com/i);
    await user.type(input, 'Send the HR policy to abc@gmail.com');

    const generateBtn = screen.getByRole('button', { name: /Generate Email Preview/i });
    await user.click(generateBtn);

    await waitFor(() => {
      expect(api.generateEmailDraft).toHaveBeenCalledWith(
        expect.objectContaining({ command: 'Send the HR policy to abc@gmail.com' })
      );
    });

    // Verify preview card appears
    await waitFor(() => {
      expect(screen.getByText(/Email Preview \(Confirmation Required\)/i)).toBeInTheDocument();
      expect(screen.getByDisplayValue('abc@gmail.com')).toBeInTheDocument();
      expect(screen.getByDisplayValue('HR Leave Policy')).toBeInTheDocument();
      expect(screen.getByDisplayValue(/Employees receive 20 days paid leave per year/i)).toBeInTheDocument();
      expect(screen.getByText('HR_Policy.pdf (Page 3)')).toBeInTheDocument();
    });

    // Crucial: sendEmail must NOT have been called yet!
    expect(api.sendEmail).not.toHaveBeenCalled();
  });

  it('cancels draft preview when Cancel button is clicked', async () => {
    const user = userEvent.setup();
    api.generateEmailDraft.mockResolvedValue({
      recipient: 'abc@gmail.com',
      subject: 'HR Policy',
      body: 'Policy content.',
      citations: [],
    });

    render(<EmailTab />);

    const input = screen.getByPlaceholderText(/Send the HR policy to abc@gmail.com/i);
    await user.type(input, 'Send the HR policy to abc@gmail.com');
    await user.click(screen.getByRole('button', { name: /Generate Email Preview/i }));

    await waitFor(() => {
      expect(screen.getByText(/Email Preview \(Confirmation Required\)/i)).toBeInTheDocument();
    });

    const cancelBtn = screen.getByRole('button', { name: /Cancel/i });
    await user.click(cancelBtn);

    await waitFor(() => {
      expect(screen.queryByText(/Email Preview \(Confirmation Required\)/i)).not.toBeInTheDocument();
    });
    expect(api.sendEmail).not.toHaveBeenCalled();
  });

  it('sends email when Send Email is explicitly clicked by the user', async () => {
    const user = userEvent.setup();
    api.generateEmailDraft.mockResolvedValue({
      recipient: 'abc@gmail.com',
      subject: 'HR Leave Policy',
      body: 'Grounded policy text.',
      citations: [],
    });

    api.sendEmail.mockResolvedValue({
      success: true,
      message: 'Email sent successfully.',
    });

    render(<EmailTab />);

    const input = screen.getByPlaceholderText(/Send the HR policy to abc@gmail.com/i);
    await user.type(input, 'Send the HR policy to abc@gmail.com');
    await user.click(screen.getByRole('button', { name: /Generate Email Preview/i }));

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Send Email/i })).toBeInTheDocument();
    });

    const sendBtn = screen.getByRole('button', { name: /Send Email/i });
    await user.click(sendBtn);

    await waitFor(() => {
      expect(api.sendEmail).toHaveBeenCalledWith({
        to: 'abc@gmail.com',
        subject: 'HR Leave Policy',
        body: 'Grounded policy text.',
      });
      expect(screen.getByText('Email sent successfully.')).toBeInTheDocument();
    });
  });

  it('displays error banner if sending fails', async () => {
    const user = userEvent.setup();
    api.generateEmailDraft.mockResolvedValue({
      recipient: 'abc@gmail.com',
      subject: 'HR Leave Policy',
      body: 'Grounded policy text.',
      citations: [],
    });

    api.sendEmail.mockRejectedValue(new Error('Gmail SMTP authentication failed.'));

    render(<EmailTab />);

    const input = screen.getByPlaceholderText(/Send the HR policy to abc@gmail.com/i);
    await user.type(input, 'Send the HR policy to abc@gmail.com');
    await user.click(screen.getByRole('button', { name: /Generate Email Preview/i }));

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Send Email/i })).toBeInTheDocument();
    });

    const sendBtn = screen.getByRole('button', { name: /Send Email/i });
    await user.click(sendBtn);

    await waitFor(() => {
      expect(screen.getByText('Gmail SMTP authentication failed.')).toBeInTheDocument();
    });
  });

  it('loads the activity & delivery log via getEmailLog and shows no error toast', async () => {
    render(<EmailTab />);

    await waitFor(() => {
      expect(api.getEmailLog).toHaveBeenCalled();
    });

    // The sent record from the mocked log must render in the activity table.
    await waitFor(() => {
      expect(screen.getByText('recipient@gmail.com')).toBeInTheDocument();
      expect(screen.getByText('HR Policy')).toBeInTheDocument();
    });

    // A successful activity-log load must never surface a "Not Found" error toast.
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('reports send success even when the activity-log refresh fails', async () => {
    const user = userEvent.setup();
    api.generateEmailDraft.mockResolvedValue({
      recipient: 'abc@gmail.com',
      subject: 'HR Leave Policy',
      body: 'Grounded policy text.',
      citations: [],
    });
    api.sendEmail.mockResolvedValue({
      success: true,
      message: 'Email sent successfully.',
    });
    // Initial load succeeds; the post-send refresh fails (e.g. transient 404).
    api.getEmailLog
      .mockResolvedValueOnce({ emails: [] })
      .mockRejectedValueOnce(new Error('Not Found'));

    render(<EmailTab />);

    const input = screen.getByPlaceholderText(/Send the HR policy to abc@gmail.com/i);
    await user.type(input, 'Send the HR policy to abc@gmail.com');
    await user.click(screen.getByRole('button', { name: /Generate Email Preview/i }));

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Send Email/i })).toBeInTheDocument();
    });
    await user.click(screen.getByRole('button', { name: /Send Email/i }));

    // The email itself succeeded and must be reported as such...
    await waitFor(() => {
      expect(screen.getByText('Email sent successfully.')).toBeInTheDocument();
    });
    // ...and the failed activity-log refresh must NOT be reported as an error.
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByText(/Failed to send email/i)).not.toBeInTheDocument();
  });
});
