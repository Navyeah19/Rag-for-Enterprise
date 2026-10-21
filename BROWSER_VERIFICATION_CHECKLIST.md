# Browser Verification Checklist — Table CSS Fix

**MANDATORY:** Verify all items below in an actual browser before considering the task complete.

## Environment Setup
- [ ] Frontend is built (`npm run build`)
- [ ] Backend is running (`python -m uvicorn backend.app:app`)
- [ ] Application accessible at `http://localhost:5173` (or configured frontend URL)
- [ ] Browser developer tools available for inspection

## Test 1: Employee Directory Query

### Query
```
Which employees belong to AI Engineering?
```

### Visual Verification
- [ ] Table renders in chat response
- [ ] Table has visible scrollbar (if wide)
- [ ] **Employee ID column**: 
  - [ ] Readable (NOT split character-by-character)
  - [ ] Shows full ID (e.g., "EMP021", "EMP022")
  - [ ] Minimum width appears ~100px
  
- [ ] **Employee Name column**:
  - [ ] Readable (NOT "H a r s h")
  - [ ] Shows full names (e.g., "Harsh Vardhan", "Pooja Naik")
  - [ ] Minimum width appears ~160px
  
- [ ] **Department column**:
  - [ ] Readable (NOT "C l o u d")
  - [ ] Shows full department (e.g., "Cloud Engineering")
  - [ ] Minimum width appears ~150px

- [ ] **Email column** (if present):
  - [ ] Readable (NOT "h a r s h . @ q")
  - [ ] Shows full email (e.g., "harsh.vardhan@querya.ai")
  - [ ] Does NOT break on every character
  - [ ] Minimum width appears ~220px

- [ ] **Designation column** (if present):
  - [ ] Readable full role
  - [ ] No character-by-character wrapping

- [ ] **Row Height**:
  - [ ] Reasonable (NOT 10x normal height)
  - [ ] All text fits on one line per row
  - [ ] Spacing comfortable (~12px padding)

- [ ] **Horizontal Scroll**:
  - [ ] If table is wider than viewport, horizontal scroll appears
  - [ ] Scrolling works smoothly
  - [ ] Can view all columns by scrolling
  - [ ] Vertical scroll NOT affected

- [ ] **Table Border/Style**:
  - [ ] Dark theme preserved
  - [ ] Subtle borders visible
  - [ ] Rounded corners on wrapper
  - [ ] Hover effect on rows (subtle background change)

### Answer Quality
- [ ] Answer correctly identifies employees in AI Engineering
- [ ] Answer is NOT truncated
- [ ] All required information present

---

## Test 2: Project Team Query

### Query
```
Who works on Project Orion and what are their roles and departments?
```

### Visual Verification
- [ ] **Project ID column**:
  - [ ] Readable
  - [ ] NOT "P r o j"

- [ ] **Project Name column**:
  - [ ] Readable
  - [ ] Shows "Project Orion" fully

- [ ] **Employee ID column**:
  - [ ] Readable IDs

- [ ] **Employee Name column**:
  - [ ] Full names visible
  - [ ] NOT "E m p l o y e e"

- [ ] **Project Role column**:
  - [ ] Readable
  - [ ] Shows full roles (e.g., "Engineering Lead", "Backend Developer")
  - [ ] Minimum width ~180px

- [ ] **Department column**:
  - [ ] Readable full department names

- [ ] **Horizontal Scrolling**:
  - [ ] Multiple columns visible
  - [ ] Can scroll to see all columns
  - [ ] No page-level horizontal scrolling

- [ ] **Row Styling**:
  - [ ] Reasonable height
  - [ ] No wrapping on "Engineering" or other standard words
  - [ ] Readable email addresses (if present)

---

## Test 3: Incident Log Query

### Query
```
Show all critical incidents
```

### Visual Verification
- [ ] **Incident ID column**:
  - [ ] Readable (e.g., "INC001", "INC005")
  - [ ] NOT "I N C 0"

- [ ] **Severity column**:
  - [ ] Readable (e.g., "Critical", "High", "Medium")
  - [ ] NOT "C r i t"
  - [ ] Minimum width ~110px

- [ ] **Status column**:
  - [ ] Readable (e.g., "Open", "Resolved")
  - [ ] Minimum width ~120px

- [ ] **Date column** (if present):
  - [ ] Readable dates
  - [ ] NOT split character-by-character
  - [ ] Minimum width ~120px

- [ ] **Description column** (if present):
  - [ ] Text wraps appropriately (max ~350px)
  - [ ] Description readable (NOT split on every space)
  - [ ] Good readability

- [ ] **Assigned To column** (if present):
  - [ ] Names readable
  - [ ] Emails readable (if present)

- [ ] **Horizontal Scrolling**:
  - [ ] All columns accessible by scrolling
  - [ ] Scroll is smooth

---

## Test 4: Project Allocation Query

### Query
```
Show all projects and their team members
```

### Visual Verification
- [ ] **Project column**:
  - [ ] Full project names visible
  - [ ] NOT "P r o j e c t"

- [ ] **Role column**:
  - [ ] Readable roles
  - [ ] Full designations visible

- [ ] **Employee columns** (multiple):
  - [ ] All names readable
  - [ ] No character-by-character breaking

- [ ] **Horizontal Scrolling**:
  - [ ] If many columns, scroll enabled
  - [ ] All data accessible

---

## Test 5: CSV/Excel Upload Query

### Query (after uploading a CSV with many columns)
```
Analyze the uploaded data
```

### Visual Verification
- [ ] **Table renders correctly**:
  - [ ] All columns visible (with horizontal scroll if needed)
  - [ ] No columns collapsed

- [ ] **All column headers readable**:
  - [ ] NOT split on characters
  - [ ] Headers on one line

- [ ] **All data readable**:
  - [ ] No character-by-character wrapping
  - [ ] Numbers readable
  - [ ] Text readable

- [ ] **Column widths sensible**:
  - [ ] ID/key columns: ~100px
  - [ ] Name/text columns: ~160-180px
  - [ ] Description columns: max ~350px, wraps appropriately

---

## Test 6: Edge Cases

### Long Text Handling
- [ ] Long description text WRAPS (NOT split character-by-character)
- [ ] Wrapping is at word boundaries
- [ ] Maximum ~350px width for description columns
- [ ] Readable format

### Very Wide Tables
- [ ] Tables with 15+ columns render correctly
- [ ] Horizontal scrollbar appears
- [ ] Scrolling works smoothly
- [ ] First few columns stay readable while scrolling right

### Mobile/Responsive (if testing on mobile/tablet)
- [ ] Horizontal scrolling available
- [ ] Page does NOT gain unwanted horizontal scroll
- [ ] Only table wrapper scrolls
- [ ] Text remains readable on narrower screens

### Theme (if theme toggle available)
- [ ] Light theme: table visible, readable
- [ ] Dark theme: table visible, readable
- [ ] Theme colors preserved

---

## Performance Checks

- [ ] Table renders without lag
- [ ] Scrolling is smooth
- [ ] No console errors related to tables/markdown
- [ ] Page performance not degraded

## Developer Tools Inspection

Open browser DevTools (F12) and verify:

- [ ] `.table-wrapper` div is present in DOM
- [ ] `.table-wrapper` has `overflow-x: auto`
- [ ] Table has `table-layout: auto`
- [ ] Table has `width: max-content`
- [ ] Table cells have `white-space: nowrap`
- [ ] Table cells have `word-break: normal`
- [ ] No warnings/errors in Console
- [ ] No CSS conflicts or overrides

---

## Final Acceptance Criteria

### ✓ PASS If ALL the following are true:

1. **No character-by-character breaking** — "Employee" displays as "Employee", not "E m p l o y e e"
2. **All columns readable** — Employee ID, Name, Department, Email, Role all readable
3. **Proper column widths** — Columns have sensible minimum widths, not tiny
4. **Horizontal scrolling works** — Wide tables can be scrolled horizontally
5. **No page overflow** — Page itself does NOT scroll horizontally, only table scrolls
6. **Data not hidden** — All data accessible (not truncated or removed)
7. **Theme preserved** — Dark cinematic theme maintained
8. **Performance acceptable** — No lag or slowdown
9. **Responsive** — Works on different screen sizes

### ✗ FAIL If ANY of the following occur:

❌ "Employee" renders as "E m p l o y e e"
❌ Emails render character-by-character
❌ Columns are squeezed to unreadable widths
❌ Data is truncated or hidden
❌ Table does NOT scroll horizontally for wide tables
❌ Page gains unwanted horizontal scroll
❌ Theme is broken or colors are wrong
❌ Console shows errors related to table rendering
❌ Performance is degraded

---

## Sign-Off

- [ ] All tests completed successfully
- [ ] No failures detected
- [ ] Table rendering is correct and readable
- [ ] CSS fix is ready for production

**Tester Name:** ___________________  
**Date:** ___________________  
**Browser/Version:** ___________________  
**Test Environment:** ___________________

