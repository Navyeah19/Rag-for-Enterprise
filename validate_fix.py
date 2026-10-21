import sys, os
sys.path.append('.')
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService

cache_path = os.path.join(os.getcwd(), 'cache', 'bm25_corpus.json')
service = HybridSearchService(BM25CorpusCache(cache_path))

query = 'What security incidents affected Project Orion, and which teams handled them?'
result = service.retrieve(query, use_semantic=False)

incidents = {}
for inc in ['INC001', 'INC002', 'INC003', 'INC004', 'INC005']:
    count = result.context.count(inc)
    if count > 0:
        incidents[inc] = count

print('INCIDENT_COUNTS:', incidents)

expected = ['INC001', 'INC002', 'INC005']
success = True
for inc in expected:
    count = incidents.get(inc, 0)
    if count == 1:
        print('OK:', inc, 'appears once')
    else:
        print('FAIL:', inc, 'appears', count, 'times')
        success = False

for inc in ['INC003', 'INC004']:
    count = incidents.get(inc, 0)
    if count == 0:
        print('OK:', inc, 'excluded')
    else:
        print('FAIL:', inc, 'should be excluded but appears', count, 'times')
        success = False

print('RESULT:', 'SUCCESS' if success else 'FAIL')
print('CONTEXT_LENGTH:', len(result.context))
