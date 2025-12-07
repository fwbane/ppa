import os
import sys
import argparse
from typing import List, Dict, Tuple
import numpy as np
from datetime import datetime
import time
from src.common import get_logger
logger = get_logger(__name__)
# NOTE: Assuming TEST_DB_PATH is now defined in src/db_manager.py
from src.db_manager import init_db, add_reference_midi, get_all_references, add_practice_session, TEST_DB_PATH
from src.session_analysis import scan_performance
from src.note import Note 
from src.load_midi import load_midi_notes
from src.library_manager import scan_directory_for_references, prepare_reference_library, get_reference_by_id
from src.session import Session

#perf_fp = 'data/performance/20241004_scales.mid'
#perf_fp = 'data/performance/20251203_wtc2_prelude7_fixed.mid'
perf_fp = '../src/20251206_practice.mid'
session = Session(perf_fp)
logger.info(len(session.performance_notes))

reference_dir = 'data/reference'
prepare_reference_library(reference_dir)
reference_library = get_all_references(TEST_DB_PATH)
session.scan_and_identify(reference_library)

for span in sorted(session.detected_spans, key=lambda x: x[2]):
    r = [r for r in reference_library if r['id'] == span[0]][0]
    print(r['title'], span[0:2])

session.create_performances(reference_library)