# Security

## What Crossmatch runs

* **The C you give it.** The oracle compiles and executes the functions under test. It runs
  them with sanitizers, in forked children, under a macOS sandbox profile that denies
  network access and writes outside a temporary work directory. This contains accidents, not
  attackers. Run Crossmatch only on code you would run yourself.
* **Model output.** It is only ever written as a function body inside the port package. It
  runs only after the Blood compiler has accepted it, and only through the exported scalar
  function. Ports declare no capabilities, so the Blood compiler rejects I/O in them.

## Where source code goes

Prompts contain the C source being ported. The drafter refuses non-loopback model servers
unless `--allow-remote` is given, and `deploy/serve.sh` binds `127.0.0.1` unless
`ALLOW_REMOTE=1`.

## Reporting

Report vulnerabilities privately through GitHub's security advisories on this repository.
