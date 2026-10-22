import json
import warnings
from pathlib import Path


def load_directory(directory: str) -> dict:
    fixtures = {}

    for path_file in Path(directory).rglob("*.json"):

        with open(path_file, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
                if isinstance(data, dict):
                    for key in data:
                        if key in fixtures:
                            warnings.warn(f"Duplicated key '{key}' find on file {path_file}")
                    fixtures.update(data)
            except json.JSONDecodeError:
                print(f"Error when reading {path_file}: Invalid Json")

    return fixtures
