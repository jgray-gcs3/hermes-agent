"""Cross-pass child cache for the skill-tree signature walk (#156339).

The walk's per-directory child listings are cached across passes and reused
only while the directory's own stamp (mtime_ns, ctime_ns, dev, ino) and its
SKILL.md stamp are unchanged. These tests pin the two halves of that bargain:
a warm pass emits exactly the signature a cache-cleared walk computes, across
every change class the signature keys on; and a warm pass over an unchanged
tree performs no directory listings at all.
"""

import os

import pytest

from tools import skills_tool as st


def _mk_skill(root, rel, body="---\nname: x\n---\nbody\n"):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(body)
    return d


@pytest.fixture()
def tree(tmp_path):
    root = tmp_path / "skills"
    for cat in ("cat1", "cat2"):
        for i in range(3):
            _mk_skill(root, f"{cat}/skill{i}")
    return root


def _sig(root):
    entries = []
    st._dir_tree_signature(str(root), entries)
    return tuple(entries)


def _sig_fresh(root):
    st._DIR_CHILD_CACHE.clear()
    return _sig(root)


def test_warm_cache_matches_fresh_walk(tree):
    assert _sig(tree) == _sig_fresh(tree)
    assert _sig(tree) == _sig_fresh(tree)


def test_warm_pass_does_not_rescandir(tree, monkeypatch):
    _sig_fresh(tree)
    calls = []
    real_scandir = os.scandir

    def counting(path, *args, **kwargs):
        calls.append(str(path))
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", counting)
    _sig(tree)
    assert calls == []


def test_ttl_expiry_forces_rewalk(tree, monkeypatch):
    monkeypatch.setattr(st, "_DIR_CHILD_CACHE_TTL_SECONDS", -1.0)
    _sig_fresh(tree)  # entries are born already expired at this TTL
    calls = []
    real_scandir = os.scandir

    def counting(path, *args, **kwargs):
        calls.append(str(path))
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", counting)
    _sig(tree)
    assert calls != []


def test_clear_skills_cache_drops_child_cache(tree):
    _sig(tree)
    assert st._DIR_CHILD_CACHE
    st.clear_skills_cache()
    assert not st._DIR_CHILD_CACHE


def _assert_mutation(tree, before, label):
    cached = _sig(tree)
    fresh = _sig_fresh(tree)
    assert cached == fresh, f"{label}: warm-cache signature differs from a fresh walk"
    return cached


def test_nested_install_seen(tree):
    before = _sig(tree)
    _mk_skill(tree, "cat1/deep/new-skill")
    after = _assert_mutation(tree, before, "nested install")
    assert after != before


def test_in_place_skill_edit_seen(tree):
    before = _sig(tree)
    target = tree / "cat1" / "skill0" / "SKILL.md"
    target.write_text(target.read_text() + "extra line\n")
    after = _assert_mutation(tree, before, "in-place edit")
    assert after != before


def test_same_size_mtime_restored_rewrite_seen(tree):
    before = _sig(tree)
    target = tree / "cat1" / "skill0" / "SKILL.md"
    data = target.read_bytes()
    stat = target.stat()
    target.write_bytes(b"X" * len(data))
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    after = _assert_mutation(tree, before, "same-size mtime-restored rewrite")
    assert after != before


def test_rename_seen(tree):
    before = _sig(tree)
    os.rename(tree / "cat2" / "skill1", tree / "cat2" / "skill1-renamed")
    after = _assert_mutation(tree, before, "rename")
    assert after != before


def test_skill_delete_seen(tree):
    before = _sig(tree)
    os.remove(tree / "cat2" / "skill2" / "SKILL.md")
    after = _assert_mutation(tree, before, "SKILL.md delete")
    assert after != before


def test_skill_created_in_plain_dir_seen(tree):
    before = _sig(tree)
    (tree / "cat1" / "SKILL.md").write_text("---\nname: cat-level\n---\n")
    after = _assert_mutation(tree, before, "SKILL.md created in category dir")
    assert after != before


def test_non_skill_churn_keeps_signature(tree):
    before = _sig(tree)
    (tree / "cat1" / "skill0" / "notes.txt").write_text("churn\n")
    after = _assert_mutation(tree, before, "non-skill churn")
    assert after == before
