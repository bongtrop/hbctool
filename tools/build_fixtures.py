"""Compile tests/fixtures/sample.js with official Hermes compilers.

Usage: python tools/build_fixtures.py [VERSION ...]

Runs on macOS and Linux. Downloads published packages, checks their hashes, and
stores the compiled bundle with the compiler's own disassembly for each
bytecode version.
"""
import base64
import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor

REGISTRY = "https://registry.npmjs.org"
FIXTURES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "fixtures")
PLATFORM = "osx-bin" if sys.platform == "darwin" else "linux64-bin"
COMPILERS = {
    59: ("hermes-engine", "0.1.0"),
    60: ("hermes-engine", "0.1.1"),
    62: ("hermes-engine", "0.2.1"),
    71: ("hermes-engine", "0.3.0"),
    74: ("hermes-engine", "0.5.1"),
    76: ("hermes-engine", "0.7.2"),
    83: ("hermes-engine", "0.8.0"),
    84: ("hermes-engine", "0.11.0"),
    85: ("react-native", "0.69.12"),
    89: ("react-native", "0.70.15"),
    90: ("react-native", "0.71.19"),
    94: ("react-native", "0.72.17"),
    96: ("react-native", "0.76.0"),
    98: ("hermes-compiler", "250829098.0.19"),
    99: ("hermes-compiler", "260318099.0.9"),
}
# Syntax that older compilers reject: first version, extra script.
EXTRAS = (
    (71, "function* generator(limit) { for (var i = 0; i < limit; i++) yield i; }\nprint(generator(3).next());\n"),
    (89, "print(12345678901234567890n + 1n);\n"),
)


def download(package, release):
    with urllib.request.urlopen("%s/%s/%s" % (REGISTRY, package, release)) as response:
        dist = json.loads(response.read().decode())["dist"]
    with urllib.request.urlopen(dist["tarball"]) as response:
        data = response.read()
    if hashlib.sha1(data).hexdigest() != dist["shasum"]:
        raise RuntimeError("%s %s: hash mismatch" % (package, release))
    if "integrity" in dist:
        algorithm, expected = dist["integrity"].split("-", 1)
        if base64.b64encode(hashlib.new(algorithm, data).digest()).decode() != expected:
            raise RuntimeError("%s %s: integrity mismatch" % (package, release))
    return data


def extract_compiler(data, path):
    """Packages up to hermes-engine 0.4.1 name the compiler "hermes", later ones "hermesc"."""
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        members = [m for m in tar if m.name.endswith((PLATFORM + "/hermesc", PLATFORM + "/hermes"))]
        member = max(members, key=lambda m: m.name.endswith("hermesc"))
        with open(path, "wb") as f:
            f.write(tar.extractfile(member).read())
    os.chmod(path, 0o755)


def build(version):
    package, release = COMPILERS[version]
    folder = os.path.join(FIXTURES, str(version))
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(FIXTURES, "sample.js"), encoding="utf-8") as f:
        script = f.read()
    script += "".join(extra for since, extra in EXTRAS if version >= since)
    with tempfile.TemporaryDirectory() as tmp:
        compiler = os.path.join(tmp, "hermesc")
        extract_compiler(download(package, release), compiler)
        with open(os.path.join(tmp, "sample.js"), "w", encoding="utf-8") as f:
            f.write(script)
        subprocess.run([compiler, "-O", "-emit-binary", "-out", "sample.hbc", "sample.js"], check=True, cwd=tmp)
        dump = subprocess.run([compiler, "-O", "-dump-bytecode", "sample.js"], check=True, cwd=tmp,
                              stdout=subprocess.PIPE).stdout
        with open(os.path.join(tmp, "sample.hbc"), "rb") as f:
            bundle = f.read()
    actual = struct.unpack("<QI", bundle[:12])[1]
    if actual != version:
        raise RuntimeError("%s %s produced version %d, not %d" % (package, release, actual, version))
    for name, data in (("sample.hbc", bundle), ("sample.txt", dump)):
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
    return "%d: %s %s" % (version, package, release)


def main():
    versions = [int(v) for v in sys.argv[1:]] or sorted(COMPILERS)
    with ThreadPoolExecutor(4) as pool:
        for line in pool.map(build, versions):
            print(line, flush=True)


if __name__ == "__main__":
    main()
