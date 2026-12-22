"""Offline object recognition for Mission Studio."""
import json
from pathlib import Path

MODELS = Path(__file__).parent / "models"
CLASSES = tuple(json.loads((MODELS / "classes.json").read_text()))
SIZE = 320
STRIDE = 16
