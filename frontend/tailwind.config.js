/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        background: 'rgb(var(--background-rgb) / <alpha-value>)',
        surface: 'rgb(var(--surface-rgb) / <alpha-value>)',
        'surface-raised': 'rgb(var(--surface-raised-rgb) / <alpha-value>)',
        'surface-hover': 'rgb(var(--surface-hover-rgb) / <alpha-value>)',
        'surface-active': 'rgb(var(--surface-active-rgb) / <alpha-value>)',
        primary: 'rgb(var(--accent-rgb) / <alpha-value>)',
        secondary: 'rgb(var(--accent-secondary-rgb) / <alpha-value>)',
        glow: 'rgb(var(--accent-glow-rgb) / <alpha-value>)',
        'primary-light': 'rgb(var(--accent-glow-rgb) / <alpha-value>)',
        cyan: 'rgb(var(--accent-cyan-rgb) / <alpha-value>)',
        muted: 'rgb(var(--muted-rgb) / <alpha-value>)',
        'secondary-text': 'rgb(var(--secondary-text-rgb) / <alpha-value>)',
        success: 'rgb(var(--success-rgb) / <alpha-value>)',
        error: 'rgb(var(--error-rgb) / <alpha-value>)',
        warning: 'rgb(var(--warning-rgb) / <alpha-value>)',
        info: 'rgb(var(--info-rgb) / <alpha-value>)',
        glass: 'rgb(var(--foreground-rgb) / <alpha-value>)',
        border: 'rgb(var(--border-rgb) / <alpha-value>)',
        white: 'rgb(var(--white-rgb) / <alpha-value>)',
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'Arial', 'sans-serif'],
        mono: ['JetBrains Mono', 'SFMono-Regular', 'Menlo', 'Consolas', 'monospace'],
      },
      borderRadius: {
        card: '20px',
        panel: '24px',
      },
      backdropBlur: {
        glass: '24px',
      },
      boxShadow: {
        // These compose with the CSS elevation tokens so a component that adds
        // a shadow utility still keeps the layered depth instead of replacing
        // it with a single flat glow.
        glow: 'var(--glass-elevation), 0 0 24px rgb(var(--accent-glow-rgb) / 0.18)',
        'glow-sm': 'var(--glass-elevation-sm), 0 0 14px rgb(var(--accent-glow-rgb) / 0.14)',
        panel: 'var(--glass-elevation)',
        'panel-sm': 'var(--glass-elevation-sm)',
        inner: 'var(--inset-recess)',
      },
      letterSpacing: {
        label: '0.16em',
      },
      animation: {
        shimmer: 'shimmer 2s infinite linear',
        pulseGlow: 'pulseGlow 3.8s ease-in-out infinite',
        float: 'float 6s ease-in-out infinite',
        breathe: 'querya-breathe 4.2s ease-in-out infinite',
        reveal: 'querya-reveal 480ms cubic-bezier(0.22, 1, 0.36, 1) both',
        drift: 'querya-drift 26s ease-in-out infinite alternate',
      },
      keyframes: {
        shimmer: {
          '0%': { backgroundPosition: '-200% 0' },
          '100%': { backgroundPosition: '200% 0' },
        },
        pulseGlow: {
          '0%, 100%': { opacity: '0.68', transform: 'scale(1)' },
          '50%': { opacity: '1', transform: 'scale(1.035)' },
        },
        float: {
          '0%, 100%': { transform: 'translateY(0px)' },
          '50%': { transform: 'translateY(-12px)' },
        },
      },
    },
  },
  plugins: [],
};
