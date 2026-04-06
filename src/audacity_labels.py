"""Utilities for Audacity label track import/export."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class AudacityLabel:
    """Represents one Audacity label row."""

    start_time: float
    end_time: float
    text: str = ""


def parse_label_line(line: str) -> AudacityLabel | None:
    """Parse one Audacity label line.

    Supports the default tab-delimited format:
    start_time<TAB>end_time<TAB>text
    """
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.startswith("#"):
        return None
    if stripped.startswith("\\"):
        # Extended spectral label continuation line.
        return None

    parts = stripped.split("\t")
    if len(parts) < 2:
        return None

    start_time = float(parts[0])
    end_time = float(parts[1])
    text = parts[2] if len(parts) > 2 else ""
    return AudacityLabel(start_time=start_time, end_time=end_time, text=text)


def parse_label_file(path: str | Path) -> list[AudacityLabel]:
    """Parse an Audacity label text file."""
    label_path = Path(path)
    if not label_path.exists():
        raise FileNotFoundError(f"Label file not found: {label_path}")

    labels: list[AudacityLabel] = []
    for raw_line in label_path.read_text(encoding="utf-8").splitlines():
        parsed = parse_label_line(raw_line)
        if parsed is not None:
            labels.append(parsed)
    return labels


def labels_to_spans(labels: list[AudacityLabel], ref_id: int) -> list[dict[str, Any]]:
    """Convert labels to span request payloads."""
    spans: list[dict[str, Any]] = []
    for idx, label in enumerate(labels):
        spans.append(
            {
                "ref_id": ref_id,
                "start_time": float(label.start_time),
                "end_time": float(label.end_time),
                "label_text": label.text,
                "label_index": idx,
            }
        )
    return spans


def export_spans_to_audacity_labels(
    spans: list[dict[str, Any]],
    path: str | Path,
    text_template: str = "{index} {ref_id} {ref_title}",
) -> Path:
    """Export span dictionaries to an Audacity label text file."""
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    for index, span in enumerate(spans):
        start_time = float(span.get("start_time", 0.0))
        end_time = float(span.get("end_time", start_time))
        text = text_template.format(
            index=index,
            ref_id=span.get("ref_id", ""),
            ref_title=span.get("ref_title", ""),
            span_id=span.get("span_id", ""),
            start_time=start_time,
            end_time=end_time,
        ).strip()
        lines.append(f"{start_time:.6f}\t{end_time:.6f}\t{text}")

    output.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return output
