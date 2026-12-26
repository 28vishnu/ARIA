"""Data-driven snippet library + project scaffolds (render-free safe: text/zip only, nothing is executed)."""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGS = ("python", "java", "javascript", "typescript", "c", "cpp", "kotlin", "sql")
_ALIAS = {"js": "javascript", "ts": "typescript", "c++": "cpp", "py": "python", "kt": "kotlin", "node": "javascript"}
_STOP = set("a an the in on to for of with how do i can you me show give write example code snippet create make".split())


def load_all() -> list[dict]:
    out = []
    for p in sorted((ROOT / "data" / "snippets").glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        out += [dict(s, language=d["language"]) for s in d["snippets"]]
    return out


def find(query: str) -> dict | None:
    q = query.lower()
    lang = next((v for k, v in {**_ALIAS, **{l: l for l in LANGS}}.items() if re.search(rf"(?<![\w+]){re.escape(k)}(?![\w+])", q)), "")
    words = {w for w in re.findall(r"[a-z0-9]+", q) if w not in _STOP and w != lang}
    best, score = None, 0
    for s in load_all():
        if lang and s["language"] != lang:
            continue
        tags = set(re.findall(r"[a-z0-9]+", f"{s['title']} {s['tags']}".lower()))
        sc = len(words & tags)
        if sc > score:
            best, score = s, sc
    return best if score else None


def render(s: dict) -> str:
    return f"{s['title']} ({s['language']}):\n\n```{s['language']}\n{s['code']}```\n(Original example, CC0. Review before use.)"


TEMPLATES = {
    "python-cli": {"main.py": 'import argparse\n\n\ndef main() -> None:\n    parser = argparse.ArgumentParser(description="{name}")\n    parser.add_argument("--name", default="world")\n    print(f"Hello, {{parser.parse_args().name}}!")\n\n\nif __name__ == "__main__":\n    main()\n',
                   "test_main.py": 'import main\n\n\ndef test_import():\n    assert callable(main.main)\n', "requirements.txt": "pytest\n",
                   "README.md": "# {name}\n\nRun: `python main.py --name Asha`\nTest: `pytest`\n"},
    "python-fastapi": {"app/main.py": 'from fastapi import FastAPI\n\napp = FastAPI(title="{name}")\n\n\n@app.get("/health")\nasync def health():\n    return {{"status": "ok"}}\n',
                       "requirements.txt": "fastapi\nuvicorn\n", "README.md": "# {name}\n\nRun: `uvicorn app.main:app --reload`\n"},
    "node-express": {"index.js": 'import express from "express";\n\nconst app = express();\napp.get("/health", (_req, res) => res.json({{ status: "ok" }}));\napp.listen(process.env.PORT || 3000);\n',
                     "package.json": '{{\n  "name": "{name}",\n  "type": "module",\n  "scripts": {{ "start": "node index.js" }},\n  "dependencies": {{ "express": "^4.19.0" }}\n}}\n',
                     "README.md": "# {name}\n\nRun: `npm install && npm start`\n"},
    "java-maven": {"pom.xml": '<project xmlns="http://maven.apache.org/POM/4.0.0">\n  <modelVersion>4.0.0</modelVersion>\n  <groupId>app</groupId>\n  <artifactId>{name}</artifactId>\n  <version>1.0.0</version>\n  <properties><maven.compiler.release>17</maven.compiler.release></properties>\n</project>\n',
                   "src/main/java/app/Main.java": 'package app;\n\npublic class Main {{\n    public static void main(String[] args) {{\n        System.out.println("Hello from {name}");\n    }}\n}}\n'},
    "c-make": {"main.c": '#include <stdio.h>\n\nint main(void) {{\n    puts("Hello from {name}");\n    return 0;\n}}\n', "Makefile": "CC=gcc\nCFLAGS=-Wall -Wextra -g\n\nmain: main.c\n\t$(CC) $(CFLAGS) -o main main.c\n"},
}


def scaffold_zip(template: str, name: str) -> tuple[str, bytes] | None:
    if template not in TEMPLATES or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,40}", name or ""):
        return None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, body in TEMPLATES[template].items():
            z.writestr(f"{name}/{path}", body.replace("{name}", name).replace("{{", "{").replace("}}", "}") if "{{" in body or "{name}" in body else body)
    return f"{name}.zip", buf.getvalue()
