import { useState, useEffect, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { motion, AnimatePresence } from 'framer-motion';
import toast from 'react-hot-toast';
import {
  Mail,
  Send,
  Sparkles,
  RefreshCw,
  CheckCircle,
  AlertCircle,
  Clock,
  FileText,
  Eye,
  Pencil,
  X,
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
  const [emailLogLimit, setEmailLogLimit] = useState(5);
  const [logsLoading, setLogsLoading] = useState(true);
  const [sendSuccessMessage, setSendSuccessMessage] = useState('');
  const [sendErrorMessage, setSendErrorMessage] = useState('');
  const [previewMode, setPreviewMode] = useState('edit');
  const [modalOpen, setModalOpen] = useState(false);
  const visibleEmailLogs = emailLogs.slice(0, emailLogLimit);
  const hasMoreEmailLogs = emailLogs.length > emailLogLimit;
  const sentEmails = visibleEmailLogs.filter((email) => (email.status || 'sent').toLowerCase() === 'sent').length;
  const failedEmails = visibleEmailLogs.filter((email) => (email.status || '').toLowerCase() === 'failed').length;
  const draftEmails = visibleEmailLogs.filter((email) => (email.status || '').toLowerCase() === 'draft').length;
  const sentArc = visibleEmailLogs.length ? (sentEmails / visibleEmailLogs.length) * 326.7 : 0;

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
  const fetchLogs = useCallback(async (limit = 5) => {
    setLogsLoading(true);
    try {
      const data = await getEmailLog(limit + 1);
      setEmailLogs(data?.emails || []);
    } catch (err) {
      console.error('Failed to load email logs:', err);
    } finally {
      setLogsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchConfigStatus();
    fetchLogs(5);
  }, [fetchConfigStatus, fetchLogs]);

  // ── Generate Draft from Natural Language Command ──
  const handleGenerateDraft = async (e) => {
    e?.preventDefault();
    if (!command.trim() || isGenerating) return;
    setIsGenerating(true);
    setModalOpen(true);
    setSendSuccessMessage('');
    setSendErrorMessage('');
    try {
      const activeWorkspaceId = localStorage.getItem('active_workspace_id') || 'enterprise';
      const result = await generateEmailDraft({
        command: command.trim(),
        workspace: activeWorkspaceId,
      });

      setDraft({
        recipientName: result.recipient_name || '',
        to: result.recipient || '',
        subject: result.subject || '',
        body: result.body || '',
        citations: result.citations || [],
        topic: result.topic || '',
      });
      setPreviewMode('edit');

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
      if (!draft) setModalOpen(false);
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
      setModalOpen(false);
      setCommand('');
    } catch (err) {
      console.error('Email sending failed:', err);
      const errMsg = err.message || 'Failed to send email. Check the email setup and try again.';
      setSendErrorMessage(errMsg);
      toast.error(errMsg);
      return;
    } finally {
      setIsSending(false);
    }

    // Activity-log refresh is independent of send success: a failure here must
    // never be reported as a failed email delivery.
    await fetchLogs(emailLogLimit);
  };

  const handleCancelDraft = () => {
    setDraft(null);
    setModalOpen(false);
    setSendSuccessMessage('');
    setSendErrorMessage('');
    toast('Email draft cancelled.', { icon: 'ℹ️' });
  };

  useEffect(() => {
    if (!modalOpen) return undefined;
    const onKeyDown = (event) => {
      if (event.key === 'Escape' && !isSending) setModalOpen(false);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [modalOpen, isSending]);

  const handleRecipientNameChange = (nextName) => {
    setDraft((current) => {
      if (!current) return current;
      const prevName = (current.recipientName || '').trim();
      let nextBody = current.body;
      if (prevName && nextName.trim() && current.body.includes(`Dear ${prevName},`)) {
        nextBody = current.body.replace(`Dear ${prevName},`, `Dear ${nextName.trim()},`);
      } else if (!prevName && nextName.trim() && current.body.startsWith('Dear Colleague,')) {
        nextBody = current.body.replace('Dear Colleague,', `Dear ${nextName.trim()},`);
      }
      return { ...current, recipientName: nextName, body: nextBody };
    });
  };

  return (
    <div className="email-tab-layout space-y-8 pb-12">
      {/* ── Section Header ── */}
      <div className="email-page-heading flex flex-col md:flex-row md:items-center justify-between gap-4 pb-5">
        <div>
          <h2 className="text-[1.75rem] sm:text-[2rem] font-semibold text-white tracking-tight flex flex-wrap items-center gap-2.5">
            <Mail className="w-6 h-6 text-primary shrink-0" />
            Gmail Email Assistant
            <span className={`email-status-inline ${configStatus?.configured ? 'is-ready' : 'is-offline'}`}>
              <i />{configLoading ? 'Checking' : configStatus?.configured ? 'Ready to send' : 'Email not configured'}
            </span>
          </h2>
          <p className="text-[0.9375rem] sm:text-base text-muted mt-1.5 leading-relaxed">
            Create grounded emails from your enterprise knowledge and preview them before sending.
          </p>
        </div>

        <button
          onClick={() => {
            fetchConfigStatus();
            fetchLogs(emailLogLimit);
          }}
          className="ghost-btn flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-medium self-start md:self-auto"
          title="Refresh email diagnostics"
        >
          <RefreshCw className={`w-4 h-4 ${configLoading || logsLoading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {/* ── Natural Language Email Command Box ── */}
      <div className="email-command-card email-compose-hero">
        <div className="email-compose-main">
          <p className="email-compose-eyebrow"><Sparkles className="w-4 h-4" /> Grounded email drafting</p>
          <form onSubmit={handleGenerateDraft} className="email-compose-form">
            <input
              type="text"
              value={command}
              onChange={(e) => setCommand(e.target.value)}
              placeholder="Ask to draft and send an email…"
              aria-label="Email instruction"
              className="flex-1 glass-input text-base text-white placeholder-muted focus:outline-none"
            />
            <button
              type="submit"
              disabled={isGenerating || !command.trim()}
              className="email-compose-submit"
              aria-label={isGenerating ? 'Generating email preview' : 'Generate email preview'}
              title={isGenerating ? 'Generating preview' : 'Generate email preview'}
            >
              {isGenerating ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
              <span>{isGenerating ? 'Generating…' : 'Generate Preview'}</span>
            </button>
          </form>
          <div className="email-template-row">
            <span className="email-template-title">Quick templates</span>
            <button type="button" onClick={() => setCommand('Send the HR policy to abc@gmail.com')} className="email-template-pill">
              <Mail className="w-4 h-4" /> Send HR policy
            </button>
            <button type="button" onClick={() => setCommand('Email the leave policy to manager@example.com')} className="email-template-pill">
              <Clock className="w-4 h-4" /> Email leave policy
            </button>
          </div>
        </div>
      </div>

      {/* ── Success and Error Banners ── */}
      {sendSuccessMessage && (
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="email-feedback is-success flex items-center justify-between text-success text-[0.9375rem] font-medium"
          style={{ boxShadow: '0 0 26px rgb(var(--success-rgb) / 0.12)' }}
        >
          <div className="flex items-center gap-2.5">
            <CheckCircle className="w-5 h-5" />
            <span>{sendSuccessMessage}</span>
          </div>
          <button
            onClick={() => setSendSuccessMessage('')}
            className="text-sm text-success hover:opacity-80"
          >
            Dismiss
          </button>
        </motion.div>
      )}

      {sendErrorMessage && (
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="email-feedback is-error flex items-center justify-between text-error text-[0.9375rem] font-medium"
          style={{ boxShadow: '0 0 26px rgb(var(--error-rgb) / 0.12)' }}
        >
          <div className="flex items-center gap-2.5">
            <AlertCircle className="w-5 h-5" />
            <span>{sendErrorMessage}</span>
          </div>
          <button
            onClick={() => setSendErrorMessage('')}
            className="text-sm text-error hover:opacity-80"
          >
            Dismiss
          </button>
        </motion.div>
      )}

      {/* ── Enlarged Email Preview & Edit Popup Modal ── */}
      {typeof document !== 'undefined' &&
        createPortal(
          <AnimatePresence>
            {modalOpen && (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.18 }}
                className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-md p-4 sm:p-6"
                onMouseDown={() => {
                  if (!isSending) setModalOpen(false);
                }}
              >
                <motion.div
                  role="dialog"
                  aria-modal="true"
                  aria-labelledby="email-preview-modal-title"
                  initial={{ opacity: 0, scale: 0.96, y: 12 }}
                  animate={{ opacity: 1, scale: 1, y: 0 }}
                  exit={{ opacity: 0, scale: 0.96, y: 10 }}
                  transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                  onMouseDown={(event) => event.stopPropagation()}
                  className="hero-glass w-full max-w-4xl max-h-[90vh] flex flex-col rounded-3xl overflow-hidden"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/15 px-6 py-4 shrink-0">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <Mail className="w-5 h-5 text-glow shrink-0" />
                      <h3 id="email-preview-modal-title" className="text-[1.1875rem] font-semibold text-white truncate">
                        Email Preview (Confirmation Required)
                      </h3>
                    </div>

                    <div className="flex items-center gap-2.5">
                      {!isGenerating && draft && (
                        <div className="inline-flex rounded-xl border border-white/15 bg-black/40 p-1 text-sm">
                          <button
                            type="button"
                            onClick={() => setPreviewMode('edit')}
                            className={`flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg transition-colors ${
                              previewMode === 'edit' ? 'bg-primary text-black font-semibold' : 'text-muted hover:text-white'
                            }`}
                          >
                            <Pencil className="w-3.5 h-3.5" />
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => setPreviewMode('preview')}
                            className={`flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg transition-colors ${
                              previewMode === 'preview' ? 'bg-primary text-black font-semibold' : 'text-muted hover:text-white'
                            }`}
                          >
                            <Eye className="w-3.5 h-3.5" />
                            Preview
                          </button>
                        </div>
                      )}
                      <button
                        type="button"
                        onClick={() => !isSending && setModalOpen(false)}
                        aria-label="Close email preview"
                        className="ghost-btn p-2 rounded-xl text-secondary-text hover:text-white"
                      >
                        <X className="w-4 h-4" />
                      </button>
                    </div>
                  </div>

                  <div className="flex-1 min-h-0 overflow-y-auto px-6 py-5 space-y-5">
                    {isGenerating ? (
                      <div className="py-12 space-y-4">
                        <div className="flex items-center justify-center gap-2.5 text-[0.9375rem] text-secondary-text">
                          <RefreshCw className="w-4 h-4 animate-spin text-glow" />
                          <span>Generating email preview from your knowledge base…</span>
                        </div>
                        <div className="space-y-3 max-w-2xl mx-auto">
                          <div className="h-11 rounded-xl shimmer" />
                          <div className="h-11 rounded-xl shimmer" />
                          <div className="h-52 rounded-xl shimmer" />
                        </div>
                      </div>
                    ) : draft ? (
                      previewMode === 'preview' ? (
                        <div className="rounded-2xl border border-white/15 bg-black/40 p-6 sm:p-7 space-y-5">
                          <div className="grid grid-cols-[110px_1fr] gap-y-3 text-[0.9375rem] border-b border-white/10 pb-4">
                            <span className="text-muted">From:</span>
                            <span className="text-secondary-text font-mono text-sm">
                              {configStatus?.from_address || configStatus?.masked_username || 'Configured Gmail Account'}
                            </span>
                            {draft.recipientName?.trim() && (
                              <>
                                <span className="text-muted">Name:</span>
                                <span className="text-white font-medium">{draft.recipientName.trim()}</span>
                              </>
                            )}
                            <span className="text-muted">To:</span>
                            <span className="text-white font-medium">
                              {draft.to.trim() || <span className="text-error italic">No recipient specified</span>}
                            </span>
                            <span className="text-muted">Subject:</span>
                            <span className="text-[1.125rem] text-white font-semibold">
                              {draft.subject.trim() || <span className="text-muted italic">(No subject)</span>}
                            </span>
                          </div>
                          <div className="text-[0.9375rem] sm:text-base text-secondary-text leading-relaxed whitespace-pre-wrap min-h-[260px]">
                            {draft.body.trim() || <span className="text-muted italic">(Empty message body)</span>}
                          </div>
                        </div>
                      ) : (
                        <div className="space-y-4">
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                            <div className="space-y-1.5">
                              <label htmlFor="email-modal-name" className="text-sm font-medium text-secondary-text block">
                                Recipient Name:
                              </label>
                              <input
                                id="email-modal-name"
                                type="text"
                                value={draft.recipientName || ''}
                                onChange={(e) => handleRecipientNameChange(e.target.value)}
                                placeholder="e.g. Navya Shree V Hegde"
                                className="w-full glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white focus:outline-none"
                              />
                            </div>
                            <div className="space-y-1.5">
                              <label htmlFor="email-modal-to" className="text-sm font-medium text-secondary-text block">
                                To (Recipient Email):
                              </label>
                              <input
                                id="email-modal-to"
                                type="email"
                                value={draft.to}
                                onChange={(e) => setDraft({ ...draft, to: e.target.value })}
                                placeholder="recipient@example.com"
                                className="w-full glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white focus:outline-none"
                              />
                            </div>
                          </div>

                          <div className="space-y-1.5">
                            <label htmlFor="email-modal-subject" className="text-sm font-medium text-secondary-text block">
                              Subject:
                            </label>
                            <input
                              id="email-modal-subject"
                              type="text"
                              value={draft.subject}
                              onChange={(e) => setDraft({ ...draft, subject: e.target.value })}
                              placeholder="Email Subject"
                              className="w-full glass-input rounded-xl px-4 py-3 text-[0.9375rem] font-medium text-white focus:outline-none"
                            />
                          </div>

                          <div className="space-y-1.5">
                            <label htmlFor="email-modal-body" className="text-sm font-medium text-secondary-text block">
                              Body (edit anything before sending):
                            </label>
                            <textarea
                              id="email-modal-body"
                              value={draft.body}
                              onChange={(e) => setDraft({ ...draft, body: e.target.value })}
                              rows={14}
                              className="w-full min-h-[320px] glass-input rounded-xl p-4 sm:p-5 text-[0.9375rem] sm:text-base text-white leading-relaxed focus:outline-none font-sans"
                            />
                          </div>
                        </div>
                      )
                    ) : null}

                    {!isGenerating && draft?.citations?.length > 0 && (
                      <div className="pt-4 border-t border-white/10">
                        <span className="text-sm font-medium text-secondary-text block mb-2.5">Verified Grounded Sources:</span>
                        <div className="flex flex-wrap gap-2">
                          {draft.citations.map((cite, idx) => (
                            <span
                              key={idx}
                              className="status-pill bg-glow/10 text-glow border-glow/25 text-[0.8125rem]"
                            >
                              <FileText className="w-3.5 h-3.5" />
                              {typeof cite === 'string' ? cite : cite.documentName || cite.filename || 'Source'}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center justify-end gap-3 border-t border-white/15 px-6 py-4 shrink-0">
                    <button
                      type="button"
                      onClick={handleCancelDraft}
                      disabled={isSending}
                      className="ghost-btn px-5 py-2.5 rounded-xl text-[0.9375rem] font-medium"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={handleSendEmail}
                      disabled={isGenerating || isSending || !draft?.to?.trim()}
                      className="gradient-btn flex items-center gap-2 px-6 py-2.5 rounded-xl text-[0.9375rem] font-semibold text-white disabled:opacity-50 transition-all"
                    >
                      {isSending ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                      {isSending ? 'Sending email…' : 'Send Email'}
                    </button>
                  </div>
                </motion.div>
              </motion.div>
            )}
          </AnimatePresence>,
          document.body
        )}

      {/* ── Recent Email Log Table ── */}
      <section className="email-activity-panel">
        <div className="email-activity-heading">
          <div>
            <h3>Email Activity</h3>
            <p>Recent messages sent from this workspace.</p>
          </div>
          <div className="email-activity-controls">
            <span>{visibleEmailLogs.length} recent</span>
            {hasMoreEmailLogs && (
              <button type="button" onClick={() => { const nextLimit = emailLogLimit + 5; setEmailLogLimit(nextLimit); fetchLogs(nextLimit); }} className="email-see-more">
                See more <span aria-hidden="true">→</span>
              </button>
            )}
            {emailLogLimit > 5 && <button type="button" onClick={() => { setEmailLogLimit(5); fetchLogs(5); }} className="email-see-less">Show less</button>}
          </div>
        </div>

        <div className="email-activity-content">
          <aside className="email-summary" aria-label="Email delivery summary">
            <div className="email-summary-ring">
              <svg viewBox="0 0 120 120" aria-hidden="true">
                <circle cx="60" cy="60" r="52" className="email-summary-track" />
                <circle cx="60" cy="60" r="52" className="email-summary-value" style={{ strokeDasharray: `${sentArc} 326.7` }} />
              </svg>
              <div><strong>{visibleEmailLogs.length}</strong><span>Recent emails</span></div>
            </div>
            <div className="email-summary-legend">
              <div><i className="is-sent" /><span>Sent</span><strong>{sentEmails}</strong></div>
              <div><i className="is-draft" /><span>Draft</span><strong>{draftEmails}</strong></div>
              <div><i className="is-failed" /><span>Failed</span><strong>{failedEmails}</strong></div>
            </div>
          </aside>

          <div
            tabIndex={0}
            role="region"
            aria-label="Recent email activity"
            className="email-log-table overflow-x-auto"
          >
          <table className="w-full text-left border-collapse text-[0.9375rem]">
            <thead>
              <tr className="text-muted">
                <th className="py-3.5 px-4 w-44">Time</th>
                <th className="py-3.5 px-4 min-w-[200px]">Recipient (To)</th>
                <th className="py-3.5 px-4 min-w-[240px]">Subject</th>
                <th className="py-3.5 px-4 w-32 text-center">Status</th>
              </tr>
            </thead>
            <tbody>
              {logsLoading ? (
                <tr>
                  <td colSpan={4} className="py-10 text-center text-muted">
                    <div className="flex flex-col items-center justify-center space-y-2.5">
                      <RefreshCw className="w-5 h-5 text-glow animate-spin" />
                      <span className="text-[0.9375rem]">Loading email delivery log…</span>
                    </div>
                  </td>
                </tr>
              ) : visibleEmailLogs.length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-10 text-center text-muted text-[0.9375rem]">
                    No emails logged yet. Generate a preview above and send an email to view records.
                  </td>
                </tr>
              ) : (
                visibleEmailLogs.map((log, idx) => (
                  <tr key={log.id || idx} className="transition-colors">
                    <td className="py-3.5 px-4 text-sm text-muted whitespace-nowrap">
                      {log.created_at ? new Date(log.created_at).toLocaleString() : '—'}
                    </td>
                    <td className="py-3.5 px-4 text-white font-medium truncate max-w-[280px]" title={log.recipient || (log.recipients || []).join(', ')}>
                      {log.recipient || (log.recipients || []).join(', ') || '—'}
                    </td>
                    <td className="py-3.5 px-4 text-secondary-text truncate max-w-[380px]" title={log.subject || '—'}>
                      {log.subject || '—'}
                    </td>
                    <td className="py-3.5 px-4 text-center">
                      <span
                        className={`status-pill capitalize text-[0.8125rem] ${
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
      </section>
    </div>
  );
};

export default EmailTab;
