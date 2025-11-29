"""Module for io utils."""

import json
from pathlib import Path

import pretty_midi


def load_midi(path: str | Path) -> pretty_midi.PrettyMIDI:
    pm = pretty_midi.PrettyMIDI(path)
    return pm


def load_json(path: str | Path) -> dict:
    """
    Load a JSON file.

    Args:
        path (str | Path): input path to the json file.

    Return:
        dict: a dictionary.

    """
    with open(path, "r") as fr:
        return json.load(fr)


def save_json(dict: dict, path: str | Path) -> None:
    """
    Save a dictionary in a JSON file.

    Args:
        dict (dict): a dictionary to be saved.
        path (str | Path): output path to the json file.

    """
    with open(path, "w") as fw:
        json.dump(dict, fw, indent=4)


def load_txt(path: str | Path) -> str:
    """
    Load a raw text file (.txt, .md, .html, etc.).

    Args:
        path (str | Path): input path to the text file.

    Return:
        str: the raw text.

    """
    with open(path, "r") as fr:
        return fr.read()


def save_txt(text: str, path: str | Path) -> None:
    """
    Save a text in a text file (.txt, .md, .html, etc.).

    Args:
        text (str): a text
        path (str | Path): output path to the text file.

    """
    with open(path, "w") as fw:
        fw.write(text)
