from src.session import Session
from test_full_pipeline import *
from src.db_manager import init_db, add_reference_midi, get_all_references, get_session_by_id, TEST_DB_PATH
reference_library = get_all_references(TEST_DB_PATH)
sess = Session('data/performance/20241004_scales.mid')
session = sess
session.scan_and_identify(reference_library)
session.create_performances(reference_library)
session.run_dtw_analysis()
session.process_all_results()
sess
for p in sorted(sess.performances.items(), key=lambda x: x[1][0].performance_notes[0].start_time):
 print(reference_library[p[0]]['title'], p[1][0].alignment_score, p[1][0].performance_notes[0].start_time,  p[1][0].performance_notes[-1].end_time)
