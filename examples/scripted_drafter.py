#!/usr/bin/env python3
"""A scripted stand-in for a model, for `crossmatch loop --command`.

It is NOT a model. It shows the drafter protocol: a JSON object with `function` and chat
`messages` arrives on stdin, and the reply (any text with a ```blood block) goes to stdout.
For `gcd` it first answers with a deliberate bug, then fixes it once the loop's feedback
(the oracle's counterexample) appears in the conversation, exactly as a model would have to.

Replace this with a real model: point `crossmatch loop --model-url` at llama-server,
llama.blood or any OpenAI-compatible server, or wrap your own runtime in a command.
"""

import json
import sys

WRONG = """let x = a
let y = b
while y > 1u32 {
    let t = x % y
    x = y
    y = t
}
x"""

RIGHT = """let x = a
let y = b
while y != 0u32 {
    let t = x % y
    x = y
    y = t
}
x"""

req = json.load(sys.stdin)
user = req["messages"][-1]["content"]
if req["function"] != "gcd":
    sys.exit(1)  # no proposal for anything else
answer = RIGHT if "Smallest failing input" in user else WRONG
print(f"```blood\n{answer}\n```")
