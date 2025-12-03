from src.session import Session
from test_full_pipeline import *
from src.db_manager import init_db, add_reference_midi, get_all_references, get_session_by_id, TEST_DB_PATH
reference_library = get_all_references(TEST_DB_PATH)
from src.common import get_logger
logger = get_logger(__name__)

session = Session('data/performance/20241004_scales.mid')

session.scan_and_identify(reference_library)
session.create_performances(reference_library)
session.run_dtw_analysis()
session.process_all_results()

for p in sorted(session.performances.items(), key=lambda x: x[1][0].performance_notes[0].start_time):
    logger.info(f"Title: {reference_library[p[0]]['title']}, Score: {p[1][0].alignment_score}, Start Time: {p[1][0].performance_notes[0].start_time}, End Time: {p[1][0].performance_notes[-1].end_time}")
    logger.info(f"Number of reference notes: {reference_library[p[0]]['note_count'] }, number of performance notes: {len(p[1][0].performance_notes)}")
    logger.info(f"Number of additional notes: {len([n for n in p[1][0].performance_notes if n.match_type == 'additional'])}")
    logger.info(f"Number of missed notes: {len([n for n in p[1][0].performance_notes if n.match_type == 'missed'])}")
    logger.info(f"Number of additional notes: {len([n for n in p[1][0].reference_notes if n.match_type == 'additional'])}")
    logger.info(f"Number of missed notes: {len([n for n in p[1][0].reference_notes if n.match_type == 'missed'])}")