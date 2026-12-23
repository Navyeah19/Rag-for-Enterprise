import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ModelUsageTab from '../ModelUsageTab';

const api = vi.hoisted(() => ({
  adminModelUsage: vi.fn(),
  adminSetActiveModel: vi.fn(),
  adminSetModelLimit: vi.fn(),
}));

vi.mock('../../services/api', () => api);
vi.mock('react-hot-toast', () => ({
  default: { success: vi.fn(), error: vi.fn() },
}));

describe('ModelUsageTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.adminModelUsage.mockResolvedValue({
      active_model: { provider: 'groq', model: 'openai/gpt-oss-120b' },
      available_models: [
        { provider: 'groq', model: 'openai/gpt-oss-120b' },
        { provider: 'gemini', model: 'gemini-2.5-flash' },
      ],
      today: [
        {
          provider: 'groq',
          model: 'openai/gpt-oss-120b',
          requests: 500,
          successful_requests: 500,
          input_tokens: 12000,
          output_tokens: 8000,
        },
        {
          provider: 'gemini',
          model: 'gemini-2.5-flash',
          requests: 300,
          successful_requests: 300,
          input_tokens: 5000,
          output_tokens: 2000,
        },
      ],
      all_time: [],
      daily_limits: {
        'groq:openai/gpt-oss-120b': 1000,
        'gemini:gemini-2.5-flash': 1500,
      },
      tracking_started_at: '2026-12-01T00:00:00Z',
    });
    api.adminSetActiveModel.mockResolvedValue({ active_model: { provider: 'gemini', model: 'gemini-2.5-flash' } });
    api.adminSetModelLimit.mockResolvedValue({ provider: 'groq', model: 'openai/gpt-oss-120b', daily_limit: 2000 });
  });

  it('shows used and remaining percentages with progress bars and sliders for each LLM', async () => {
    render(<ModelUsageTab />);

    expect(await screen.findByText('50% used')).toBeInTheDocument();
    expect(screen.getByText('50% remaining')).toBeInTheDocument();
    expect(screen.getByText('20% used')).toBeInTheDocument();
    expect(screen.getByText('80% remaining')).toBeInTheDocument();
    expect(screen.getAllByRole('progressbar')).toHaveLength(2);
    expect(screen.getAllByRole('slider')).toHaveLength(2);
  });

  it('recalculates percentages live when adjusting a model limit slider and persists on release', async () => {
    render(<ModelUsageTab />);
    const sliders = await screen.findAllByRole('slider');

    fireEvent.change(sliders[0], { target: { value: '2000' } });
    expect(screen.getByText('25% used')).toBeInTheDocument();
    expect(screen.getByText('75% remaining')).toBeInTheDocument();

    fireEvent.mouseUp(sliders[0]);
    await waitFor(() =>
      expect(api.adminSetModelLimit).toHaveBeenCalledWith({
        provider: 'groq',
        model: 'openai/gpt-oss-120b',
        daily_limit: 2000,
      })
    );
  });
});
