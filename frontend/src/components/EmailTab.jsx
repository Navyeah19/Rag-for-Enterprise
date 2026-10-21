import { useState, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import toast from 'react-hot-toast';
import {
  Mail,
  Send,
  Sparkles,
  RefreshCw,
  CheckCircle,
  XCircle,
  AlertCircle,
  Clock,
  ShieldCheck,
  FileText,
  Trash2,
  Lock,
} from 'lucide-react';
import {
  getEmailConfigStatus,
  generateEmailDraft,
  sendEmail,
  getEmailLog,
} from '../services/api';

const EmailTab = () => {
  const [command, setCommand] = useState('');
  const [isGenerating, setIsGenerating] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [draft, setDraft] = useState(null);
  const [configStatus, setConfigStatus] = useState(null);
  const [configLoading, setConfigLoading] = useState(true);
  const [emailLogs, setEmailLogs] = useState([]);
  const [logsLoading, setLogsLoading] = useState(true);
  const [sendSuccessMessage, setSendSuccessMessage] = useState('');
  const [sendErrorMessage, setSendErrorMessage] = useState('');

  // ── Fetch SMTP configuration status ──
  const fetchConfigStatus = useCallback(async () => {
    setConfigLoading(true);
    try {
      const data = await getEmailConfigStatus();
      setConfigStatus(data);
    } catch (err) {
      console.error('Failed to load email config status:', err);
    } finally {
      setConfigLoading(false);
    }
  }, []);

  // ── Fetch Email Log ──
  const fetchLogs = useCallback(async () => {
    setLogsLoading(true);
    try {
      const data = await getEmailLog(50);
      setEmailLogs(data?.emails || []);
    } catch (err) {
      console.error('Failed to load email logs:', err);
    } finally {
      setLogsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchConfigStatus();
    fetchLogs();
  }, [fetchConfigStatus, fetchLogs]);

  // ── Generate Draft from Natural Language Command ──
  const handleGenerateDraft = async (e) => {
    e?.preventDefault();
    if (!command.trim() || isGenerating) return;
    setIsGenerating(true);
    setSendSuccessMessage('');
    setSendErrorMessage('');
    try {
      const activeWorkspaceId = localStorage.getItem('active_workspace_id') || 'enterprise';
      const result = await generateEmailDraft({
        command: command.trim(),
        workspace: activeWorkspaceId,
      });

      setDraft({
        to: result.recipient || '',
        subject: result.subject || '',
        body: result.body || '',
        citations: result.citations || [],
        topic: result.topic || '',
      });

      if (!result.recipient) {
        toast('Draft generated. Please provide a recipient email address.', {
          icon: 'ℹ️',
        });
      } else {
        toast.success('Email draft generated and ready for review.');
      }
    } catch (err) {
      console.error('Draft generation failed:', err);
      toast.error(err.message || 'Failed to generate email draft');
    } finally {
      setIsGenerating(false);
    }
  };

  // ── Send Email explicitly on user click ──
  const handleSendEmail = async () => {
    if (!draft || !draft.to.trim() || isSending) return;
    setIsSending(true);
    setSendSuccessMessage('');
    setSendErrorMessage('');
    try {
      const res = await sendEmail({
        to: draft.to.trim(),
        subject: draft.subject.trim(),
        body: draft.body.trim(),
      });

      const successMsg = res.message || 'Email sent successfully.';
      setSendSuccessMessage(successMsg);
      toast.success(successMsg);
      setDraft(null);
      setCommand('');
    } catch (err) {
      console.error('Email sending failed:', err);
      const errMsg = err.message || 'Failed to send email. Check SMTP settings.';
      setSendErrorMessage(errMsg);
      toast.error(errMsg);
      return;
    } finally {
      setIsSending(false);
    }

    // Activity-log refresh is independent of send success: a failure here must
    // never be reported as a failed email delivery.
    await fetchLogs();
  };

  const handleCancelDraft = () => {
    setDraft(null);
    setSendSuccessMessage('');
    setSendErrorMessage('');
    toast('Email draft cancelled.', { icon: 'ℹ️' });
  };

  return (
    <div className="email-tab-layout space-y-5 pb-12">
      {/* ── Section Header ── */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-border/30">
        <div>
          <h2 className="text-lg font-bold text-white tracking-tight flex items-center gap-2.5">
            <span className="querya-brand-gradient w-8 h-8 rounded-xl flex items-center justify-center shadow-glow-sm">
              <Mail className="w-5 h-5 text-white" />
            </span>
            Gmail Email Assistant
          </h2>
          <p className="text-xs text-muted mt-1.5">
            Send grounded knowledge and policies via Gmail SMTP (smtp.gmail.com:587 with STARTTLS).
          </p>
        </div>

        <button
          onClick={() => {
            fetchConfigStatus();
            fetchLogs();
          }}
          className="ghost-btn flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs self-start md:self-auto"
          title="Refresh email diagnostics"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${configLoading || logsLoading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {/* ── SMTP Configuration Diagnostic Card ── */}
      <div className="smtp-config-section space-y-3">
        <div className="flex items-center justify-between">
          <span className="micro-label flex items-center gap-1.5 text-secondary-text">
            <ShieldCheck className="w-4 h-4 text-glow" /> Gmail SMTP Configuration
          </span>
          <span
            className={`status-pill ${
              configStatus?.configured
                ? 'bg-success/12 text-success border-success/30'
                : 'bg-error/12 text-error border-error/30'
            }`}
          >
            {configLoading
              ? 'Checking…'
              : configStatus?.configured
              ? 'Gmail SMTP Configured'
              : 'GMAIL_USERNAME / APP_PASSWORD Missing'}
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 text-xs">
          <div className="glass-raised p-3.5 rounded-xl">
            <span className="micro-label block mb-1">SMTP Host</span>
            <span className="font-mono text-white">{configStatus?.host || 'smtp.gmail.com'}</span>
          </div>
          <div className="glass-raised p-3.5 rounded-xl">
            <span className="micro-label block mb-1">Port & Protocol</span>
            <span className="font-mono text-white">587 (STARTTLS)</span>
          </div>
          <div className="glass-raised p-3.5 rounded-xl">
            <span className="micro-label block mb-1">Sender Address</span>
            <span className="font-mono text-glow truncate block" title={configStatus?.from_address || ''}>
              {configStatus?.masked_username || configStatus?.from_address || 'Not Set'}
            </span>
          </div>
          <div className="glass-raised p-3.5 rounded-xl">
            <span className="micro-label block mb-1">Auth Mode</span>
            <span className="font-mono text-success flex items-center gap-1">
              <Lock className="w-3 h-3" /> App Password
            </span>
          </div>
        </div>
      </div>

      {/* ── Natural Language Email Command Box ── */}
      <div className="glass-card p-5 space-y-4">
        <div>
          <h3 className="micro-label text-secondary-text flex items-center gap-2 text-[11px]">
            <Sparkles className="w-4 h-4 text-glow" /> Natural Language Email Agent
          </h3>
          <p className="text-xs text-muted mt-1.5">
            Type an instruction to retrieve knowledge, generate grounded content, and preview the email before sending.
          </p>
        </div>

        <form onSubmit={handleGenerateDraft} className="space-y-3">
          <div className="flex flex-col sm:flex-row gap-2">
            <input
              type="text"
              value={command}
              onChange={(e) => setCommand(e.target.value)}
              placeholder="e.g. Send the HR policy to abc@gmail.com, or Email the security guidelines to team@example.com..."
              className="flex-1 glass-input rounded-xl px-4 py-3 text-sm text-white placeholder-muted focus:outline-none"
            />
            <button
              type="submit"
              disabled={isGenerating || !command.trim()}
              className="gradient-btn flex items-center justify-center gap-2 px-5 py-3 rounded-xl text-sm font-semibold text-white disabled:opacity-50 transition-all whitespace-nowrap"
            >
              {isGenerating ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
              {isGenerating ? 'Generating Preview…' : 'Generate Email Preview'}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
            <span className="micro-label">Quick templates:</span>
            <button
              type="button"
              onClick={() => setCommand('Send the HR policy to abc@gmail.com')}
              className="text-glow hover:underline underline-offset-2"
            >
              "Send the HR policy to abc@gmail.com"
            </button>
            <span>•</span>
            <button
              type="button"
              onClick={() => setCommand('Email the leave policy to manager@example.com')}
              className="text-glow hover:underline underline-offset-2"
            >
              "Email the leave policy to manager@example.com"
            </button>
          </div>
        </form>
      </div>

      {/* ── Success and Error Banners ── */}
      {sendSuccessMessage && (
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="glass-card p-4 border-success/35 flex items-center justify-between text-success text-xs font-medium"
          style={{ boxShadow: '0 0 26px rgb(var(--success-rgb) / 0.12)' }}
        >
          <div className="flex items-center gap-2">
            <CheckCircle className="w-4 h-4" />
            <span>{sendSuccessMessage}</span>
          </div>
          <button
            onClick={() => setSendSuccessMessage('')}
            className="text-success hover:opacity-80"
          >
            Dismiss
          </button>
        </motion.div>
      )}

      {sendErrorMessage && (
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="glass-card p-4 border-error/35 flex items-center justify-between text-error text-xs font-medium"
          style={{ boxShadow: '0 0 26px rgb(var(--error-rgb) / 0.12)' }}
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4" />
            <span>{sendErrorMessage}</span>
          </div>
          <button
            onClick={() => setSendErrorMessage('')}
            className="text-error hover:opacity-80"
          >
            Dismiss
          </button>
        </motion.div>
      )}

      {/* ── Email Preview & Confirmation Card ── */}
      <AnimatePresence>
        {draft && (
          <motion.div
            initial={{ opacity: 0, scale: 0.98 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.98 }}
            className="glass-card p-6 border-glow/35 space-y-5 shadow-glow-sm"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
              <div className="flex items-center gap-2">
                <Mail className="w-4 h-4 text-glow" />
                <h3 className="micro-label text-secondary-text text-[11px]">
                  Email Preview (Confirmation Required)
                </h3>
              </div>
              <span className="status-pill bg-glow/10 text-glow border-glow/25">
                Grounded via Pinecone RAG
              </span>
            </div>

            {/* Recipient Input */}
            <div className="space-y-1.5">
              <label className="micro-label block">To (Recipient):</label>
              <input
                type="email"
                value={draft.to}
                onChange={(e) => setDraft({ ...draft, to: e.target.value })}
                placeholder="recipient@example.com"
                className="w-full glass-input rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none"
              />
            </div>

            {/* Subject Input */}
            <div className="space-y-1.5">
              <label className="micro-label block">Subject:</label>
              <input
                type="text"
                value={draft.subject}
                onChange={(e) => setDraft({ ...draft, subject: e.target.value })}
                placeholder="Email Subject"
                className="w-full glass-input rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none"
              />
            </div>

            {/* Body Content Textarea */}
            <div className="space-y-1.5">
              <label className="micro-label block">Body:</label>
              <textarea
                value={draft.body}
                onChange={(e) => setDraft({ ...draft, body: e.target.value })}
                rows={8}
                className="w-full glass-input rounded-xl p-3.5 text-sm text-white leading-relaxed focus:outline-none font-sans"
              />
            </div>

            {/* Citations Tag List */}
            {draft.citations?.length > 0 && (
              <div className="pt-3 border-t border-border/50">
                <span className="micro-label block mb-2">Verified Grounded Sources:</span>
                <div className="flex flex-wrap gap-1.5">
                  {draft.citations.map((cite, idx) => (
                    <span
                      key={idx}
                      className="status-pill bg-glow/10 text-glow border-glow/25 text-[10px]"
                    >
                      <FileText className="w-3 h-3" />
                      {typeof cite === 'string' ? cite : cite.documentName || cite.filename || 'Source'}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {/* Action Buttons: [Cancel] and [Send Email] */}
            <div className="flex items-center justify-end gap-3 pt-3 border-t border-border">
              <button
                type="button"
                onClick={handleCancelDraft}
                disabled={isSending}
                className="ghost-btn px-4 py-2 rounded-xl text-xs"
              >
                Cancel
              </button>

              <button
                type="button"
                onClick={handleSendEmail}
                disabled={isSending || !draft.to.trim()}
                className="gradient-btn flex items-center gap-2 px-5 py-2 rounded-xl text-xs font-semibold text-white disabled:opacity-50 transition-all"
              >
                {isSending ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
                {isSending ? 'Sending via Gmail SMTP…' : 'Send Email'}
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ── Recent Email Log Table ── */}
      <div className="glass-card p-5 space-y-4">
        <div className="flex items-center justify-between border-b border-border pb-3">
          <div>
            <h3 className="micro-label text-secondary-text text-[11px] flex items-center gap-2">
              <Clock className="w-4 h-4 text-glow" /> Email Activity & Delivery Log
            </h3>
            <p className="text-xs text-muted mt-1">
              Recent outbound emails dispatched via Gmail SMTP.
            </p>
          </div>
          <span className="status-pill text-secondary-text">
            {emailLogs.length} logged
          </span>
        </div>

        <div className="glass-raised overflow-x-auto rounded-xl">
          <table className="w-full text-left border-collapse text-xs">
            <thead>
              <tr className="text-muted">
                <th className="py-3 px-3 w-32">Timestamp</th>
                <th className="py-3 px-3 min-w-[160px]">Recipient (To)</th>
                <th className="py-3 px-3 min-w-[200px]">Subject</th>
                <th className="py-3 px-3 w-24 text-center">Status</th>
              </tr>
            </thead>
            <tbody>
              {logsLoading ? (
                <tr>
                  <td colSpan={4} className="py-8 text-center text-muted">
                    <div className="flex flex-col items-center justify-center space-y-2">
                      <RefreshCw className="w-5 h-5 text-glow animate-spin" />
                      <span className="text-xs">Loading email delivery log…</span>
                    </div>
                  </td>
                </tr>
              ) : emailLogs.length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-8 text-center text-muted">
                    No emails logged yet. Generate a preview above and send an email to view records.
                  </td>
                </tr>
              ) : (
                emailLogs.map((log, idx) => (
                  <tr key={log.id || idx} className="transition-colors">
                    <td className="py-2.5 px-3 text-muted whitespace-nowrap">
                      {log.created_at ? new Date(log.created_at).toLocaleString() : '—'}
                    </td>
                    <td className="py-2.5 px-3 text-white font-medium truncate max-w-[200px]" title={log.recipient || (log.recipients || []).join(', ')}>
                      {log.recipient || (log.recipients || []).join(', ') || '—'}
                    </td>
                    <td className="py-2.5 px-3 text-secondary-text truncate max-w-[260px]" title={log.subject || '—'}>
                      {log.subject || '—'}
                    </td>
                    <td className="py-2.5 px-3 text-center">
                      <span
                        className={`status-pill capitalize text-[10px] ${
                          log.status === 'sent'
                            ? 'bg-success/12 text-success border-success/25'
                            : log.status === 'failed'
                            ? 'bg-error/12 text-error border-error/25'
                            : 'bg-glow/12 text-glow border-glow/25'
                        }`}
                      >
                        {log.status || 'sent'}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

export default EmailTab;
