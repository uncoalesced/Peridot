"""B5 (7): the GGUF's own chat template picks the turn format; gemma / phi / granite are written."""
from pathlib import Path

import pytest

from core_system.prompting import builder, constitution as c


@pytest.fixture
def header(monkeypatch):
    def set_(template, pre="x"):
        monkeypatch.setattr(c, "_read_gguf_metadata", lambda p: ("arch", pre))
        monkeypatch.setattr(c, "_gguf_chat_template", lambda p: template)
    return set_


@pytest.mark.parametrize("template,fmt", [
    ("{{'<|im_start|>' + role}}", "chatml"), ("<|start_header_id|>", "llama3"),
    ("<start_of_turn>user", "gemma"), ("<|start_of_role|>user", "granite"),
    ("<|user|>x<|end|><|assistant|>", "phi"), ("[INST]", "mistral"),
])
def test_header_template_names_the_format(header, template, fmt):
    header(template, pre="llama-bpe")  # the template wins over the vocab_pre table
    assert c.get_model_format(Path("m.gguf")) == fmt


def test_no_template_falls_back_to_vocab_pre_then_filename(header):
    header("", pre="tekken")
    assert c.get_model_format(Path("m.gguf")) == "mistral"
    header("", pre="unknown")
    assert c.get_model_format(Path("Llama-x.gguf")) == "llama3"


def test_think_in_template_means_thinking(header):
    header("<|im_start|>{% if enable_thinking %}<think>{% endif %}", pre="qwen4")
    assert c.model_supports_thinking(Path("Qwen4.gguf"))
    header("<|im_start|>", pre="qwen2")
    assert not c.model_supports_thinking(Path("Qwen2.gguf"))


@pytest.mark.parametrize("fmt,user,assistant", [
    ("gemma", "<start_of_turn>user\nhi<end_of_turn>\n", "<start_of_turn>model\nyo<end_of_turn>\n"),
    ("phi", "<|user|>hi<|end|>", "<|assistant|>yo<|end|>"),
    ("granite", "<|start_of_role|>user<|end_of_role|>hi<|end_of_text|>\n",
     "<|start_of_role|>assistant<|end_of_role|>yo<|end_of_text|>\n"),
])
def test_new_formats_build_turns(fmt, user, assistant):
    t = c.get_chat_template(fmt)
    out = builder.build_full_context("", [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}],
                                     "now?", fmt)
    assert out.startswith(t["sys_start"]) and user + assistant in out
    assert out.endswith(t["user_start"] + "now?" + t["assistant_start"])
    assert "<|im_start|>" not in out and t["stop_tokens"]
