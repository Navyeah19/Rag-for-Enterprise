import { useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { LogIn, ShieldCheck } from 'lucide-react';
import toast from 'react-hot-toast';
import { useAuth } from '../context/AuthContext';

const Login = () => {
  const { login, isAuthenticated, authLoading } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!email.trim() || !password) {
      toast.error('Enter your email and password.');
      return;
    }
    setSubmitting(true);
    try {
      const user = await login(email.trim(), password);
      toast.success(`Welcome back, ${user.name || user.email}`);
      navigate('/about', { replace: true });
    } catch (error) {
      toast.error(error.message || 'Login failed');
    } finally {
      setSubmitting(false);
    }
  };

  // A restored session (valid HttpOnly cookies) skips the form, but only after
  // /auth/me has answered so an expired session cannot bounce back and forth.
  if (!authLoading && isAuthenticated) {
    return <Navigate to="/about" replace />;
  }

  return (
    <div className="min-h-full flex items-center justify-center px-6 py-10 relative overflow-hidden">
      {/* Layered atmospheric glows behind the card */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-32 left-1/2 -translate-x-1/2 w-[560px] h-[560px] rounded-full opacity-60"
        style={{
          background:
            'radial-gradient(circle, rgb(var(--accent-glow-rgb) / 0.16) 0%, rgb(var(--accent-secondary-rgb) / 0.07) 42%, transparent 70%)',
          filter: 'blur(28px)',
        }}
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute bottom-[-180px] right-[-120px] w-[420px] h-[420px] rounded-full opacity-50"
        style={{
          background:
            'radial-gradient(circle, rgb(var(--accent-rgb) / 0.12) 0%, transparent 68%)',
          filter: 'blur(34px)',
        }}
      />

      <motion.div
        initial={{ opacity: 0, y: 26, filter: 'blur(6px)' }}
        animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
        transition={{ duration: 0.55, ease: [0.22, 1, 0.36, 1] }}
        className="w-full max-w-lg relative"
      >
        <div className="relative glass-card rounded-3xl p-8 sm:p-10 overflow-hidden">
          {/* Inner top highlight for glass depth */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 top-0 h-px"
            style={{ background: 'linear-gradient(90deg, transparent, rgb(255 255 255 / 0.22), transparent)' }}
          />

          <div className="flex flex-col items-center text-center mb-8">
            <motion.div
              animate={{ rotate: 360 }}
              transition={{ duration: 22, repeat: Infinity, ease: 'linear' }}
              className="mb-4 relative"
            >
              <div
                aria-hidden="true"
                className="absolute inset-0 rounded-2xl"
                style={{ background: 'rgb(var(--accent-glow-rgb) / 0.20)', filter: 'blur(14px)' }}
              />
              <div className="relative querya-brand-gradient w-14 h-14 rounded-2xl flex items-center justify-center">
                <ShieldCheck className="w-7 h-7 text-white" />
              </div>
            </motion.div>
            <p className="micro-label mb-2">Querya Enterprise</p>
            <h1 className="text-[2rem] font-semibold tracking-tight text-white">Sign in</h1>
            <p className="text-[0.9375rem] text-secondary-text mt-2">Access your enterprise workspaces</p>
          </div>

          <form onSubmit={handleSubmit} className="space-y-5">
            <div>
              <label htmlFor="email" className="block text-sm font-medium mb-2 text-secondary-text">
                Email
              </label>
              <input
                id="email"
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="w-full px-4 py-3.5 rounded-xl glass-input text-[0.9375rem] text-white placeholder:text-muted/80 outline-none transition-all"
              />
            </div>

            <div>
              <label htmlFor="password" className="block text-sm font-medium mb-2 text-secondary-text">
                Password
              </label>
              <input
                id="password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="w-full px-4 py-3.5 rounded-xl glass-input text-[0.9375rem] text-white placeholder:text-muted/80 outline-none transition-all"
              />
            </div>

            <motion.button
              whileHover={{ scale: 1.015 }}
              whileTap={{ scale: 0.985 }}
              type="submit"
              disabled={submitting}
              className="w-full gradient-btn rounded-xl py-3.5 text-[0.9375rem] font-semibold text-white disabled:opacity-50 transition-all flex items-center justify-center gap-2"
            >
              <LogIn className="w-4 h-4" />
              {submitting ? 'Signing in...' : 'Sign in'}
            </motion.button>

            <p className="text-[0.8125rem] text-muted leading-relaxed text-center pt-1">
              Accounts are provisioned by an administrator; passwords come from server-side
              environment configuration and are never stored in the repository.
            </p>
          </form>
        </div>
      </motion.div>
    </div>
  );
};

export default Login;
