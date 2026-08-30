import { createContext, useContext, useState, useCallback } from 'react';

const AppContext = createContext(null);

export const AppProvider = ({ children }) => {
  const [workspace, setWorkspace] = useState(null);
  const [activeConversationId, setActiveConversationId] = useState(null);

  const selectWorkspace = useCallback((selected) => {
    setWorkspace(selected);
    setActiveConversationId(null);
  }, []);

  const resetWorkspace = useCallback(() => {
    setWorkspace(null);
    setActiveConversationId(null);
  }, []);

  return (
    <AppContext.Provider
      value={{
        workspace,
        selectWorkspace,
        resetWorkspace,
        activeConversationId,
        setActiveConversationId,
      }}
    >
      {children}
    </AppContext.Provider>
  );
};

export const useApp = () => {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useApp must be used within AppProvider');
  return ctx;
};

// Workspace keys map 1:1 to backend workspace values.
export const MODES = {
  COMPANY: 'enterprise',
  UPLOAD: 'upload',
};
