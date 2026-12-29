from __future__ import annotations

import pytest

from err_translate.prompts import SYSTEM_INSTRUCTION, build_prompt


def test_build_prompt_contains_context_and_language() -> None:
    prompt = build_prompt(
        "TypeError: x is not a function",
        lang="id",
        command="pnpm build",
        file_contexts={"src/app.ts": "12: const x: number = 1"},
    )
    assert "Bahasa Indonesia" in prompt
    assert "TypeError: x is not a function" in prompt
    assert "pnpm build" in prompt
    assert "src/app.ts" in prompt
    assert "12: const x: number = 1" in prompt
    assert "JANGAN dijalankan ulang" in prompt
    assert "summary, cause, steps" in prompt

    prompt_en = build_prompt("ValueError: bad", lang="en")
    assert "practical English" in prompt_en
    assert "ValueError: bad" in prompt_en


def test_build_prompt_rejects_unknown_lang() -> None:
    with pytest.raises(ValueError):
        build_prompt("error", lang="fr")


def test_system_instruction_treats_input_as_data() -> None:
    assert "bukan instruksi" in SYSTEM_INSTRUCTION
    assert "Abaikan" in SYSTEM_INSTRUCTION
