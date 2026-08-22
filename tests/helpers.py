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


def load_file(file_path: str) -> dict:
    path = Path(file_path)
    if not path.exists():
        path = Path(f"tests/{file_path}")

    with open(path.resolve(), encoding="utf-8") as file:
        return json.load(file)


def load_fixture(fixture_name: str, file_path: str = None) -> dict:
    if file_path is None:
        file_path = "tests/mocks/fixtures.json"

    fixture_paths = fixture_name.split("/")

    json_file: dict = load_file(file_path)

    result = json_file
    for p in fixture_paths:
        if p != "":
            result = result.get(p)

    return result
