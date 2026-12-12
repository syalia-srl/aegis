"""Build on native CPython 3.13 x86-64 glibc with uv and packaging installed."""

import argparse
from collections import deque
from email.parser import BytesParser
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_metadata(path):
    with ZipFile(path) as wheel:
        (member,) = [
            name for name in wheel.namelist() if name.endswith(".dist-info/METADATA")
        ]
        metadata = BytesParser().parsebytes(wheel.read(member))
        notices = [
            name
            for name in wheel.namelist()
            if ".dist-info/licenses/" in name and not name.endswith("/")
        ]
    return metadata, notices


def locked_requirements(project):
    exported = subprocess.check_output(
        [
            "uv",
            "--no-cache",
            "--no-python-downloads",
            "export",
            "--offline",
            "--locked",
            "--project",
            str(project),
            "--python",
            sys.executable,
            "--no-default-groups",
            "--no-emit-project",
            "--no-header",
            "--no-annotate",
        ],
        text=True,
    )
    pins = {}
    for line in exported.replace("\\\n", "").splitlines():
        if not line or line.startswith("#"):
            continue
        requirement, *hashes = line.split(" --hash=")
        req = Requirement(requirement)
        if req.marker and not req.marker.evaluate({"extra": ""}):
            continue
        (pin,) = req.specifier
        name = canonicalize_name(req.name)
        if req.url or pin.operator != "==" or not hashes or name in pins:
            raise ValueError(f"Expected one hashed registry pin for {name}")
        pins[name] = Version(pin.version), {value.strip() for value in hashes}
    return pins


def fetch_wheel(package, hashes, ranks, destination):
    candidates = []
    for wheel in package.get("wheels", []):
        url = urlsplit(wheel["url"])
        if url.scheme != "https" or url.username or url.password:
            raise ValueError(f"Expected HTTPS wheel URL for {package['name']}")
        filename = unquote(url.path.rsplit("/", 1)[-1])
        name, version, _, tags = parse_wheel_filename(filename)
        if name != package["name"] or version != Version(package["version"]):
            raise ValueError(f"Lock wheel identity mismatch: {filename}")
        compatible = tags.intersection(ranks)
        if compatible and wheel["hash"] in hashes:
            candidates.append((min(ranks[tag] for tag in compatible), filename, wheel))
    if not candidates:
        raise ValueError(
            f"No compatible locked wheel for {package['name']}=={package['version']}"
        )
    _, filename, wheel = min(candidates, key=lambda item: item[:2])
    path = destination / filename
    with urlopen(wheel["url"], timeout=30) as response, path.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    if f"sha256:{digest(path)}" != wheel["hash"]:
        raise ValueError(f"Locked SHA-256 mismatch: {filename}")
    return path


def build(root_wheel, project, output, mode):
    if (
        sys.implementation.name != "cpython"
        or sys.version_info[:2] != (3, 13)
        or platform.system() != "Linux"
        or platform.machine() != "x86_64"
        or platform.libc_ver()[0] != "glibc"
        or sys.abiflags
    ):
        raise ValueError("Run on standard CPython 3.13 x86-64 glibc Linux")
    ranks = {tag: index for index, tag in enumerate(sys_tags())}
    root, version, _, tags = parse_wheel_filename(root_wheel.name)
    config = tomllib.loads((project / "pyproject.toml").read_text())["project"]
    lock = tomllib.loads((project / "uv.lock").read_text())
    (local,) = [pkg for pkg in lock["package"] if pkg["source"] == {"editable": "."}]
    if (
        root != "aegis-harness"
        or root != canonicalize_name(config["name"])
        or root != local["name"]
        or version != Version(config["version"])
        or version != Version(local["version"])
        or not tags.intersection(ranks)
    ):
        raise ValueError("Aegis wheel, project, lock and native target must match")
    pins = locked_requirements(project)
    registry = {}
    for pkg in lock["package"]:
        key = (pkg["name"], Version(pkg["version"]))
        if "registry" in pkg["source"] and key[0] in pins and pins[key[0]][0] == key[1]:
            if key in registry:
                raise ValueError(f"Ambiguous locked source for {key[0]}")
            registry[key] = pkg

    output.mkdir(parents=True, exist_ok=True)
    label = f"aegis-harness-{version}-cp313-linux-x86_64-gnu"
    with tempfile.TemporaryDirectory(prefix=".build-", dir=output) as temp:
        stage = Path(temp)
        bundle = stage / label
        wheels = bundle / "wheels"
        wheels.mkdir(parents=True)
        selected = {}
        root_copy = wheels / root_wheel.name
        shutil.copyfile(root_wheel, root_copy)
        pending = deque([(Requirement(f"{root}=={version}"), root_copy)])
        visited = set()
        while pending:
            req, local_path = pending.popleft()
            name = canonicalize_name(req.name)
            if req.url:
                raise ValueError(f"Direct URL dependency is unsupported: {name}")
            if name not in selected:
                if local_path:
                    path = local_path
                else:
                    if name not in pins:
                        raise ValueError(f"Missing runtime lock pin for {name}")
                    pin, hashes = pins[name]
                    path = fetch_wheel(registry[name, pin], hashes, ranks, wheels)
                metadata, notices = read_metadata(path)
                wheel_name, wheel_version, _, _ = parse_wheel_filename(path.name)
                if (
                    name != wheel_name
                    or name != canonicalize_name(metadata["Name"])
                    or wheel_version != Version(metadata["Version"])
                ):
                    raise ValueError(f"Wheel metadata mismatch: {path.name}")
                python = metadata.get("Requires-Python", "")
                if not SpecifierSet(python).contains(platform.python_version()):
                    raise ValueError(f"Unsupported Python for {path.name}")
                selected[name] = path, metadata, notices
            _, metadata, _ = selected[name]
            if not req.specifier.contains(metadata["Version"], prereleases=True):
                raise ValueError(f"Locked version violates dependency: {req}")
            dependencies = [
                Requirement(value) for value in metadata.get_all("Requires-Dist", [])
            ]
            if local_path:

                def active(items):
                    return {
                        (
                            canonicalize_name(item.name),
                            item.specifier,
                            frozenset(map(canonicalize_name, item.extras)),
                            item.url,
                        )
                        for item in items
                        if not item.marker or item.marker.evaluate({"extra": ""})
                    }

                if active(dependencies) != active(
                    map(Requirement, config["dependencies"])
                ):
                    raise ValueError(
                        "Aegis wheel runtime metadata does not match pyproject"
                    )
            for extra in {""}.union(map(canonicalize_name, req.extras)):
                if (name, extra) in visited:
                    continue
                visited.add((name, extra))
                pending.extend(
                    (dep, None)
                    for dep in dependencies
                    if not dep.marker or dep.marker.evaluate({"extra": extra})
                )

        requirements = []
        components = []
        for name, (path, metadata, notices) in sorted(selected.items()):
            pin = f"{name}=={metadata['Version']}"
            requirements.append(f"{pin} --hash=sha256:{digest(path)}")
            license_text = metadata.get("License-Expression") or metadata.get("License")
            if not license_text:
                license_text = ", ".join(
                    value
                    for value in metadata.get_all("Classifier", [])
                    if value.startswith("License ::")
                )
            components.append(
                f"{pin}\n  {path.name}\n  License: "
                f"{' '.join(license_text.split()) if license_text else 'see wheel metadata'}"
                + "".join(f"\n  {notice}" for notice in notices)
            )
        (bundle / "requirements.txt").write_text("\n".join(requirements) + "\n")
        (bundle / "COMPONENTS.txt").write_text("\n\n".join(components) + "\n")
        guide = Path(__file__).with_name("README.txt").read_text()
        if mode == "tui":
            guide = guide.split("[Web startup]", 1)[0] + (
                "In the intended workspace, run aegis to open the terminal UI.\n"
                "Run aegis config agent --help for scriptable configuration.\n"
            )
        else:
            guide = guide.replace("[Web startup]\n", "")
        (bundle / "README.txt").write_text(guide)
        archive = stage / f"{label}.tar.gz"
        with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
            tar.add(bundle, arcname=label)
        checksum = stage / f"{archive.name}.sha256"
        checksum.write_text(f"{digest(archive)}  {archive.name}\n")
        print(
            f"{len(selected)} wheels, {sum(w.stat().st_size for w in wheels.iterdir()):,} wheel bytes, "
            f"{archive.stat().st_size:,} archive bytes"
        )
        os.replace(archive, output / archive.name)
        os.replace(checksum, output / checksum.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument(
        "project", type=Path, help="directory with matching pyproject.toml and uv.lock"
    )
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=("web", "tui"), default="web")
    args = parser.parse_args()
    try:
        build(
            args.wheel.resolve(),
            args.project.resolve(),
            args.output.resolve(),
            args.mode,
        )
    except (ValueError, KeyError) as error:
        parser.exit(1, f"Wheelhouse build failed: {error}\n")
