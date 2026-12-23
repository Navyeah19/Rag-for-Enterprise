import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { Toaster } from 'react-hot-toast';
import { MotionConfig } from 'framer-motion';
import { AuthProvider } from './context/AuthContext';
import { AppProvider } from './context/AppContext';
import ProtectedRoute from './components/ProtectedRoute';
import Home from './pages/Home';
import Landing from './pages/Landing';
import Login from './pages/Login';
import Chat from './pages/Chat';
import Admin from './pages/Admin';
import ChangeImpact from './pages/ChangeImpact';
import About from './pages/About';

export const AppRoutes = () => {
  const location = useLocation();
  const isFullHeightRoute =
    location.pathname.startsWith('/admin') || location.pathname.startsWith('/chat');

  return (
    <div
      className={`page-transition-shell ${isFullHeightRoute ? 'page-transition-shell-fill' : ''}`}
    >
      <Routes location={location}>
        <Route path="/login" element={<Login />} />
        {/* The marketing page stays reachable, but it is no longer the entry point:
            signing in must come before any workspace or conversation route. */}
        <Route path="/home" element={<Home />} />
        <Route path="/" element={<Navigate to="/login" replace />} />
        <Route
          path="/workspaces"
          element={
            <ProtectedRoute>
              <Landing />
            </ProtectedRoute>
          }
        />
        <Route
          path="/chat/:mode"
          element={
            <ProtectedRoute>
              <Chat />
            </ProtectedRoute>
          }
        />
        <Route
          path="/change-impact"
          element={
            <ProtectedRoute>
              <ChangeImpact />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin"
          element={
            <ProtectedRoute>
              <Admin />
            </ProtectedRoute>
          }
        />
        <Route
          path="/about"
          element={
            <ProtectedRoute>
              <About />
            </ProtectedRoute>
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  );
};

const App = () => {
  return (
    <MotionConfig reducedMotion="user">
      <AuthProvider>
        <AppProvider>
          <BrowserRouter>
            <AppRoutes />
            <Toaster
              position="bottom-right"
              toastOptions={{
                style: {
                  background: 'rgb(var(--surface-raised-rgb) / 0.94)',
                  backdropFilter: 'blur(18px)',
                  border: '1px solid rgb(var(--border-rgb) / 0.22)',
                  color: 'rgb(var(--secondary-text-rgb))',
                  borderRadius: '12px',
                  fontSize: '0.875rem',
                  fontFamily: 'Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif',
                },
                success: {
                  iconTheme: { primary: 'rgb(var(--success-rgb))', secondary: 'rgb(var(--surface-rgb))' },
                },
                error: {
                  iconTheme: { primary: 'rgb(var(--error-rgb))', secondary: 'rgb(var(--surface-rgb))' },
                },
              }}
            />
          </BrowserRouter>
        </AppProvider>
      </AuthProvider>
    </MotionConfig>
  );
};

export default App;
