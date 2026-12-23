import sys
sys.path.append('.')
from backend.services.hybrid_search import _norm_structured
from backend.services.entity_grounding import RelationalStore, get_relational_store
from backend.services.cache_service import BM25CorpusCache

cache = BM25CorpusCache()
store = get_relational_store(cache, 'enterprise')
tables = store.tables()

alloc = tables['structured:2e68a9864f714458']
role_filter = 'Backend Engineer'
role_project_filter = 'Orion'

role_filter_norm = _norm_structured(role_filter)
print('role_filter_norm:', role_filter_norm)

resolved = RelationalStore().resolve_project('Orion')
print('Resolved project:', resolved)

if resolved:
    resolved_role_project_id = resolved[0]
    role_project_id_norm = _norm_structured(resolved_role_project_id)
    print('resolved_role_project_id:', resolved_role_project_id)
    print('role_project_id_norm:', role_project_id_norm)

print()
print('Filtering allocation rows:')
for entry in tables['structured:2e68a9864f714458']['rows']:
    vals = entry.get('values', {})
    role_val = _norm_structured(vals.get('projectrole', ''))
    project_id = _norm_structured(vals.get('projectid', ''))
    role_match = 'backendengineer' in role_val
    project_match = project_id == 'prj002'
    if 'backendengineer' in _norm_structured(entry.get('values', {}).get('projectrole', '')):
        print(f'  role={entry["values"].get("projectrole")!r} | pid={entry["values"].get("projectid")!r} | role_match={role_match} | project_match={project_match}')