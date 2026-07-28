"""Tier-1 manifest: which references a real practice file is known to contain.

This is the closest thing to ground truth available for real recordings --
supplied by a human who knows what was played, not derived from the aligner
under test. It only carries reference-level facts (which pieces, in what
order, whether a repeat was played), so it can only check the coarse stage's
identification and label-free fine-stage signals (coverage, monotonicity),
never per-note correctness -- that is what Tier 0 is for.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ManifestEntry:
    """One practice file's expected reference content."""

    practice_file: str
    contains: list[str]
    ordered: bool = False
    has_repeat: bool = False
    # Groups of reference ids that are near-duplicates of each other (e.g. two
    # takes of the same scale saved as separate reference files). Matching
    # *any one* of a group should count as identifying the group; matching
    # more than one should not be punished as a false positive. See the
    # C_major_scale / C_major_scale_01 note in HANDOFF.md.
    alias_groups: list[list[str]] = field(default_factory=list)

    def canonicalize(self, reference_ids: set[str]) -> set[str]:
        """Collapse any alias-group members present in ``reference_ids`` onto
        that group's single canonical id (the group's last entry)."""
        result = set(reference_ids)
        for group in self.alias_groups:
            present = result & set(group)
            if present:
                canonical = group[-1]
                result -= set(group)
                result.add(canonical)
        return result


def load_manifest(path: str | Path) -> dict[str, ManifestEntry]:
    """Load the Tier-1 manifest, keyed by practice filename (e.g. ``foo.mid``)."""
    raw = yaml.safe_load(Path(path).read_text()) or {}
    entries: dict[str, ManifestEntry] = {}
    for practice_file, spec in raw.items():
        spec = spec or {}
        entries[practice_file] = ManifestEntry(
            practice_file=practice_file,
            contains=list(spec.get("contains", [])),
            ordered=bool(spec.get("ordered", False)),
            has_repeat=bool(spec.get("has_repeat", False)),
            alias_groups=[list(group) for group in spec.get("alias_groups", [])],
        )
    return entries
