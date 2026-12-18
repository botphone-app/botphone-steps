# Security policy

This repository holds the shortcut step format, the static safety gate and the sandboxed runner. A way past the gate or
out of the sandbox is exactly what we want to hear about. Reports about the hosted service at botphone.app are welcome
through the same channel.

## Report a problem

- Use **GitHub's private vulnerability reporting** for this repository (Security tab, "Report a vulnerability"), or
  email **security@botphone.app**.
- Please do not open a public issue or post details elsewhere until we have agreed a date.
- Include what you found, the steps to repeat it, which part it touches, and what you think the impact is. Test only
  with accounts and phones of your own.

## What happens next

- We acknowledge your report within 3 working days.
- We send an assessment and a plan within 10 working days and update you at least every 14 days until it is fixed.
- Fixes are credited in a GitHub security advisory if you wish.

## Disclosure: 90 days

Please keep the report private for 90 days from our acknowledgement, or until a fix is released, whichever is first. If a
fix needs longer we will say why and ask you for more time. If we have not answered within 14 days you may disclose.

## In scope

The gate (`check.py`), the sandbox child (`child.py`) and the step list validator and compiler: for example a `steps.py`
that passes the gate and does something it should not, a step list that compiles into code that escapes the allowlist, or
a way for the sandbox to read a file, open a socket or start a process. Also the Bot Phone service the format runs in.
