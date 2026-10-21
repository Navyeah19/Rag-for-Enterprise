#!/usr/bin/env python3
"""Analyze Project Orion incident duplication issue."""

import pandas as pd
import sys

def analyze_project_data():
    """Analyze the project and incident data structure."""
    
    # Read incident log
    print("=== INCIDENT LOG ===")
    incident_df = pd.read_csv('knowledge_base/incident_log.csv')
    print("Columns:", incident_df.columns.tolist())
    print("Total incidents:", len(incident_df))
    print("\nAll incidents:")
    print(incident_df.to_string(index=False))
    
    # Check for Project Orion (PRJ002) incidents
    print("\n=== PROJECT ORION INCIDENTS ===")
    orion_incidents = incident_df[incident_df['Project ID'] == 'PRJ002']
    print(f"Project Orion incidents count: {len(orion_incidents)}")
    print(orion_incidents.to_string(index=False))
    
    # Read project allocation
    print("\n\n=== PROJECT ALLOCATION ===")
    try:
        alloc_df = pd.read_excel('knowledge_base/project_allocation.xlsx')
        print("Columns:", alloc_df.columns.tolist())
        print("Total allocations:", len(alloc_df))
        
        # Show Project Orion allocations
        if 'Project ID' in alloc_df.columns:
            orion_allocs = alloc_df[alloc_df['Project ID'] == 'PRJ002']
            print(f"\nProject Orion allocations: {len(orion_allocs)}")
            print(orion_allocs.to_string(index=False))
        
        # Show unique projects
        if 'Project ID' in alloc_df.columns:
            print("\nAll Project IDs:")
            print(alloc_df['Project ID'].unique())
            
    except Exception as e:
        print(f"Error reading project allocation: {e}")
    
    return orion_incidents, alloc_df if 'alloc_df' in locals() else None

def analyze_join_issue():
    """Analyze potential join issues."""
    print("\n\n=== JOIN ANALYSIS ===")
    
    incident_df = pd.read_csv('knowledge_base/incident_log.csv')
    
    try:
        alloc_df = pd.read_excel('knowledge_base/project_allocation.xlsx')
        
        # Identify potential join keys
        incident_cols = set(incident_df.columns)
        alloc_cols = set(alloc_df.columns)
        common_cols = incident_cols & alloc_cols
        
        print("Common columns (potential join keys):", common_cols)
        
        if 'Employee ID' in common_cols and 'Project ID' in common_cols:
            print("\nPotential one-to-many join on Employee ID + Project ID")
            
            # Check for duplicates in incident table
            print("\nIncident table duplicates check:")
            incident_key_counts = incident_df.groupby(['Employee ID', 'Project ID']).size()
            duplicates = incident_key_counts[incident_key_counts > 1]
            if len(duplicates) > 0:
                print("Found duplicate keys in incident table:")
                print(duplicates)
            else:
                print("No duplicate keys in incident table")
            
            # Check allocation table
            print("\nAllocation table duplicates check:")
            alloc_key_counts = alloc_df.groupby(['Employee ID', 'Project ID']).size()
            duplicates = alloc_key_counts[alloc_key_counts > 1]
            if len(duplicates) > 0:
                print("Found duplicate keys in allocation table:")
                print(duplicates)
            else:
                print("No duplicate keys in allocation table")
                
            # Simulate the join
            print("\nSimulating join for Project Orion incidents:")
            orion_incidents = incident_df[incident_df['Project ID'] == 'PRJ002']
            for _, incident in orion_incidents.iterrows():
                emp_id = incident['Employee ID']
                proj_id = incident['Project ID']
                matching_allocs = alloc_df[
                    (alloc_df['Employee ID'] == emp_id) & 
                    (alloc_df['Project ID'] == proj_id)
                ]
                print(f"Incident {incident['Incident ID']} ({emp_id}, {proj_id}) -> {len(matching_allocs)} allocation records")
                if len(matching_allocs) > 1:
                    print("  WARNING: Multiple allocation records found - this causes row multiplication!")
                    print(matching_allocs.to_string(index=False))
                
    except Exception as e:
        print(f"Error in join analysis: {e}")

if __name__ == "__main__":
    analyze_project_data()
    analyze_join_issue()