"""Bounded git command handler."""

from __future__ import annotations

from pathlib import Path

from toddler.tools.builtin.shell.analysis.handlers.context import (
    Handler,
    HandlerContext,
)
from toddler.tools.builtin.shell.analysis.models import Effect, Word
from toddler.tools.builtin.shell.analysis.rules import (
    GIT_MUTATING_SUBCOMMANDS,
    GIT_READ_SUBCOMMANDS,
    is_mutating_git_command,
)

__all__ = ["HANDLERS"]


def _handle_git(
    _base: str, words: list[Word], ctx: HandlerContext,
) -> Effect:
    effect = Effect()
    base = ctx.cwd
    git_dirs: list[Path] = []
    work_trees: list[Path] = []
    index = 0
    while index < len(words):
        word = words[index]
        if word.dynamic:
            effect.complete = False
            effect.reason = "dynamic git option"
            effect.mutating = True
            effect.mutating_known = True
            index += 1
            continue
        text = word.text
        if text == "-C":
            if index + 1 >= len(words) or words[index + 1].dynamic:
                effect.complete = False
                effect.reason = "dynamic git -C"
                index += 2
                continue
            candidate = ctx.resolve_text(
                words[index + 1].text, base=base,
            )
            if candidate is None:
                effect.complete = False
                effect.reason = "unresolvable git -C"
            else:
                base = candidate
            index += 2
            continue
        if text == "-c":
            index += 2
            continue
        if text == "--no-pager" or text in {
            "--bare", "--paginate", "-p", "--no-replace-objects",
            "--literal-pathspecs", "--glob-pathspecs",
            "--noglob-pathspecs", "--icase-pathspecs",
            "--no-optional-locks", "--version", "--help",
        }:
            index += 1
            continue
        if text.startswith("--git-dir="):
            path = ctx.resolve_text(text.split("=", 1)[1], base=base)
            if path is None:
                effect.complete = False
                effect.reason = "unresolvable git dir"
            else:
                git_dirs.append(path)
            index += 1
            continue
        if text == "--git-dir":
            if index + 1 < len(words) and not words[index + 1].dynamic:
                path = ctx.resolve_text(
                    words[index + 1].text, base=base,
                )
                if path is None:
                    effect.complete = False
                else:
                    git_dirs.append(path)
                index += 2
                continue
            effect.complete = False
            index += 1
            continue
        if text.startswith("--work-tree="):
            path = ctx.resolve_text(text.split("=", 1)[1], base=base)
            if path is None:
                effect.complete = False
                effect.reason = "unresolvable work tree"
            else:
                work_trees.append(path)
            index += 1
            continue
        if text == "--work-tree":
            if index + 1 < len(words) and not words[index + 1].dynamic:
                path = ctx.resolve_text(
                    words[index + 1].text, base=base,
                )
                if path is None:
                    effect.complete = False
                else:
                    work_trees.append(path)
                index += 2
                continue
            effect.complete = False
            index += 1
            continue
        if text.startswith("-"):
            effect.complete = False
            effect.reason = f"unknown git option {text}"
            index += 1
            continue
        break

    if index >= len(words):
        subcommand = ""
        rest: list[Word] = []
    else:
        subcommand_word = words[index]
        subcommand = subcommand_word.text
        rest = words[index + 1:]

    scope_paths: list[Path] = []
    if base is None:
        effect.complete = False
        effect.reason = "unresolvable git cwd"
    else:
        scope_paths = [base, *git_dirs, *work_trees]

    def _record_scope_paths() -> None:
        target = effect.write_paths if effect.mutating else effect.read_paths
        for path in scope_paths:
            target.append(
                Word(text=str(path), raw=str(path), quoted=True),
            )

    if not subcommand:
        if ctx.cwd is None:
            effect.complete = False
        _record_scope_paths()
        return effect

    rest_texts = [word.raw if word.dynamic else word.text for word in rest]
    args = [subcommand, *rest_texts]
    if is_mutating_git_command(args):
        effect.mutating = True
        effect.mutating_known = True
    if subcommand in GIT_MUTATING_SUBCOMMANDS:
        effect.mutating = True
        effect.mutating_known = True
    if subcommand == "clone":
        effect.complete = False
        effect.reason = "git clone target unknown"
        effect.mutating = True
        effect.mutating_known = True
    elif subcommand in GIT_MUTATING_SUBCOMMANDS:
        pass
    elif subcommand in GIT_READ_SUBCOMMANDS:
        effect.mutating = False
        effect.mutating_known = True
    elif subcommand in ("branch",):
        effect.mutating_known = True
    elif subcommand in ("config", "remote", "submodule", "worktree"):
        effect.complete = False
        effect.reason = f"unmodeled git {subcommand}"
        effect.mutating = True
        effect.mutating_known = True
    else:
        effect.complete = False
        effect.reason = f"unsupported git subcommand {subcommand}"
        effect.mutating = True
        effect.mutating_known = True
    _record_scope_paths()
    return effect


HANDLERS: dict[str, Handler] = {
    "git": _handle_git,
}
