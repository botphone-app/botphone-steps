# The shortcut format

This page describes what a bot submits, what it compiles to, and what a host has to provide. The validator
(`botphone_steps/steplist.py`, `validate`) is the authority: it lists every problem with a list in one error, so the
quickest way to learn the format is to run a list through it.

## 1. A step list

A step list is one JSON object:

```json
{
  "app": "com.example.toyapp",
  "launch": "com.example.toyapp/com.example.toyapp.ui.MainActivity",
  "first_screen": "MainActivity",
  "goal": "Open the album named Holiday",
  "intent": {"goal": "...", "success": "...", "steps": ["..."]},
  "inputs": {"album": {"type": "text"}, "day": {"type": "date", "format": "D MMM YYYY", "default": "today"}},
  "on_unexpected": {"dismiss": [{"id": "btn_not_now"}]},
  "steps": [
    {"do": "start", "intent": "open the app from Home"},
    {"do": "screen_wait", "screen": "MainActivity", "intent": "wait for the home screen"},
    {"do": "screen_tap", "target": {"id": "tab_albums", "text": "Albums"}, "intent": "open the Albums tab"}
  ],
  "success": {"end_screen": "AlbumActivity"}
}
```

- `app` is an Android package name and `launch` the component that starts it; the list may only start its own app.
- The list must begin with a `start` step, end with a success check (`success`: `end_screen`, and for lists that collect
  files `files` or `files_equal`), and every step carries an `intent` (one plain sentence of why).
- `inputs` are per-run values (`text`, `date` or `number`). A step refers to one by name (`text_input`, `input`); the
  value itself never appears in the compiled code. Names that the run itself uses (`since`, `max_items`, `dry_run`, ...)
  are reserved.
- `on_unexpected` says what to do when something else is in front: dismiss a known popup, or leave Android's own
  permission dialogs alone (they are answered by the host, never with Allow).

## 2. Steps

A step is `{"do": <name>, ...parameters}`. Phone steps use the same names and parameters as the connector's MCP tools
(see [botphone-api](https://github.com/botphone-app/botphone-api)); `botphone_steps/vocab.py` holds the table.

| Step | Parameters (see `vocab.STEP_PARAMS`) |
|---|---|
| `screen_wait` | `screen`, or `target {id, text}`, `any`, `timeout_s`, `s`, `dismiss`, `as` |
| `screen_tap` | `target {id, text, label, text_input, nth, in, x, y, item}`, `count`, `hold_ms`, `raw` |
| `screen_swipe` | `from`, `to`, `ms`, `hold_ms` |
| `screen_scroll` | `until {id, text}`, `contains`, `max_swipes`, `direction`, `in` |
| `screen_type` | `input` (a declared input) and `target {id}` |
| `screen_read` | `target`, `as`, `read` (`text`), `pattern`, `date`, `in`, `optional` |
| `device_press` | `button` (back, enter, tab, delete, search, ...; never power) |
| `file_rename`, `file_set_date` | name and date files that a `pull` collected |
| `fill_login` | `login` (a label of a saved login; the host fills it, the value never enters the code) |

Flow steps have no phone tool of their own: `start`, `for_each` (rows of a list, dated rows, or the pages of a viewer),
`repeat` (bounded), `if_screen` (`then` / `else`), `pull` (collect the files that appeared during the run), and the
hooks a host may implement: `judge` (an AI picks one of the allowed answers), `ask_bot` (a bounded question to the
account's own bot), `script` (a short script step in a host-provided sandbox). A host that does not implement a hook
refuses lists that use it.

Every step may also carry `on_fail`, `note`, `side_effect`, `if_input` and `expect_text_input`. A step that sends, posts,
pays or deletes (marked `side_effect: true`, or a tap on a commit-class button, `sidefx.py`) is skipped in draft checks
unless the check was asked to allow side effects. Raw taps and swipes by coordinates stay available and are flagged for
the person.

## 3. What it compiles to

`convert.convert_steps(list, name)` returns:

- `shortcut.json` (`task`): name, package, limits (`max_runtime_min`, one run per phone), expected outputs;
- `screens.json` (`screens`): screen names to activity names, and every resource id, text and folder the code uses;
- `steps.py`: a plain Python file, one `from botphone_task import ...` line and a `def run(ctx):` that calls helpers
  such as `start_app`, `wait_focus`, `tap_id`, `next_item`, `pull_new`;
- a plain-language plan that a person approves before the shortcut can run.

Screen names, ids and texts live in `screens.json`, not in the code, so what the code can touch is a short, reviewable
list.

## 4. The gate

`check.check_steps(code, screens, task)` returns `{"ok": bool, "problems": [...]}`. The module docstring of
`botphone_steps/check.py` is the specification of what is allowed. In short: only the helpers, `ctx.phone.<driver call>`,
`ctx.check/warn/count` and a few pure builtins may be called; no imports, loops without a bound, `try`, `with`,
`lambda`, f-strings, comprehensions or names starting with an underscore; no delete or uninstall words; no typing into
fields whose id looks like a password, PIN, code or secret; keys only from a short list; app starts only inside the
shortcut's own package; files only from the folders the list declares; a size and node limit.

## 5. The sandbox protocol

`child.py` is started by the host as `python -I -S botphone_steps/child.py` with an empty environment. It reads one JSON
line, `{"code", "S", "T", "cpu_s", "inputs", "start", "kept"}`, locks itself down, runs the gate again, then executes
`run(ctx)`. Each phone action is one line out, `{"call": name, "args": [...]}`, and one line back, `{"ok": value}` or
`{"error": text, "stop": bool}`. When the run ends it prints `{"end": "ok" | "stuck" | "refused" | "refused_call" |
"error", ...}`. The calls are listed in `child.py` (`_Phone`, `_Ctx`): `nodes`, `focus`, `tap`, `swipe`, `back`, `key`,
`start`, `stop`, `files`, `pull`, `sleep`, `step`, `check`, `warn`, `count`, `time_left` and a few more.
`examples/toy_host.py` implements enough of them to run a small shortcut.

A real host checks every call again: the call is on its allowlist, the arguments are sane, the package and folders are the
shortcut's own, the person has not taken over, the time and cancel state allow it, and the field is not a password field.
Nothing the child says is trusted.
