"""Parse Test_Questions.pdf into evaluation dataset JSON format."""

import fitz
import json
import re
from pathlib import Path

def parse_questions_pdf(pdf_path: str) -> list[dict]:
    """Parse Test_Questions.pdf and extract all questions with metadata."""
    
    doc = fitz.open(pdf_path)
    full_text = ""
    for page in doc:
        full_text += page.get_text()
    
    questions = []
    current_category = None
    current_source = None
    question_number = 0
    in_cross_document = False
    cross_document_subsection = None
    
    lines = full_text.split('\n')
    
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        
        # Detect category headers (A., B., C., etc.)
        category_match = re.match(r'^([A-K])\.\s+(.+)$', line)
        if category_match:
            current_category = category_match.group(2).strip()
            current_source = None
            in_cross_document = (current_category == "CROSS-DOCUMENT QUERIES")
            cross_document_subsection = None
            
            # Extract source filename from category name if in parentheses
            if '(' in current_category and ')' in current_category:
                current_source = current_category[current_category.find('(')+1:current_category.rfind(')')]
                current_category = current_category[:current_category.find('(')].strip()
            
            i += 1
            continue
        
        # Detect cross-document subsections
        if in_cross_document:
            subsection_match = re.match(r'^Employee \+ Project Allocation$', line)
            if subsection_match:
                cross_document_subsection = "employee_project_allocation"
                i += 1
                continue
            subsection_match = re.match(r'^Project Allocation \+ Project Portfolio$', line)
            if subsection_match:
                cross_document_subsection = "project_allocation_portfolio"
                i += 1
                continue
            subsection_match = re.match(r'^Employee \+ Floor Plan$', line)
            if subsection_match:
                cross_document_subsection = "employee_floor_plan"
                i += 1
                continue
            subsection_match = re.match(r'^HR Handbook \+ Employee Directory$', line)
            if subsection_match:
                cross_document_subsection = "hr_handbook_employee_directory"
                i += 1
                continue
            subsection_match = re.match(r'^Leave Policy \+ HR Handbook$', line)
            if subsection_match:
                cross_document_subsection = "leave_policy_hr_handbook"
                i += 1
                continue
            subsection_match = re.match(r'^Employee \+ Security Policy$', line)
            if subsection_match:
                cross_document_subsection = "employee_security_policy"
                i += 1
                continue
            subsection_match = re.match(r'^Security Policy \+ Incident Log$', line)
            if subsection_match:
                cross_document_subsection = "security_policy_incident_log"
                i += 1
                continue
            subsection_match = re.match(r'^Project Portfolio \+ Sprint Minutes$', line)
            if subsection_match:
                cross_document_subsection = "project_portfolio_sprint"
                i += 1
                continue
            subsection_match = re.match(r'^Vendor Contract \+ Project Portfolio$', line)
            if subsection_match:
                cross_document_subsection = "vendor_contract_portfolio"
                i += 1
                continue
            subsection_match = re.match(r'^Vendor \+ Security Policy$', line)
            if subsection_match:
                cross_document_subsection = "vendor_security_policy"
                i += 1
                continue
            subsection_match = re.match(r'^SRS \+ HR Policy$', line)
            if subsection_match:
                cross_document_subsection = "srs_hr_policy"
                i += 1
                continue
            subsection_match = re.match(r'^SRS \+ Project Portfolio$', line)
            if subsection_match:
                cross_document_subsection = "srs_project_portfolio"
                i += 1
                continue
            subsection_match = re.match(r'^Sprint \+ Employee \+ Project Allocation$', line)
            if subsection_match:
                cross_document_subsection = "sprint_employee_project"
                i += 1
                continue
            subsection_match = re.match(r'^Complex Multi-Source Queries$', line)
            if subsection_match:
                cross_document_subsection = "complex_multi_source"
                i += 1
                continue
        
        # Detect numbered questions
        question_match = re.match(r'^(\d+)\.\s+(.+)$', line)
        if question_match and (current_category or in_cross_document):
            question_number += 1
            question_text = question_match.group(2).strip()
            
            # Determine expected sources based on category
            expected_sources = []
            difficulty = "medium"
            
            if current_category == "Employee_Directory.xlsx":
                expected_sources = ["Employee_Directory.xlsx"]
                difficulty = "easy"
            elif current_category == "floor_plan.png":
                expected_sources = ["floor_plan.png"]
                difficulty = "medium"
            elif current_category == "hr handbook.pdf":
                expected_sources = ["hr handbook.pdf"]
                difficulty = "medium"
            elif current_category == "leave__policy.pdf":
                expected_sources = ["leave__policy.pdf"]
                difficulty = "medium"
            elif current_category == "Project Portfolio.pptx":
                expected_sources = ["Project Portfolio.pptx"]
                difficulty = "medium"
            elif current_category == "project_allocation.xlsx":
                expected_sources = ["project_allocation.xlsx"]
                difficulty = "medium"
            elif current_category == "security policy.pdf":
                expected_sources = ["security policy.pdf"]
                difficulty = "medium"
            elif current_category == "Software Requirements Specification.docx":
                expected_sources = ["Software Requirements Specification.docx"]
                difficulty = "hard"
            elif current_category == "Sprint_Meeting_Minutes.md":
                expected_sources = ["Sprint_Meeting_Minutes.md"]
                difficulty = "medium"
            elif current_category == "vendor_contract.docx":
                expected_sources = ["vendor_contract.docx"]
                difficulty = "medium"
            elif current_category == "incident_log.csv":
                expected_sources = ["incident_log.csv"]
                difficulty = "easy"
            elif in_cross_document:
                # Map cross-document subsections to expected sources
                cross_sources = {
                    "employee_project_allocation": ["Employee_Directory.xlsx", "project_allocation.xlsx"],
                    "project_allocation_portfolio": ["project_allocation.xlsx", "Project Portfolio.pptx"],
                    "employee_floor_plan": ["Employee_Directory.xlsx", "floor_plan.png"],
                    "hr_handbook_employee_directory": ["hr handbook.pdf", "Employee_Directory.xlsx"],
                    "leave_policy_hr_handbook": ["leave__policy.pdf", "hr handbook.pdf"],
                    "employee_security_policy": ["Employee_Directory.xlsx", "security policy.pdf"],
                    "security_policy_incident_log": ["security policy.pdf", "incident_log.csv"],
                    "project_portfolio_sprint": ["Project Portfolio.pptx", "Sprint_Meeting_Minutes.md"],
                    "vendor_contract_portfolio": ["vendor_contract.docx", "Project Portfolio.pptx"],
                    "vendor_security_policy": ["vendor_contract.docx", "security policy.pdf"],
                    "srs_hr_policy": ["Software Requirements Specification.docx", "hr handbook.pdf"],
                    "srs_project_portfolio": ["Software Requirements Specification.docx", "Project Portfolio.pptx"],
                    "sprint_employee_project": ["Sprint_Meeting_Minutes.md", "Employee_Directory.xlsx", "project_allocation.xlsx"],
                    "complex_multi_source": "auto_detect",  # Will need manual review
                }
                expected_sources = cross_sources.get(cross_document_subsection, [])
                difficulty = "hard"
                current_category = f"cross_document_{cross_document_subsection}" if cross_document_subsection else "cross_document"
            
            # Check for unanswerable questions
            is_unanswerable = False
            if "Project Apollo" in question_text:
                is_unanswerable = True  # Apollo doesn't exist in the data
            
            question_id = f"Q{question_number:03d}"
            
            questions.append({
                "id": question_id,
                "category": current_category.lower().replace(' ', '_') if current_category else "unknown",
                "question": question_text,
                "ground_truth": "TO_BE_VERIFIED",
                "expected_sources": expected_sources,
                "difficulty": difficulty,
                "is_unanswerable": is_unanswerable,
                "cross_document": in_cross_document
            })
        
        i += 1
    
    return questions

def main():
    pdf_path = "Evaluation/Test_Questions.pdf"
    output_path = "Evaluation/evaluation_dataset.json"
    
    questions = parse_questions_pdf(pdf_path)
    
    dataset = {
        "metadata": {
            "version": "1.0",
            "created": "2025-01-15",
            "description": "Evaluation dataset for RAG1 enterprise knowledge base testing",
            "total_questions": len(questions),
            "note": "This dataset is for evaluation only and must NOT be indexed into Pinecone or BM25"
        },
        "questions": questions
    }
    
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(dataset, f, indent=2, ensure_ascii=False)
    
    print(f"Parsed {len(questions)} questions from {pdf_path}")
    print(f"Saved to {output_path}")
    
    # Print statistics
    categories = {}
    for q in questions:
        cat = q['category']
        categories[cat] = categories.get(cat, 0) + 1
    
    print("\nQuestions by category:")
    for cat, count in sorted(categories.items()):
        print(f"  {cat}: {count}")
    
    print(f"\nCross-document questions: {sum(1 for q in questions if q['cross_document'])}")
    print(f"Unanswerable questions: {sum(1 for q in questions if q['is_unanswerable'])}")

if __name__ == "__main__":
    main()
