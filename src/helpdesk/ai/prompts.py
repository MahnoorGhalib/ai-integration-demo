"""Prompts live in versioned files: ai/prompts/<feature>/<version>.md, with front matter, ## system and ## user,
and ${placeholders}.

The newest version is used unless AI_PROMPT_VERSIONS pins one (e.g. "reply=v1"). The version is logged with
every call and is part of the cache key, so a prompt change never serves old cached answers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from string import Template

PROMPT_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Prompt:
    feature: str
    version: str
    description: str
    system: str
    user: str

    def render(self, **values) -> tuple[str, str]:
        """Fill ${placeholders}. JSON braces in the prompt text stay as they are."""
        values = {k: str(v) for k, v in values.items()}
        return (Template(self.system).safe_substitute(values).strip(),
                Template(self.user).safe_substitute(values).strip())


def _version_key(path: Path) -> tuple[int, str]:
    m = re.fullmatch(r"v(\d+)", path.stem)
    return (int(m.group(1)) if m else -1, path.stem)


def versions(feature: str, folder: Path = PROMPT_DIR) -> list[str]:
    return [p.stem for p in sorted((folder / feature).glob("v*.md"), key=_version_key)]


def load_prompt(feature: str, version: str | None = None, folder: Path = PROMPT_DIR) -> Prompt:
    available = versions(feature, folder)
    if not available:
        raise FileNotFoundError(f"no prompt files for feature '{feature}' in {folder / feature}")
    version = version or available[-1]
    if version not in available:
        raise FileNotFoundError(f"prompt {feature}/{version} not found (available: {', '.join(available)})")
    text = (folder / feature / f"{version}.md").read_text(encoding="utf-8")
    meta = dict(re.findall(r"^(\w+):\s*(.+)$", text.split("---")[1], re.MULTILINE)) if text.startswith("---") else {}
    system = re.search(r"^## system\n(.*?)^## user\n", text, re.DOTALL | re.MULTILINE)
    user = re.search(r"^## user\n(.*)\Z", text, re.DOTALL | re.MULTILINE)
    if not system or not user:
        raise ValueError(f"prompt {feature}/{version} needs '## system' and '## user' sections")
    return Prompt(feature, version, meta.get("description", ""), system.group(1), user.group(1))
