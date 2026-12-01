"""rl start --title writes the title into the configuration only as a change of that one entry (review point 5): the whole
value of an existing title goes (a folded or block one lasts several lines), a new one goes before a document end marker,
and what cannot be done safely is left undone and said, so that a valid configuration is never made unreadable."""

from __future__ import annotations

import pytest
import yaml

from smooth_research import research
from smooth_research.project import CONFIG_NAME

BASE = """# the models, as rl init wrote them
models:
  tree: [claude]
compute:
  default: queue
  resources:
    queue: {kind: remote, connect: local, jobs: "mcp:pbs", workspace: /ws}
"""


def write(tmp_path, text: str):
    (tmp_path / CONFIG_NAME).write_text(text, encoding="utf-8")
    return tmp_path


def read(tmp_path) -> tuple[str, dict]:
    text = (tmp_path / CONFIG_NAME).read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


@pytest.mark.parametrize("value", [
    "title: old title\n",
    "title: >-\n  Pilot study\n  phase one\n",
    "title: |\n  Pilot study\n  phase one\n\n",
    'title: "a quoted\n  continuation"\n',
    "title:\n  - not\n  - a string\n"])
def test_an_existing_title_is_replaced_whole_whatever_lines_it_has(tmp_path, value):
    before = yaml.safe_load(BASE)
    write(tmp_path, value + BASE)
    assert research.set_title(tmp_path, "Final title") is None
    text, now = read(tmp_path)
    assert now == {**before, "title": "Final title"}  # the queue resource and the rest are what they were
    assert "# the models, as rl init wrote them" in text and text.count("title:") == 1


def test_a_title_is_added_before_a_document_end_marker_or_at_the_end(tmp_path):
    before = yaml.safe_load(BASE)
    write(tmp_path, BASE + "...\n")
    assert research.set_title(tmp_path, "Final title") is None
    text, now = read(tmp_path)
    assert now == {**before, "title": "Final title"} and text.rstrip().endswith("...")
    write(tmp_path, BASE.rstrip("\n"))  # no newline at the end
    assert research.set_title(tmp_path, "T: with a colon and a \"quote\"") is None
    assert read(tmp_path)[1] == {**before, "title": 'T: with a colon and a "quote"'}
    (tmp_path / CONFIG_NAME).unlink()  # no file yet: one is made
    assert research.set_title(tmp_path, "First") is None and read(tmp_path)[1] == {"title": "First"}


def test_a_configuration_that_cannot_be_read_or_changed_safely_is_left_as_it_is_and_the_title_is_said_not_set(tmp_path):
    broken = "models: [unclosed\ncompute: {a: 1\n"
    write(tmp_path, broken)
    warning = research.set_title(tmp_path, "Final title")
    assert warning and "was not set" in warning and "by hand" in warning
    assert (tmp_path / CONFIG_NAME).read_text() == broken
    write(tmp_path, "- a\n- list\n")
    assert "not a mapping" in (research.set_title(tmp_path, "x") or "")
    assert (tmp_path / CONFIG_NAME).read_text() == "- a\n- list\n"
