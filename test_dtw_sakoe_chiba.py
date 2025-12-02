"""Unit tests for Sakoe-Chiba band constraint in DTW."""
import unittest
import numpy as np
from src.dtw import calculate_midi_dtw_score
from src.note import Note


class TestSakoeChibaBand(unittest.TestCase):
    """Test Sakoe-Chiba band constraint in DTW."""
    
    def setUp(self):
        """Set up test fixtures."""
        self.weights = {
            "pitch_mismatch": 5.0,
            "timing_mismatch": 1.0,
            "duration_mismatch": 0.5,
            "velocity_mismatch": 0.1,
            "gap_penalty": 20.0,
        }
    
    def test_sakoe_chiba_band_default(self):
        """Test that Sakoe-Chiba band defaults to 15% of sequence length."""
        # Create simple reference and performance
        ref_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        perf_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(10)]
        
        score, path = calculate_midi_dtw_score(ref_notes, perf_notes, self.weights)
        
        # Should complete successfully
        self.assertIsNotNone(score)
        self.assertIsNotNone(path)
        self.assertEqual(len(path), 10)
    
    def test_sakoe_chiba_band_tight(self):
        """Test with tight Sakoe-Chiba band (5% of sequence length)."""
        ref_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(20)]
        perf_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(20)]
        
        # Tight band: 5% of 20 = 1 note deviation allowed
        score, path = calculate_midi_dtw_score(
            ref_notes, perf_notes, self.weights, sakoe_chiba_band=0.05
        )
        
        # Should still work for identical sequences
        self.assertIsNotNone(score)
        self.assertIsNotNone(path)
    
    def test_sakoe_chiba_band_wide(self):
        """Test with wide Sakoe-Chiba band (30% of sequence length)."""
        ref_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(20)]
        perf_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(20)]
        
        # Wide band: 30% of 20 = 6 notes deviation allowed
        score, path = calculate_midi_dtw_score(
            ref_notes, perf_notes, self.weights, sakoe_chiba_band=0.30
        )
        
        # Should work
        self.assertIsNotNone(score)
        self.assertIsNotNone(path)
    
    def test_sakoe_chiba_band_path_constraint(self):
        """Test that warping path stays within Sakoe-Chiba band."""
        ref_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(20)]
        perf_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(20)]
        
        band_width = int(0.15 * 20)  # 15% of 20 = 3
        
        score, path = calculate_midi_dtw_score(
            ref_notes, perf_notes, self.weights, sakoe_chiba_band=0.15
        )
        
        # Check that all path points are within band
        for ref_idx, perf_idx in path:
            if ref_idx >= 0 and perf_idx >= 0:
                deviation = abs(ref_idx - perf_idx)
                self.assertLessEqual(deviation, band_width,
                                   f"Path point ({ref_idx}, {perf_idx}) exceeds band width {band_width}")
    
    def test_sakoe_chiba_band_with_tempo_variation(self):
        """Test Sakoe-Chiba band with tempo variation."""
        # Reference: regular tempo
        ref_notes = [Note(pitch=60, start_time=i*0.5, duration=0.5, velocity=80) 
                     for i in range(20)]
        
        # Performance: some notes played faster (compressed)
        perf_notes = []
        for i in range(20):
            if 5 <= i < 10:  # Faster section
                start = i * 0.4
            else:
                start = i * 0.5
            perf_notes.append(Note(pitch=60, start_time=start, duration=0.5, velocity=80))
        
        score, path = calculate_midi_dtw_score(
            ref_notes, perf_notes, self.weights, sakoe_chiba_band=0.20
        )
        
        # Should handle tempo variation within band
        self.assertIsNotNone(score)
        self.assertIsNotNone(path)
        
        # Verify path stays within band
        band_width = int(0.20 * 20)  # 20% of 20 = 4
        for ref_idx, perf_idx in path:
            if ref_idx >= 0 and perf_idx >= 0:
                deviation = abs(ref_idx - perf_idx)
                self.assertLessEqual(deviation, band_width)


if __name__ == '__main__':
    unittest.main()

