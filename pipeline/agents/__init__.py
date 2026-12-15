from pathlib import Path

PROMPT_DIR = Path(__file__).resolve().parent.parent.parent / "prompts" / "agents"


def load_prompt(role):
    return (PROMPT_DIR / f"{role}.md").read_text(encoding="utf-8")
