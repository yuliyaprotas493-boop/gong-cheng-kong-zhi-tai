"""Run from the producer's Git checkout. Export pinned commits without changing its refs."""
from pathlib import Path
import subprocess
import tempfile
import sys

OLD = {
    "c-stage/c2-intent": "b846e31", "c-stage/c4-institutes": "b4a72cd",
    "c-stage/c8-journeys": "9e35145", "c-stage/c1c5-graph": "3c04bde",
    "c-stage/c3c7-comparison": "738a9c8", "field/01-intent": "3d71ff1",
    "field/02-usability": "31d2028", "field/03-recovery": "c847aff",
    "field/04-delivery": "353a735",
}
NEW = dict(zip(("field/05", "field/06", "field/07", "field/08", "field/09", "field/10"),
               ("5e4de4c", "4172cd1", "3e7af02", "f39b6a2", "fa02d08", "2a04437")))


def pack(repo, output, entries, bases):
    def git(*args, cwd=repo):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=cwd, text=True).strip()

    def commit(pin):
        oid = git("rev-parse", "--verify", pin + "^{commit}")
        if not oid.startswith(pin):
            raise ValueError(pin)
        return oid

    if not entries:
        raise ValueError("empty delivery")
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        git("init", "-q", "--bare", str(temp))
        objects = Path(git("rev-parse", "--path-format=absolute", "--git-path", "objects"))
        (temp/"objects/info/alternates").write_text(str(objects)+"\n")
        refs, exclude = [], set()
        for name, pin in entries.items():
            head, base = commit(pin), commit(bases[name])
            git("merge-base", "--is-ancestor", base, head)
            ref = "refs/heads/" + name
            git("update-ref", ref, head, cwd=temp)
            refs.append(ref)
            exclude.add("^" + base)
        git("bundle", "create", "delivery.bundle", *refs, *sorted(exclude), cwd=temp)
        bundle = temp/"delivery.bundle"
        git("bundle", "verify", str(bundle))
        if len(git("bundle", "list-heads", str(bundle)).splitlines()) != len(refs):
            raise ValueError("incomplete delivery")
        with output.open("xb") as stream:
            stream.write(bundle.read_bytes())


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--six"]):
        sys.exit("python3 pack_field_delivery.py [--six]")
    entries = NEW if sys.argv[1:] else {**OLD, **NEW}
    bases = {k: "414c077" if k in NEW else "a568762" if k.startswith("c-stage/") else "b48e37d"
             for k in entries}
    output = Path.cwd()/f"field-{len(entries)}.bundle"
    pack(Path.cwd(), output, entries, bases)
    print(output)
