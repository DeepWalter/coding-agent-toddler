"""Command allowlists and coarse danger classification."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.models import Word

__all__ = [
    "GIT_MUTATING_SUBCOMMANDS",
    "GIT_READ_SUBCOMMANDS",
    "is_mutating_git_command",
    "is_executing_script",
    "segment_is_dangerous",
]

_KNOWN_COMMANDS: set[str] = {
    # File reading
    "cat", "head", "tail", "less", "more",
    # Directory listing
    "ls", "dir", "tree",
    # Search
    "grep", "egrep", "fgrep", "find", "locate", "which", "whereis",
    # File info
    "file", "stat", "wc", "du", "df", "md5sum", "sha1sum", "sha256sum",
    # Process info
    "ps", "top", "htop", "pgrep", "pidof",
    # Network info
    "ifconfig", "ip", "netstat", "ss", "hostname", "ping",
    # Environment
    "env", "printenv", "pwd", "whoami", "id", "groups", "uname",
    "echo", "printf", "date", "uptime",
    # Git read-only
    "git",
    # Python/node read-only (running scripts is dangerous, but these are
    # commonly used to check versions / paths)
    "python", "python3", "node", "rustc", "go", "java",
    # Dev tool version checks
    "cargo", "make", "cmake", "gcc", "g++", "clang",
    # Text processing
    "awk", "sed", "cut", "sort", "uniq", "tr", "tee",
    "diff", "cmp", "comm",
    # Archival
    "tar", "gzip", "gunzip", "zip", "unzip",
}

_MUTATING_COMMANDS: set[str] = {
    "touch", "mkdir", "cp", "mv", "ln", "truncate",
}

GIT_MUTATING_SUBCOMMANDS = {
    "add", "am", "apply", "checkout", "cherry-pick", "clean", "clone",
    "commit", "merge", "mv", "pull", "push", "rebase", "reset",
    "restore", "revert", "rm", "stash", "switch", "tag",
}
GIT_READ_SUBCOMMANDS = {
    "blame", "cat-file", "describe", "diff", "grep", "log", "ls-files",
    "ls-tree", "rev-list", "rev-parse", "show", "status",
}


def is_mutating_git_command(args: list[str]) -> bool:
    """Whether git arguments include a mutating subcommand."""
    words = [arg for arg in args if not arg.startswith("-")]
    if any(word in GIT_MUTATING_SUBCOMMANDS for word in words):
        return True
    if "branch" in words:
        try:
            branch_index = args.index("branch")
        except ValueError:
            branch_index = -1
        rest = args[branch_index + 1:] if branch_index >= 0 else []
        if any(
            arg in {
                "-d", "-D", "--delete", "-m", "-M", "--move",
                "-c", "-C", "--copy",
            }
            for arg in rest
        ):
            return True
        if any(not arg.startswith("-") for arg in rest):
            return True
    return False


def is_executing_script(args: list[str]) -> bool:
    """Whether a python/node invocation runs code."""
    for token in args:
        if token.startswith("-") and token not in ("-c", "-m"):
            continue
        return True
    return False


def segment_is_dangerous(
    base: str,
    args: list[Word],
    *,
    has_assignment: bool,
    has_substitution: bool,
) -> bool:
    if has_assignment or has_substitution or not base:
        return True
    if base not in _KNOWN_COMMANDS and base not in _MUTATING_COMMANDS:
        return True
    texts = [word.raw if word.dynamic else word.text for word in args]
    if base == "git":
        if any(word.dynamic for word in args):
            return True
        return is_mutating_git_command(texts)
    if base in ("python", "python3", "node"):
        return is_executing_script(texts)
    if base == "find":
        return any(
            not word.dynamic
            and word.text in {
                "-delete", "-exec", "-execdir", "-ok", "-okdir",
                "-fprint", "-fprint0", "-fprintf", "-fls",
            }
            for word in args
        )
    if base == "cargo":
        return any(text == "install" for text in texts)
    return False
