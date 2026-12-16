"""Offline check of the Git index, working tree and reachable local history."""
import argparse
import re
import subprocess
from pathlib import Path

PATTERNS = {
    "Google API": rb"(?:AIza[A-Za-z0-9_-]{35}|AQ\.[A-Za-z0-9_.-]{18,})",
    "OAuth": rb"(?:ya29\.[A-Za-z0-9_.-]{15,}|1//[A-Za-z0-9_-]{24,}|GOCSPX-[A-Za-z0-9_-]{20,})",
    "private key": rb"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----",
    "provider token": rb"(?:gh[pousr]_[a-zA-Z0-9]{32,}|github_pat_[a-zA-Z0-9_]{40,}|sk-(?:proj-)?[a-zA-Z0-9_-]{32,}|AKIA[A-Z0-9]{16})",
    "saved credential": rb'''(?i)["'](?:gemini_api_key_enc|refresh_token|private_key|client_secret|access_token)["']\s*:\s*["'][^"'\r\n]{20,}''',
}
RULES = {key: re.compile(value) for key, value in PATTERNS.items()}
PRIVATE_FILE = re.compile(
    r"(?i)(?:\.env(?:\..*)?|\.npmrc|.*\.(?:pem|p12|pfx|key|sqlite)|"
    r"(?:.*(?:credentials|secrets|service[_-]account|client_secret).*|projects)\.json)"
)


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--staged", action="store_true")
    args = ap.parse_args()
    findings = 0
    checked = 0

    def inspect(data, label):
        nonlocal findings, checked
        checked += 1
        for kind, rule in RULES.items():
            if rule.search(data):
                print(kind, label)
                findings += 1

    objects = {}
    if args.history:
        for line in git("rev-list", "--objects", "--all").splitlines():
            oid, _, name = line.partition(b" ")
            objects[oid] = "history " + oid[:10].decode()
    for entry in git("ls-files", "-s", "-z").split(b"\0"):
        if entry:
            meta, name = entry.split(b"\t", 1)
            path = Path(name.decode())
            if path.name != ".env.example" and PRIVATE_FILE.fullmatch(path.name):
                print("Private file in index", path)
                findings += 1
            if not meta.startswith(b"160000"):
                objects[meta.split()[1]] = "index " + name.decode(errors="replace")
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        for oid, label in objects.items():
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            _, kind, size = proc.stdout.readline().split()
            data = proc.stdout.read(int(size))
            if proc.stdout.read(1) != b"\n":
                raise RuntimeError("Incomplete Git object")
            if kind != b"tree":
                inspect(data, label)
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Git check failed")
    if not args.staged:
        for entry in git("ls-files", "-co", "--exclude-standard", "-z").split(b"\0"):
            if entry:
                p = Path(entry.decode())
                if p.is_file() and not p.is_symlink():
                    inspect(p.read_bytes(), str(p))
    print(f"Checked {checked} items. Findings: {findings}")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
