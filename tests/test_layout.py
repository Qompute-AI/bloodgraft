from __future__ import annotations

from crossmatch.bloodtransplant.layout import layout_check_source
from crossmatch.bloodtyping import scan_file


def test_only_structs_in_blood_header_are_checked(tmp_path, fixtures):
    """Regression: Blood's header only defines structs that an export reaches. Asserting
    every scanned struct rejected every build of files with structs only blocked code uses."""
    rep = scan_file(fixtures / "c" / "mem.c")
    header = tmp_path / "port.h"
    header.write_text(
        "typedef struct port_Point {\n    int32_t x;\n    int32_t y;\n} port_Point;\n"
    )
    text = layout_check_source(rep, header)
    assert "sizeof(port_Point)" in text
    assert "port_BoxT" not in text
    assert "port_Globals" not in text
