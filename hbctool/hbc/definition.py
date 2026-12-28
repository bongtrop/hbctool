import json
import pathlib

FOLDER = pathlib.Path(__file__).parent.absolute() / "definitions"


class HBCError(Exception):
    """A problem with the input that the user can act on."""


def load_definition(version):
    path = FOLDER / f"{version}.json"
    if not path.exists():
        raise HBCError(
            f"The HBC version ({version}) is not supported yet. "
            "If Hermes has published it, generate the definition with: python -m hbctool.update_definitions")
    with open(path) as f:
        return json.load(f)
