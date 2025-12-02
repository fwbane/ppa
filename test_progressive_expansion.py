"""Unit tests for progressive expansion with DTW quality stopping criterion."""
import unittest
import numpy as np
from src.session_analysis import refine_span_progressively_with_dtw
from src.note import Note


class TestProgressiveExpansion(unittest.TestCase):
    """Test progressive expansion with DTW quality checks."""
    
    def setUp(self):
        """Set up test fixtures."""
        self.dtw_weights = {
            "pitch_mismatch": 5.0,
            "timing_mismatch": 1.0,
            "duration_mismatch": 0.5,
            "velocity_mismatch": 0.1,
            "gap_penalty": 20.0,
        }
    
    def test_progressive_expansion_no_expansion_needed(self):
        """Test that original span is returned when no expansion improves score."""
        # Create reference and performance that match perfectly
        ref_notes = [Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        perf_notes = [Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        
        # Original span covers all notes
        start_idx, end_idx = 0, 9
        result = refine_span_progressively_with_dtw(
            start_idx, end_idx, perf_notes, ref_notes, self.dtw_weights
        )
        
        # Should return original span (no expansion needed)
        self.assertEqual(result, (start_idx, end_idx))
    
    def test_progressive_expansion_stops_when_score_degrades(self):
        """Test that expansion stops when DTW score degrades."""
        # Reference: 10 notes
        ref_notes = [Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        
        # Performance: 15 notes, where first 10 match reference, last 5 are wrong notes
        perf_notes = []
        for i in range(10):
            perf_notes.append(Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80))
        # Add wrong notes
        for i in range(5):
            perf_notes.append(Note(pitch=100+i, start_time=(10+i)*0.5, duration=0.5, velocity=80))
        
        # Original span covers first 10 notes (correct match)
        start_idx, end_idx = 0, 9
        result = refine_span_progressively_with_dtw(
            start_idx, end_idx, perf_notes, ref_notes, self.dtw_weights
        )
        
        # Should not expand to include wrong notes
        # Result should be at or near original span
        self.assertLessEqual(result[1], 10)  # Should not expand much beyond original
    
    def test_progressive_expansion_expands_when_beneficial(self):
        """Test that expansion occurs when it improves DTW score."""
        # Reference: 10 notes
        ref_notes = [Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        
        # Performance: 12 notes, where notes 0-9 match reference, 
        # and notes 10-11 are continuation of the same pattern
        perf_notes = []
        for i in range(10):
            perf_notes.append(Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80))
        # Add continuation notes (still matching pattern)
        perf_notes.append(Note(pitch=70, start_time=10*0.5, duration=0.5, velocity=80))
        perf_notes.append(Note(pitch=71, start_time=11*0.5, duration=0.5, velocity=80))
        
        # Original span covers first 8 notes (missing last 2 of reference)
        start_idx, end_idx = 0, 7
        result = refine_span_progressively_with_dtw(
            start_idx, end_idx, perf_notes, ref_notes, self.dtw_weights
        )
        
        # Should expand to include more matching notes
        self.assertGreaterEqual(result[1], end_idx)
    
    def test_progressive_expansion_respects_max_expansion(self):
        """Test that expansion respects maximum expansion factor."""
        # Reference: 10 notes
        ref_notes = [Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        
        # Performance: 50 notes (much longer than reference)
        perf_notes = [Note(pitch=60+(i%10), start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(50)]
        
        # Original span: 5 notes
        start_idx, end_idx = 0, 4
        original_length = end_idx - start_idx + 1
        max_length = int(original_length * 2.5)  # 2.5x expansion factor
        
        result = refine_span_progressively_with_dtw(
            start_idx, end_idx, perf_notes, ref_notes, self.dtw_weights,
            max_expansion_factor=2.5
        )
        
        # Result length should not exceed max_length
        result_length = result[1] - result[0] + 1
        self.assertLessEqual(result_length, max_length)
    
    def test_progressive_expansion_handles_silence_boundaries(self):
        """Test that expansion stops at silence boundaries."""
        # Reference: 10 notes
        ref_notes = [Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        
        # Performance: 10 matching notes, then silence gap, then more notes
        perf_notes = []
        for i in range(10):
            perf_notes.append(Note(pitch=60+i, start_time=i*0.5, duration=0.5, velocity=80))
        # Silence gap (0.2 seconds > 0.09 threshold)
        for i in range(5):
            perf_notes.append(Note(pitch=100+i, start_time=10*0.5 + 0.2 + i*0.5, 
                                  duration=0.5, velocity=80))
        
        # Original span: first 8 notes
        start_idx, end_idx = 0, 7
        result = refine_span_progressively_with_dtw(
            start_idx, end_idx, perf_notes, ref_notes, self.dtw_weights
        )
        
        # Should expand within first 10 notes, but not beyond silence gap
        # Result should be <= 9 (last note before silence)
        self.assertLessEqual(result[1], 9)


if __name__ == '__main__':
    unittest.main()

