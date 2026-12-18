"""Self-serve saved tasks: step lists a bot submits -> draft tasks -> automatic gate.

Pure standard-library modules, no host imports, so the sandbox child can import the checker too:
  steplist.py a submitted step list -> shortcut.json, screens.json, steps.py and a plain-language plan
  lint.py     save-time lint and the hard gate on a step list
  convert.py  validate + lint + gate + compile a step list into a draft
  check.py    the static gate: AST allowlist, driver-call allowlist, password / delete rules, limits
  child.py    the sandbox process a checked steps.py runs in (restricted builtins, rlimits, no files, no network)
"""
