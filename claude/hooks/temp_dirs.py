"""Tells a trial run in a temporary directory, shared by session-notes.py,
git-ops-journal.py and report-git-ops.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: `claude -p` trials run in a temporary
directory to check real behavior wrote session notes and git journals into
~/.local/state, and later trials and `session-pickup` read the leftover notes,
which tainted their results.

Judged by the cwd the hook is given, not by an environment variable a trial
would have to remember to set. Records kept inside a temporary directory, as
under the HOME the tests replace, are written as usual.
"""
import os


def in_temp_dir(path: str) -> bool:
    """Whether path, with symlinks resolved, is /tmp, /var/tmp or $TMPDIR, or lies under one."""
    real = os.path.realpath(path)
    roots = (os.path.realpath(r) for r in ("/tmp", "/var/tmp", os.environ.get("TMPDIR", "")) if os.path.isabs(r))
    return any(os.path.commonpath([real, root]) == root for root in roots)


def is_temp_trial(cwd: object, records: str) -> bool:
    """Whether a hook given cwd must leave the records directory alone. A missing or malformed cwd is no trial."""
    return isinstance(cwd, str) and os.path.isabs(cwd) and in_temp_dir(cwd) and not in_temp_dir(records)
