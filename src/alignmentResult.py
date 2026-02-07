from dataclasses import dataclass
from typing import Dict, List, Tuple
import numpy as np

@dataclass
class AlignmentResult:
    """
    Encapsulates DTW alignment result with automatic index translation.
    
    All indices are stored in the original performance note coordinate space,
    eliminating the need for manual offset calculations in calling code.
    """
    cost: float
    path: List[Tuple[int, int]]  # (ref_idx, perf_idx) in original indices, -1 for gaps
    perf_start: int  # Start index in original performance notes
    perf_end: int    # End index in original performance notes (inclusive)
    ref_id: int = -1 # ID of the reference piece matched
    ref_title: str = "" # Title of the reference piece (optional)
    
    @property
    def is_valid(self) -> bool:
        """Returns True if this represents a valid alignment."""
        return self.cost != np.inf and self.perf_start >= 0 and self.perf_end >= 0
    
    @property
    def num_notes_matched(self) -> int:
        """Number of performance notes in the aligned span."""
        if not self.is_valid:
            return 0
        return self.perf_end - self.perf_start + 1
    
    @property
    def normalized_cost(self) -> float:
        """Cost normalized by number of notes matched."""
        n = self.num_notes_matched
        if n == 0:
            return np.inf
        return self.cost / n
    
    def translate_path_to_slice(self) -> List[Tuple[int, int]]:
        """
        Convert path to slice-relative indices for Performance class.
        
        The Performance class expects perf indices relative to its own notes array,
        not the full session performance notes.
        """
        return [
            (ref_idx, perf_idx - self.perf_start if perf_idx != -1 else -1)
            for ref_idx, perf_idx in self.path
        ]
    
    @classmethod
    def invalid(cls) -> 'AlignmentResult':
        """Factory method for creating an invalid/failed alignment result."""
        return cls(cost=np.inf, path=[], perf_start=-1, perf_end=-1)
