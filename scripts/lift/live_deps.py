"""The headers each object of the live build was compiled with, so that build_live.py recompiles it when one changes.

A source's headers are found by scanning its #include lines and, in turn, those of every header found, resolved as cl
resolves them: "name" in the directory of the file that has the line, then in the directories of the files that
included that one (innermost first), then in the /I directories in their order; <name> in the /I directories. A name
found in none of them (the SDK's and the C runtime's headers) is left out. An include inside #if counts whether or not
it is compiled: at worst a needless recompile, never a missed one. A header cl is given with /FI (Deps' forced) counts
as an include on the source's first line.

The record, core/.live_deps.json, keeps for each source the sha256 of each of its headers when its object was compiled
(paths relative to the record, so a generated/ folder copied to another checkout is checked against that checkout's
headers). An object is stale when one of them has changed or is gone. A source without a record (the first build with
this module, a new source) is scanned, and its object is stale when one of the headers is newer than it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

INCLUDE = re.compile(rb'#[ \t]*include[ \t]*(?:"([^"\r\n]+)"|<([^>\r\n]+)>)')  # a literal start: fast on big sources
VERSION = 1


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(path))


def directives(data: bytes) -> list[tuple[bool, str]]:
    """(quoted, name) of each #include line of a file, in order."""
    out = []
    for m in INCLUDE.finditer(data):
        start = data.rfind(b"\n", 0, m.start()) + 1
        if data[start:m.start()].strip(b" \t"):
            continue  # not the first thing on its line: in a comment, a string
        name = m.group(1) if m.group(1) is not None else m.group(2)
        out.append((m.group(1) is not None, name.decode("latin-1")))
    return out


def includes(source: Path, include_dirs, cache: dict | None = None, forced=()) -> list[str]:
    """The headers source includes, directly or not, that exist in the searched directories: normalised absolute paths.
    forced: the names cl is given with /FI, each read as if the source began with #include "name"."""
    cache = {} if cache is None else cache
    dirs = [str(d) for d in include_dirs]
    found: set[str] = set()
    seen: set[tuple[str, tuple[str, ...]]] = set()

    def visit(path: str, outer: tuple[str, ...]) -> None:
        chain = (os.path.dirname(path), *outer)
        if (path, chain) in seen or len(chain) > 64:
            return
        seen.add((path, chain))
        if path not in cache:
            with open(path, "rb") as f:
                cache[path] = directives(f.read())
        for quoted, name in cache[path]:
            for d in (*chain, *dirs) if quoted else dirs:
                candidate = os.path.join(d, name)
                if os.path.isfile(candidate):
                    header = _key(candidate)
                    found.add(header)
                    visit(header, chain)
                    break

    top = (os.path.dirname(_key(source)),)
    for name in forced:
        for d in (*top, *dirs):
            candidate = os.path.join(d, name)
            if os.path.isfile(candidate):
                header = _key(candidate)
                found.add(header)
                visit(header, top)
                break
    visit(_key(source), ())
    return sorted(found)


class Deps:
    """The record of one folder's objects. reason() for each source, will_compile() for each that is recompiled, then
    compiled() once the compiler has succeeded (save() alone keeps what reason() adopted)."""

    def __init__(self, path: Path, forced=()):
        self.path = Path(path)
        self.forced = tuple(forced)  # names the compiles are given with /FI (includes)
        self.base = self.path.parent
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.sources: dict[str, dict[str, str]] = data["sources"] if data.get("version") == VERSION else {}
        except (OSError, ValueError, KeyError, AttributeError):
            self.sources = {}
        self.pending: dict[str, dict[str, str]] = {}
        self.dirty = False
        self._hashes: dict[str, str | None] = {}
        self._directives: dict = {}

    def _rel(self, header: str) -> str:
        try:
            return os.path.relpath(header, self.base).replace("\\", "/")
        except ValueError:  # another drive
            return header

    def _abs(self, recorded: str) -> str:
        return _key(os.path.join(self.base, recorded))

    def _hash(self, header: str) -> str | None:
        if header not in self._hashes:
            try:
                with open(header, "rb") as f:
                    self._hashes[header] = hashlib.sha256(f.read()).hexdigest()
            except OSError:
                self._hashes[header] = None
        return self._hashes[header]

    def scan(self, source: Path, include_dirs) -> dict[str, str]:
        headers = includes(source, include_dirs, self._directives, self.forced)
        return {self._rel(h): self._hash(h) for h in headers if self._hash(h) is not None}

    def reason(self, source: Path, obj: Path, include_dirs, adopt: bool = False) -> list[str]:
        """Why obj must be compiled again for its headers ("<header> changed", "<header> newer"); empty when it need
        not be. adopt: without a record, the headers there are now are taken to be the ones obj was compiled with."""
        recorded = self.sources.get(source.name)
        if recorded is not None:
            return sorted({f"{Path(h).name} changed" for h, sha in recorded.items() if self._hash(self._abs(h)) != sha})
        now = self.scan(source, include_dirs)
        built = obj.stat().st_mtime if obj.exists() else None
        newer = sorted({f"{Path(h).name} newer" for h in now if built is None or os.stat(self._abs(h)).st_mtime > built})
        if newer and not (adopt and built is not None):
            self.pending[source.name] = now
            return newer
        self.sources[source.name], self.dirty = now, True
        return []

    def will_compile(self, source: Path, include_dirs) -> None:
        if source.name not in self.pending:
            self.pending[source.name] = self.scan(source, include_dirs)

    def compiled(self) -> None:
        self.sources.update(self.pending)
        self.pending.clear()
        self.dirty = True
        self.save()

    def forget_missing(self, names) -> None:
        """Drops the records of sources that are gone (a shard removed)."""
        gone = set(self.sources) - set(names)
        for name in gone:
            del self.sources[name]
        self.dirty |= bool(gone)

    def save(self) -> None:
        if not self.dirty:
            return
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"version": VERSION, "sources": self.sources}, indent=0, sort_keys=True) + "\n",
                       encoding="utf-8", newline="\n")
        os.replace(tmp, self.path)
        self.dirty = False
