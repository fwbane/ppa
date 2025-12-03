from collections import Counter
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

for id, perf in sorted(session.performances.items(), key=lambda x: x[1][0].performance_notes[0].start_time):
    logger.info(f"Title: {reference_library[id]['title']}, Score: {perf[0].alignment_score}, Start Time: {perf[0].performance_notes[0].start_time}, End Time: {perf[0].performance_notes[-1].end_time}")
    logger.info(f"Number of reference notes: {reference_library[id]['note_count'] }, number of performance notes: {len(perf[0].performance_notes)}")
    logger.info(f"Number of additional notes: {len([n for n in perf[0].performance_notes if n.match_type == 'additional'])}")
    logger.info(f"Number of missed notes: {len([n for n in perf[0].performance_notes if n.match_type == 'missed'])}")
    logger.info(f"Counter of error_types: {Counter([n.error_category for n in perf[0].performance_notes])}")

perf[0].visualize(save_path='test.svg')