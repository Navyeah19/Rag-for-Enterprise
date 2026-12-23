import sys
sys.path.append('.')
import pytest
exit_code = pytest.main(['-v', 'tests/test_structured_query_detector.py::test_employee_reporting_manager_query_resolves_and_stays_scoped'])
