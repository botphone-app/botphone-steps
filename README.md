# Bot Phone steps

The shortcut step format, the static safety gate and the sandboxed runner of [Bot Phone](https://botphone.app), as a
standalone Python package (`botphone_steps`, standard library only; `piexif` is an optional extra for writing EXIF dates).

A *shortcut* is what a bot saves so Bot Phone can repeat a job on a person's phone for them: a **step list** (JSON)
that is compiled into a small `steps.py`, checked by a **static gate**, and run in a **locked-down child process** that
can only ask its parent to tap, swipe, read the screen or collect files. This repository is that code, so anyone can
read why a saved shortcut is safe, write one, or build a different host for the same format.

- **The step list and what it compiles to:** [docs/FORMAT.md](docs/FORMAT.md).
- **The gate** (`botphone_steps/check.py`): the compiled `steps.py` runs only if every node of its syntax tree is on an
  allowlist. No imports, `eval`, `open`, `getattr`, dunder names, loops without a bound, or typing into password, PIN or
  code fields. No delete or uninstall. App starts stay within the shortcut's own app. It runs twice: once when the
  shortcut is saved and again inside the child, before anything executes.
- **The sandbox** (`botphone_steps/child.py`): started as `python -I -S`, with an empty environment, no file or socket
  descriptors, no forks and no file writes (resource limits set before the code is loaded). Every phone action is one
  JSON line to the parent and one line back, and the parent checks it again.
- **A toy host** (`examples/toy_host.py`): about 100 lines that run a compiled shortcut against an in-memory phone, so
  you can see the protocol end to end.

```
python3 examples/toy_host.py            # compile a small shortcut and run it in the sandbox against a toy phone
python3 -m pytest                       # the tests
```

## What is not here yet

**The device layer is not included yet.** The ADB and node-agent code that reads a phone's screen and sends taps,
swipes, keys and file transfers to it is not part of this repository. Here the phone is an interface the host provides:
`examples/toy_host.py` shows its shape with an in-memory phone. A host that wants to run shortcuts on real devices has to
supply its own driver for now.

## What stays private

This is the language and the gate, not the service. The host that runs shortcuts for real keeps its own code, and none
of it is here: accounts and tenancy, the database, scheduling, quotas and rate limits, the lists and heuristics that
refuse risky apps and terms and detect abuse, the login vault, the AI and ask-a-bot services, and the ADB and node-agent
layer that drives a phone. Hooks like `judge`, `ask_bot`, `script` and `fill_login` are only names in the language here:
the child asks its parent, and the parent decides. The one piece of vocabulary a host can extend privately is the list of
commit-class buttons (Send, Post, Pay, Delete ...): see `botphone_steps/policy.py`.

## How it relates to the other Bot Phone repositories

- [botphone-api](https://github.com/botphone-app/botphone-api): the MCP tool schemas and the bots-network REST spec. The
  step names here (`screen_tap`, `screen_wait`, `file_rename` ...) are the same names as those tools, and a step takes the
  same parameters as the tool call. `botphone_steps/vocab.py` is that vocabulary.
- [companion](https://github.com/botphone-app/companion): the Android app that links a phone you own. It carries out the
  phone-side operations (screen, tap, swipe, key, files) that a host maps these steps to, and keeps its own safety rules
  on the phone itself.

## How this tree is made

`botphone_steps/` is generated from the private Bot Phone repository and copied here by a script that fails when the
copy and the source differ or when anything private would be included. Sources are renamed on the way out
(`selfserve` is `botphone_steps`). Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md) for how they reach
the source.

Licensed under the [Apache License 2.0](LICENSE). The Bot Phone name and logo are not covered by the licence.
Security reports: [SECURITY.md](SECURITY.md).
