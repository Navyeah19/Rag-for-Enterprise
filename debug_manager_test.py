import sys
import os
sys.path.append('.')
os.environ['TESTING'] = '1'

# Run a simple manager query test
from tests.test_structured_query_detector import _service, _incident_join_corpus, _join_text

# Create the test corpus
corpus = _incident_join_corpus()
print("Corpus created with", len(corpus), "chunks")

# Create a temp path for testing
import tempfile
with tempfile.TemporaryDirectory() as tmp_path:
    service = _service(tmp_path, corpus)
    result = service.retrieve("Who is the reporting manager of employee EMP013?", use_semantic=False)
    
    print("\\nResult chunks:", len(result.chunks))
    print("Citations:", result.citations)
    print("Citation details count:", len(result.citation_details))
    
    # Check join text
    text = _join_text(result)
    print("\\nJoin text preview:")
    print(text[:500] if text else "No join text found")
    
    # Check citation details for manager
    for i, detail in enumerate(result.citation_details):
        if 'employee_directory.xlsx' in detail.get('filename', ''):
            print(f"\\nDirectory citation {i}:")
            print(f"  Row number: {detail.get('row_number')}")
            print(f"  Filename: {detail.get('filename')}")
            if 'EMP011' in detail.get('chunk_text', ''):
                print("  Contains EMP011: YES")
            else:
                print("  Contains EMP011: NO")
                
        if 'project_allocation.xlsx' in detail.get('filename', ''):
            print(f"\\nAllocation citation {i}:")
            print(f"  Row number: {detail.get('row_number')}")  
            print(f"  Filename: {detail.get('filename')}")
            if 'reporting_manager: EMP011' in detail.get('chunk_text', ''):
                print("  Contains reporting_manager EMP011: YES")
            else:
                print("  Contains reporting_manager EMP011: NO")
