<h1 align="center">review</h1>

<p align="center">
  Walk a git branch in <a href="https://helix-editor.com">helix</a>, one change at a time.<br>
  Claude puts the changes in a sensible order and explains each one.
</p>

<p align="center">
  <a href="https://github.com/chladas0/review/actions/workflows/test.yml"><img src="https://github.com/chladas0/review/actions/workflows/test.yml/badge.svg" alt="tests"></a>
  <img src="https://img.shields.io/badge/macOS%20%7C%20Linux-informational" alt="macOS and Linux">
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+">
</p>

<p align="center"><img src="docs/demo.gif" alt="review walking through a discount-codes branch" width="900"></p>

<table>
  <tr>
    <td><img src="docs/overview.png" alt="sections and the current change"></td>
    <td><img src="docs/note.png" alt="a note, a fix and Claude's answer about a selected line"></td>
  </tr>
  <tr>
    <td align="center">Claude groups the changes and says why each one is there</td>
    <td align="center">Notes, fixes and questions stay with the line</td>
  </tr>
</table>

## Install

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/) (`brew install uv` on a Mac).

```sh
uv tool install git+https://github.com/chladas0/review
review setup
```

`review setup` checks git, tmux, helix and the `claude` CLI. On a Mac with Homebrew it offers to install what is missing. Claude is optional: without it the review uses file order and has no explanations.

## Use

```sh
cd your-repo
git switch your-branch
review start
```

The review covers everything since the branch left `origin/HEAD`, uncommitted changes included. Other ways to start:

| command | reviews |
|---|---|
| `review start` | this branch against `origin/HEAD` (or `origin/main`, `origin/master`) |
| `review start main` | this branch against `main` |
| `review start v1.2 v1.3` | the change between two refs |
| `review pr 123` | a GitHub pull request, without a checkout (needs `gh`) |
| `review start --fresh` | this branch, and forgets the saved progress |

To stop, quit helix (`:q`) or run `review end`. `review start` continues where you stopped. `review list` shows the saved reviews and `review forget` deletes one.

## Keys

In helix, the review keys are under `space r`:

| key | does |
|---|---|
| `space r d` | marks the change done and goes to the next one |
| `space r D` | marks the whole section done |
| `space r n` / `p` | next / previous open change |
| `space r u` | marks the change not done |
| `space r .` | shows the change under the cursor |
| `space r e` | Claude explains the selected code |
| `space r E` | asks Claude a question about the selection |
| `space r m` | adds a note to the selection |
| `space r M` | removes the last note of the change |
| `space r j` / `k` | scrolls the review pane |
| `space r l` | lists all changes |
| `space r c` | opens the Claude window, to talk about the change |
| `space r ?` | shows all keys in the review pane |

The review pane has its own keys. Click it, or use `alt-2`, then `d`, `D`, `n`, `p` and `u` work as above, `j` / `k` scroll, a click on a change opens it and `q` goes back to the code. `F1` / `F3` switch between the code and the Claude window (also `alt-1` / `alt-3`). On a Mac, `alt` keys need "Option as Meta" in the terminal; `review setup` tells you where to turn it on.

review runs helix with your own `~/.config/helix/config.toml` plus these keys, and does not change your file. `review keys` prints them if you want them in helix outside a review.

## Notes and fixes

`space r m` adds a note to the selected lines. You can also edit the code while you review: the edits stay when you close the review and come back when you continue it.

| command | does |
|---|---|
| `review notes` | prints the notes and edits as markdown, for a merge request or a chat |
| `review apply` | puts the edits into your checkout |
| `review submit` | for `review pr`: posts the notes as line comments and the edits as suggestions; `--approve` or `--request-changes` to decide too |

## Config

`~/.config/review/config.toml`. Every key is optional:

```toml
language = "English"   # language of Claude's notes and explanations
model = "sonnet"       # model for `claude --model`
claude = true          # false: file order and no explanations
helix_theme = ""       # empty: your helix theme, or ayu_dark if you have none
pane_width = 0         # columns of the review pane; 0: what the code leaves, 52 to 100

[colors]               # review pane colors, "#rrggbb"
acc = "#e6b450"
```

The `REVIEW_LANG` and `REVIEW_CLAUDE_MODEL` environment variables override the file.

## How it works

review adds a git worktree under `~/.cache/review/<repo>-<branch>/wt`. Its HEAD is the base of the change (new files are empty there) and its files are the reviewed version, so helix shows every change in the gutter. Ignored files such as `node_modules`, `.venv` and build output are symlinked from your checkout, so language servers work. For C and C++, `compile_commands.json` is rewritten for clangd. Your checkout and index are never touched. Progress and notes are in `state.json` next to the worktree, your edits in `fixes.patch`.
