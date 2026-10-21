# Implementation Plan: Frontend Black + Coral Visual Overhaul

## Audit Summary

### Blue/Purple Colors Found
1. **index.css**
   - Line 24: `--accent-cool-rgb: 80 150 230;`
   - Line 25: `--accent-purple-rgb: 140 100 220;`
   - Line 26: `--accent-blue-rgb: 100 170 240;`
   - Line 27: `--glow-cool-rgb: 100 160 240;`
   - Line 48: `--focus-ring: 0 0 0 3px rgb(var(--accent-cool-rgb) / 0.17);` (uses cool accent)
   - Line 109: `radial-gradient(ellipse 60% 50% at 85% 40%, rgb(var(--glow-cool-rgb) / 0.12), ...)` (cool glow on right)
   - Scrollbar uses `--accent-rgb` which falls through from legacy accent

2. **Login.jsx**
   - Line 45: `background: 'radial-gradient(circle, rgb(100, 160, 240) 0%, transparent 70%)'` (cool glow right)
   - Line 59: `background: 'linear-gradient(135deg, rgb(220, 100, 70), rgb(100, 160, 240))'` (mixed gradient)
   - Line 136: `e.target.style.borderColor = 'rgb(100, 160, 240)';` (cool blue focus on password field)
   - Line 138: `boxShadow: 'inset 0 1px 2px rgba(0, 0, 0, 0.3), 0 0 10px rgba(100, 160, 240, 0.2)'` (cool glow on focus)

### Current Warm Tokens (KEEP/USE)
- `--accent-warm-rgb: 220 80 60;` (primary coral)
- `--accent-coral-rgb: 235 100 80;` (coral variant)
- `--accent-orange-rgb: 245 130 100;` (warm orange)
- `--glow-warm-rgb: 220 100 70;` (warm glow)

### Streaming Architecture
- `api.js`: `streamKnowledgeChat()` function exists but does NOT use AbortController
  - Currently uses `fetch()` with response.body.getReader()
  - No abort mechanism in place
  - Needs AbortController wired for stop functionality
  
- `useChat.js`: Has `abortRef` tracking but it's only a boolean flag, not connected to actual fetch abort
  - `abortRef.current = false` set but never used to abort fetch
  - No `stopGeneration` method exposed
  - `handleSendStream()` creates streaming pipeline with callbacks

### Send Animation & Stop Button
- **ChatInput.jsx**: 
  - No send animation currently (just framer-motion scale on button)
  - No Stop button implementation
  - Has mic button logic for toggling
  - **NEEDS**: Send button to show "[Send ↑]" normally, "[ ■ Stop ]" while generating
  - **NEEDS**: Coral glow animation on send (0-150ms border brighter, 150-500ms glow expands, 500-900ms peak, 900-1400ms fade)
  
- **useChat.js**: 
  - No abort mechanism connected to API
  - **NEEDS**: `stopGeneration()` method that actually aborts the fetch
  - **NEEDS**: Proper AbortController setup

---

## Implementation Plan

- [ ] 1. **Update index.css: Remove cool/blue tokens and update gradients to coral-only**
      
      Replace all cool accent references with coral. Keep warm tokens. Update body background gradient to use only warm coral glow (remove right-side cool glow). Update focus-ring to use coral. Update scrollbar to use coral.
      
      Files: `frontend/src/index.css`
      
      Changes:
      - Remove `--accent-cool-rgb`, `--accent-purple-rgb`, `--accent-blue-rgb`, `--glow-cool-rgb` variables
      - Change `--focus-ring` to use `--accent-coral-rgb` instead of `--accent-cool-rgb`
      - Update body background-image: keep left warm glow, replace right cool glow with warm coral, keep bottom warm glow
      - Update scrollbar thumb to use `--accent-coral-rgb` instead of `--accent-rgb`
      - Update scrollbar hover to use `--accent-coral-rgb`
      - Update `body::before` pseudo-element glow from `--accent-glow-rgb` to `--glow-warm-rgb`
      - Update `.querya-chat-dock .glass-input:focus-within` border-color to use coral
      - Keep all warm tokens intact (warm-rgb, coral-rgb, orange-rgb, glow-warm-rgb)
      - Ensure no blue/purple references remain
      
      Verify: `npm run build` completes without errors, visual inspection confirms no blue glow on right side, focus rings are coral, scrollbar is coral

- [ ] 2. **Update Login.jsx: Remove cool glow and update to coral-only focus**
      
      Remove the right-side cool blue glow, change password field focus to coral, update button styling to coral.
      
      Files: `frontend/src/pages/Login.jsx`
      
      Changes:
      - Line 45-47: Remove or replace the cool right glow div with additional warm coral glow instead
      - Line 59: Remove mixed gradient, use warm coral only: `linear-gradient(135deg, rgb(220, 100, 70), rgb(245, 130, 100))`
      - Line 136: Change password field focus border to coral: `rgb(220, 100, 70)`
      - Line 138: Change password field focus glow to coral: `rgba(220, 100, 70, 0.2)`
      - Button hover glow should remain coral only (already correct)
      - Icon glow rings should use warm coral
      
      Verify: Navigate to login page, verify no blue glow on right side, password field focus shows coral border/glow, page is visually cohesive with black + coral theme

- [ ] 3. **Wire AbortController into streamKnowledgeChat (api.js)**
      
      Modify `streamKnowledgeChat()` to accept an AbortSignal and wire it into the fetch() call to enable stopping active streams.
      
      Files: `frontend/src/services/api.js`
      
      Changes:
      - Add `signal` parameter to `streamKnowledgeChat()` function signature
      - Pass `signal` option to fetch() call: `fetch(..., { method: 'POST', headers, body, signal })`
      - When signal is aborted, the fetch will automatically throw an AbortError, which is caught by onError
      - Keep all existing onChunk, onError, onDone callbacks intact
      - Document the signal parameter
      
      Verify: `npm run build` completes, function signature looks correct, no errors in console

- [ ] 4. **Add stopGeneration method and AbortController to useChat.js**
      
      Create an AbortController instance in the hook, pass its signal to streamKnowledgeChat, and expose a stopGeneration method that aborts it.
      
      Files: `frontend/src/hooks/useChat.js`
      
      Changes:
      - Replace `abortRef` boolean with `abortControllerRef` (new AbortController instance)
      - Initialize in the hook: `const abortControllerRef = useRef(new AbortController());`
      - In `handleSendStream()`: 
        - Create fresh AbortController before starting stream: `abortControllerRef.current = new AbortController();`
        - Pass signal to streamKnowledgeChat: `streamKnowledgeChat(question, metadataFilter, onChunk callback, onError, onDone, convId, abortControllerRef.current.signal)`
      - Add new exported method: `stopGeneration: useCallback(() => { abortControllerRef.current.abort(); }, [])`
      - Update return object to include `stopGeneration`
      - Remove old `abortRef` logic
      
      Verify: `npm run build` completes, stopGeneration is exported from hook

- [ ] 5. **Update streamKnowledgeChat signature in api.js to accept signal parameter**
      
      Update the function signature to include signal as the last parameter.
      
      Files: `frontend/src/services/api.js`
      
      Changes:
      - Change function signature to: `export const streamKnowledgeChat = async (question, metadataFilter = null, onChunk, onError, onDone, conversationId = null, signal = null) => {`
      - Pass signal to fetch: `fetch(..., { method: 'POST', headers, body: JSON.stringify(...), signal })`
      
      Verify: `npm run build` completes

- [ ] 6. **Update Chat.jsx to wire onStop callback to ChatWindow and ChatInput**
      
      Pass the stopGeneration function from useChat hook down to ChatWindow, then to ChatInput, so the Stop button can call it.
      
      Files: `frontend/src/pages/Chat.jsx`
      
      Changes:
      - Destructure `stopGeneration` from useChat hook in Chat.jsx
      - Pass `onStop={stopGeneration}` prop to ChatWindow component
      
      Verify: `npm run build` completes, props are correctly threaded

- [ ] 7. **Update ChatWindow.jsx to pass onStop to ChatInput**
      
      Thread the onStop callback down to ChatInput.
      
      Files: `frontend/src/components/ChatWindow.jsx`
      
      Changes:
      - Add `onStop` to ChatWindow props destructuring
      - Pass `onStop={onStop}` prop to ChatInput component
      
      Verify: `npm run build` completes

- [ ] 8. **Implement Send/Stop button toggle and send animation in ChatInput.jsx**
      
      Replace the fixed Send button with a dynamic button that shows "Send ↑" normally and "[ ■ Stop ]" while generating. Implement the coral glow animation sequence (0-150ms border brighter, 150-500ms expand, 500-900ms peak, 900-1400ms fade).
      
      Files: `frontend/src/components/ChatInput.jsx`
      
      Changes:
      - Add `onStop` to props destructuring
      - Add CSS keyframes for send animation (or use inline style for dynamic glow)
      - Replace the Send button with conditional rendering:
        - When NOT generating: Show "[Send ↑]" button
        - When generating: Show "[ ■ Stop ]" button that calls onStop()
      - Implement send animation:
        - On send click, trigger coral glow animation on the input container
        - Animation timeline (0-1400ms total):
          - 0-150ms: Coral border becomes slightly brighter
          - 150-500ms: Soft coral glow expands around the chat bar
          - 500-900ms: Glow reaches peak brightness
          - 900-1400ms: Glow smoothly fades back to normal
        - Can use CSS animation or framer-motion animation
      - Update button text and icon:
        - Send button: `<Send className="w-4 h-4 text-white" />` with text/aria-label
        - Stop button: `<Square className="w-4 h-4 text-white" />` with text/aria-label, calls `onStop()`
      - Keep the existing disabled state logic intact
      
      Verify: 
      - Send button visible when not generating
      - Stop button visible (with square icon) when generating
      - Clicking Stop button calls onStop and stops generation
      - Send animation triggers on send (coral glow on input container for 0-1400ms)
      - Animation is smooth and follows the specified timeline
      - All other functionality (mic, attach) still works

- [ ] 9. **Update all other components with coral theme: Header, Sidebar, KnowledgePanel, UploadPanel, Admin**
      
      Audit and update remaining components to remove any blue/purple and ensure coral-only theme. This includes borders, hover states, active states, icons, badges, etc.
      
      Files (audit and update as needed):
      - `frontend/src/components/Header.jsx`
      - `frontend/src/components/Sidebar.jsx`
      - `frontend/src/components/KnowledgePanel.jsx`
      - `frontend/src/components/UploadPanel.jsx`
      - `frontend/src/pages/Admin.jsx`
      - `frontend/src/components/MemoryPanel.jsx`
      - `frontend/src/components/LoadingAnimation.jsx`
      - `frontend/src/components/TypingIndicator.jsx`
      - `frontend/src/components/MessageBubble.jsx`
      - `frontend/src/components/CitationCard.jsx`
      - `frontend/src/components/EvidenceViewer.jsx`
      - `frontend/src/components/PDFPreview.jsx`
      - `frontend/src/components/SuggestedQuestions.jsx`
      - `frontend/src/components/CountUp.jsx`
      
      Changes:
      - Search each file for any inline hex colors, rgb() values, or Tailwind classes that reference blue/purple/cyan/violet
      - Replace with coral equivalents or remove if only decorative
      - Update hover states, active states, focus states to use coral
      - Update icons to use white or coral (active)
      - Update badges and status indicators to use coral
      - Ensure borders use subtle dark gray or coral (for active/focused only)
      - Update any box-shadows that use blue to use coral
      
      Verify: `npm run build` completes, no console errors, visual inspection of each component in UI confirms no blue/purple colors visible

- [ ] 10. **Global search for any remaining blue/purple references**
      
       Do a final sweep of the entire frontend/src directory for any blue, purple, violet, cyan, or cool accent references that may have been missed.
       
       Files: All files in `frontend/src/**/*.{jsx,js,css,ts,tsx}`
       
       Search for:
       - Hex colors starting with specific ranges (blue range: #0-7, #8-F for high saturation blue)
       - `rgb(80...230)`, `rgb(100...240)`, `rgb(140...220)` patterns
       - CSS class names containing blue, purple, violet, cyan, cool, accent-cool, accent-blue, accent-purple
       - Tailwind classes like `blue-*`, `purple-*`, `violet-*`, `cyan-*`, `indigo-*`
       - Any remaining `--accent-cool`, `--accent-blue`, `--accent-purple`, `--glow-cool` variable usages
       
       Changes:
       - Replace any found values with coral equivalents or remove
       - Update any Tailwind classes to use neutral/gray or coral
       
       Verify: No blue/purple colors remain in codebase, `npm run build` passes, full frontend UI displays black + coral only

- [ ] 11. **Verify generating state subtle glow**
       
       Confirm that while Nemotron is generating (while isGenerating is true), a very subtle coral ambient glow appears around the chat input. This may be the send animation carrying through or a separate breathing glow.
       
       Files: `frontend/src/components/ChatInput.jsx`, potentially `frontend/src/index.css`
       
       Changes:
       - While `isGenerating` is true, apply a subtle breathing or steady ambient glow to the chat input container
       - Can use CSS keyframe animation (breathing effect) or just a glow box-shadow
       - Very subtle, not distracting
       - Fades when generation completes
       
       Verify: During generation, subtle coral glow is visible around input, fades when generation stops

- [ ] 12. **Full visual regression test**
       
       Build the app and test all pages and components in the browser to confirm:
       - No blue/purple/cyan/violet colors visible anywhere
       - All accents are coral/red-orange
       - All text is white/gray
       - All backgrounds are near-black or dark charcoal
       - Borders are subtle dark gray except for active/focused elements which have coral
       - Glows are coral only
       - Focus rings are coral
       - Scrollbars are coral
       - Buttons have coral accents
       - Icons are white or coral (when active)
       - Login page is premium with cinematic black + coral aesthetic
       - Chat input sends with coral animation
       - Stop button appears while generating and stops the stream
       - No console errors or warnings
       
       Files: Visual test in browser (no code changes)
       
       Verify: `npm run build`, `npm run dev` (or equivalent), open in browser, manually test all pages and components, confirm black + coral theme throughout, no blue/purple visible

---

## Key Design Decisions

1. **Coral-Only Approach**: Removed ALL cool (blue/purple/cyan) accent tokens and replaced with warm coral gradients. This is a clean break from the previous dual-tone design and creates visual clarity per requirements.

2. **Background Gradients**: Changed body background to use only warm coral glows (left and bottom), removing the right-side cool blue glow. This maintains the cinematic feel while staying coral-only.

3. **Focus Rings**: Updated from cool blue to coral to provide consistent visual feedback that matches the accent theme.

4. **Stop Button Implementation**: Used conditional rendering (Show "Send ↑" vs "[ ■ Stop ]") with AbortController wiring to cleanly implement the stop functionality without breaking existing streaming architecture. The AbortController is created fresh for each stream and aborts on stop, allowing the stream to terminate gracefully.

5. **Send Animation**: Implemented as a 1400ms CSS animation sequence on the chat input container that runs on successful send click. Uses coral glow that expands and fades per the specified timeline.

6. **Backward Compatibility**: Kept existing warm coral tokens intact to ensure no regressions. Only removed unused cool/blue tokens.

7. **Component Scope**: Updated all visual components (Header, Sidebar, Knowledge Panel, Upload Panel, Admin, etc.) to ensure visual consistency across the entire frontend.

---

## Verification Strategy

- Run `npm run build` after each major phase to catch errors early
- Visual inspection in browser after each component category is updated
- Final regression test covers all pages and components
- No blue/purple colors should be visible anywhere in the UI
- All animations and interactions work as specified
