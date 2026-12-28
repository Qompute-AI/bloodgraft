from __future__ import annotations

import re

from crossmatch.bloodgraft import PRIMER


def test_primer_has_no_garbled_lines():
    """Regression: a shell heredoc once duplicated a fragment inside a primer line, and the
    garbled line reached every prompt and corpus record."""
    for line in PRIMER.splitlines():
        words = line.split()
        grams = [" ".join(words[i:i + 4]) for i in range(len(words) - 3)]
        assert all(grams.count(g) < 3 for g in grams), line


def test_primer_states_every_shape_rule():
    for needle in ("`q[0u64]`", "never NULL", "INCLUDES the terminating", "mut g: Globals",
                   "io_put_i64", "assign without `let`"):
        assert needle in PRIMER, needle
    assert not re.search(r"(\b\w+\b)( \1){3,}", PRIMER)
