"""Verify authoritative directory data."""
import pandas as pd
d = pd.read_excel('knowledge_base/Employee_Directory.xlsx')
print('=== Names referenced in the wrong answer ===')
for name in ['Aarav Sharma', 'Priya Mehta', 'Siddharth Kapoor', 'Arjun Verma']:
    row = d[d['Employee Name'].astype(str).str.strip() == name]
    if len(row):
        r = row.iloc[0]
        print(repr(name), '->', r['Employee ID'], '| dept=', r['Department'],
              '| desig=', r['Designation'], '| floor=', r['Office Floor'])
    else:
        print(repr(name), '-> NOT FOUND in directory')
print()
print('=== EMP013 and EMP011 authoritative rows ===')
for emp in ['EMP013', 'EMP011']:
    row = d[d['Employee ID'].astype(str).str.strip() == emp]
    if len(row):
        r = row.iloc[0]
        print(emp, '->', r['Employee Name'], '| dept=', r['Department'],
              '| desig=', r['Designation'], '| floor=', r['Office Floor'])
print()
print('=== Backend Engineer + QA Engineer allocations (all projects) ===')
alloc = pd.read_excel('knowledge_base/project_allocation.xlsx')
for role in ['Backend Engineer', 'QA Engineer']:
    sub = alloc[alloc['Project Role'].astype(str).str.strip() == role]
    print(role)
    print(sub[['Employee ID', 'Project ID', 'Project Name', 'Project Role', 'Reporting Manager']].to_string())
