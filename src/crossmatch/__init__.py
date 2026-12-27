"""Crossmatch: verified C-to-Blood porting.

Three namespaces, named for the stages of a transfusion:

* `crossmatch.bloodtyping`     reads C and decides what can be ported (blood *typing*).
* `crossmatch.bloodgraft`      writes the Blood side, by rule or by a model (the *graft*).
* `crossmatch.bloodtransplant` proves the graft takes against a sanitized C oracle, then
                               routes callers to it (the *transplant*).
"""

__version__ = "0.1.0"
