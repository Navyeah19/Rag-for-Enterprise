#!/usr/bin/env python3
"""Debug the Project Orion incident duplication issue more specifically."""

import pandas as pd
import sys
import re
from collections import defaultdict

# Add the project root to Python path
sys.path.append('.')

from backend.services.structured_query_detector import detect_structured_intent
from backend.services.structured_joins import join_table, discover_join_keys

def _norm_structured(value) -> str:
    """Normalize a structured value like in the service."""
    import re
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())

def debug_join_issue():
    """Debug the specific join issue with Project Orion incidents."""
    
    print("=== Debugging Project Orion Join Issue ===")
    
    query = "What security incidents affected Project Orion, and which teams handled them?"
    intent = detect_structured_intent(query)
    print(f"Query: {query}")
    print(f"Intent: {intent}")
    
    # Read the actual data
    print("\n=== Reading Actual Data ===")
    incident_df = pd.read_csv('knowledge_base/incident_log.csv')
    alloc_df = pd.read_excel('knowledge_base/project_allocation.xlsx')
    
    print(f"Incident columns: {incident_df.columns.tolist()}")
    print(f"Allocation columns: {alloc_df.columns.tolist()}")
    
    # Filter for Project Orion incidents (PRJ002)
    orion_incidents = incident_df[incident_df['Project ID'] == 'PRJ002']
    print(f"\nProject Orion incidents: {len(orion_incidents)}")
    for _, row in orion_incidents.iterrows():
        print(f"  {row['Incident ID']}: Employee {row['Employee ID']}, Team: {row['Assigned Team']}")
    
    # Check how many allocation records exist for each incident employee
    print("\n=== Allocation Analysis ===")
    for _, incident in orion_incidents.iterrows():
        emp_id = incident['Employee ID']
        emp_allocs = alloc_df[alloc_df['Employee ID'] == emp_id]
        print(f"Employee {emp_id} (incident {incident['Incident ID']}): {len(emp_allocs)} allocation records")
        if len(emp_allocs) > 0:
            for _, alloc in emp_allocs.iterrows():
                print(f"  - Project: {alloc['Project ID']} ({alloc.get('Project Name', 'N/A')}), Role: {alloc.get('Project Role', 'N/A')}")
    
    # Simulate the join process
    print("\n=== Simulating Join Process ===")
    
    # Convert to the format expected by join_table
    def df_to_table(df, sid, filename, title):
        """Convert DataFrame to structured table format."""
        headers = df.columns.tolist()
        rows = []
        for idx, (_, row) in enumerate(df.iterrows()):
            values = {_norm_structured(col): str(row[col]) for col in headers}
            chunk_id = f"{sid}-{idx+1}"
            rows.append({
                "row": idx + 2,  # Excel row (1-indexed + header)
                "id": chunk_id,
                "record": {
                    "id": chunk_id,
                    "filename": filename,
                    "path": filename,
                    "metadata": {"headers": headers, "structured_id": sid}
                },
                "values": values
            })
        
        return {
            "filename": filename,
            "sheet": "Sheet1", 
            "title": title,
            "headers": headers,
            "rows": rows
        }
    
    # Convert incident and allocation data
    incident_table = df_to_table(incident_df, "incidents", "incident_log.csv", "Incident Log")
    alloc_table = df_to_table(alloc_df, "allocations", "project_allocation.xlsx", "Project Allocations")
    
    tables = {
        "incidents": incident_table,
        "allocations": alloc_table
    }
    
    # Discover join keys
    join_keys = discover_join_keys(tables)
    print(f"Discovered join keys: {join_keys}")
    
    # Filter incident table for Project Orion only
    orion_incident_rows = [
        row for row in incident_table["rows"]
        if _norm_structured(row["values"].get("projectid", "")) == _norm_structured("PRJ002")
    ]
    
    print(f"Project Orion incident rows: {len(orion_incident_rows)}")
    
    # Create filtered incident table
    filtered_incident_table = dict(incident_table)
    filtered_incident_table["rows"] = orion_incident_rows
    
    filtered_tables = {
        "incidents": filtered_incident_table,
        "allocations": alloc_table
    }
    
    # Perform the join
    join_result = join_table(filtered_tables, "incidents")
    
    print(f"\nJoin result: {len(join_result.records)} records")
    for record in join_result.records:
        incident_id = record.base.values.get("incidentid", "")
        emp_id = record.base.values.get("employeeid", "")
        team = record.base.values.get("assignedteam", "")
        print(f"  Base: {incident_id}, Employee: {emp_id}, Team: {team}")
        print(f"  Related records: {len(record.related)}")
        for related in record.related:
            proj_name = related.values.get("projectname", "")
            role = related.values.get("projectrole", "")
            print(f"    - Project: {proj_name}, Role: {role}, Source: {related.source_name}")
    
    # Check for duplication: Count unique incident IDs in joined result
    unique_incidents = set()
    duplicated_incidents = set()
    
    for record in join_result.records:
        incident_id = record.base.values.get("incidentid", "")
        if incident_id in unique_incidents:
            duplicated_incidents.add(incident_id)
        else:
            unique_incidents.add(incident_id)
    
    print(f"\nDuplication Analysis:")
    print(f"  Unique incidents: {len(unique_incidents)}")
    print(f"  Duplicated incidents: {len(duplicated_incidents)}")
    if duplicated_incidents:
        print(f"  Duplicated IDs: {duplicated_incidents}")
        print("  ERROR: Incidents are duplicated in the join result!")
    else:
        print("  OK: No incident duplication detected")
    
    return join_result

if __name__ == "__main__":
    debug_join_issue()