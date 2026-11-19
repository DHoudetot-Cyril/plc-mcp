"""Extrait un transcript propre d'une session `claude -p --output-format stream-json`.

On ne garde que la question, les appels aux outils MCP (avec leur résultat brut) et la réponse :
ni chemins locaux, ni identifiants de session, ni appels internes du client (ToolSearch).

    python scripts/extract_transcript.py q1.jsonl q2.jsonl q3.jsonl -o docs/demo/transcript.json
"""

import argparse
import json
from pathlib import Path

PREFIX = "mcp__automate__"


def extract(path: Path) -> dict:
    calls, answer, pending = [], [], {}
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["type"] == "assistant":
            for block in event["message"]["content"]:
                if block["type"] == "tool_use" and block["name"].startswith(PREFIX):
                    pending[block["id"]] = {"outil": block["name"][len(PREFIX) :], "arguments": block["input"]}
                elif block["type"] == "text":
                    answer.append(block["text"].strip())
        elif event["type"] == "user":
            for block in event["message"]["content"]:
                if isinstance(block, dict) and block.get("type") == "tool_result" and block["tool_use_id"] in pending:
                    content = block["content"]
                    text = content if isinstance(content, str) else "".join(c.get("text", "") for c in content)
                    call = pending.pop(block["tool_use_id"])
                    call["erreur"] = bool(block.get("is_error"))
                    try:
                        call["resultat"] = json.loads(text)
                    except json.JSONDecodeError:
                        call["resultat"] = text
                    calls.append(call)
    return {"appels": calls, "reponse": "\n".join(answer)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sessions", nargs="+", type=Path)
    parser.add_argument("--questions", nargs="+", required=True)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    turns = [{"question": q, **extract(p)} for q, p in zip(args.questions, args.sessions, strict=True)]
    args.output.write_text(json.dumps(turns, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(turns)} échanges écrits dans {args.output}")


if __name__ == "__main__":
    main()
