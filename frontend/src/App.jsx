import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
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

const App = () => {
  return (
    <MotionConfig reducedMotion="user">
      <AuthProvider>
        <AppProvider>
          <BrowserRouter>
            <Routes>
            <Route path="/login" element={<Login />} />
            <Route
              path="/"
              element={<Home />}
            />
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
              path="/admin"
              element={
                <ProtectedRoute>
                  <Admin />
                </ProtectedRoute>
              }
            />
            <Route
              path="/impact"
              element={
                <ProtectedRoute>
                  <ChangeImpact />
                </ProtectedRoute>
              }
            />
            <Route path="*" element={<Navigate to="/chat/enterprise" replace />} />
            </Routes>
            <Toaster
              position="bottom-right"
              toastOptions={{
                style: {
                  background: 'rgb(var(--surface-raised-rgb) / 0.94)',
                  backdropFilter: 'blur(18px)',
                  border: '1px solid rgb(var(--border-rgb) / 0.22)',
                  color: 'rgb(var(--secondary-text-rgb))',
                  borderRadius: '12px',
                  fontSize: '13px',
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
