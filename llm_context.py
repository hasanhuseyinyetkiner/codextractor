#!/usr/bin/env python3
import os
import re
import sys
import argparse
import fnmatch
from pathlib import Path
from datetime import datetime

# Default ignored directories
DEFAULT_IGNORE_DIRS = {
    'node_modules', '.git', '.venv', 'venv', 'env', '__pycache__',
    'dist', 'build', '.idea', '.vscode', 'coverage', '.claude', '.serena'
}

# Default ignored extensions
DEFAULT_IGNORE_EXTS = {
    '.pdf', '.exe', '.dll', '.so', '.dylib', '.png', '.jpg', '.jpeg',
    '.gif', '.zip', '.tar', '.gz', '.lock', '.pyc', '.ico', '.svg'
}

# Files that usually hold secrets; never packed, even without a .gitignore
SECRET_FILE_PATTERNS = ('.env', '.env.*', '*.pem', '*.key')
SECRET_FILE_EXCEPTIONS = {'.env.example', '.env.sample', '.env.template'}

# Named extension groups for one-step selection
EXTENSION_GROUPS = {
    'content': {
        '.yml', '.md', '.sample', '.sh', '.json', '.mmd', '.txt',
        '.cpp', '.html', '.idx', '.js', '.pack', '.template', '.xml'
    }
}

def normalize_allowed_exts(requested_exts: list = None) -> set | None:
    """Normalizes raw extensions and expands any named extension groups."""
    if not requested_exts:
        return None

    normalized_exts = set()
    for ext in requested_exts:
        cleaned_ext = ext.strip().lower()
        if not cleaned_ext:
            continue

        if cleaned_ext.startswith('@'):
            group_name = cleaned_ext[1:]
            if group_name in EXTENSION_GROUPS:
                normalized_exts.update(EXTENSION_GROUPS[group_name])
                continue

        if not cleaned_ext.startswith('.'):
            cleaned_ext = f'.{cleaned_ext}'

        normalized_exts.add(cleaned_ext)

    return normalized_exts or None

def _glob_to_regex(glob: str) -> str:
    """Translates a .gitignore glob; unlike fnmatch, '*' and '?' do not cross '/'."""
    regex = ''
    i = 0
    while i < len(glob):
        char = glob[i]
        if glob.startswith('**/', i) and (i == 0 or glob[i - 1] == '/'):
            regex += '(?:.*/)?'
            i += 3
        elif glob[i:] == '**' and (i == 0 or glob[i - 1] == '/'):
            regex += '.+'
            i += 2
        elif char == '*':
            regex += '[^/]*'
            i += 1
        elif char == '?':
            regex += '[^/]'
            i += 1
        elif char == '[' and (end := glob.find(']', i + 2)) != -1:
            body = glob[i + 1:end].replace('\\', '\\\\').replace('[', '\\[')
            if body[0] in '!^':
                body = '^/' + body[1:]
            regex += f'[{body}]'
            i = end + 1
        elif char == '\\' and i + 1 < len(glob):
            regex += re.escape(glob[i + 1])
            i += 2
        else:
            regex += re.escape(char)
            i += 1
    return regex

def parse_gitignore_rule(line: str):
    """Returns (regex, negated, dir_only), or None for blank lines and comments."""
    line = line.strip()
    if not line or line.startswith('#'):
        return None
    negated = line.startswith('!')
    if negated:
        line = line[1:]
    dir_only = line.endswith('/')
    line = line.rstrip('/')
    if not line:
        return None
    # A slash before the end ties the pattern to the .gitignore folder.
    prefix = '' if '/' in line else '(?:.*/)?'
    try:
        regex = re.compile(prefix + _glob_to_regex(line.lstrip('/')))
    except re.error:
        print(f"⚠️  Skipped an unsupported .gitignore pattern: {line}")
        return None
    return regex, negated, dir_only

def load_gitignore_patterns(target_dir: Path):
    """Loads rules from the .gitignore in the target folder, if it exists."""
    gitignore_path = target_dir / '.gitignore'
    if not gitignore_path.exists():
        return []
    with open(gitignore_path, 'r', encoding='utf-8-sig') as f:
        return [rule for rule in map(parse_gitignore_rule, f) if rule]

def matches_gitignore(rel_path: str, is_dir: bool, rules: list) -> bool:
    """Applies the rules in order; the last one that matches wins, as in Git."""
    ignored = False
    for regex, negated, dir_only in rules:
        if (is_dir or not dir_only) and regex.fullmatch(rel_path):
            ignored = not negated
    return ignored

def should_ignore(path: Path, target_path: Path, gitignore_patterns: list, verbose: bool) -> bool:
    """Checks if a file or folder should be ignored based on defaults and .gitignore."""
    is_dir = path.is_dir()
    rel_path = path.relative_to(target_path).as_posix()

    if is_dir:
        if path.name in DEFAULT_IGNORE_DIRS or path.name.startswith('.'):
            return True
    else:
        if path.suffix.lower() in DEFAULT_IGNORE_EXTS:
            return True

        name = path.name.lower()
        if name not in SECRET_FILE_EXCEPTIONS and any(
            fnmatch.fnmatch(name, pattern) for pattern in SECRET_FILE_PATTERNS
        ):
            if verbose:
                print(f"  [Skipped, may hold secrets]: {rel_path}")
            return True

    if matches_gitignore(rel_path, is_dir, gitignore_patterns):
        if verbose:
            print(f"  [Ignored by .gitignore]: {rel_path}")
        return True

    return False

def is_text_file(filepath: Path) -> bool:
    """Checks if a file is readable as UTF-8 text."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            f.read(1024)
        return True
    except (UnicodeDecodeError, PermissionError):
        return False

def generate_context(target_dir: str, output_file: str, allowed_exts: list = None, verbose: bool = False):
    """Aggregates codebase into a single Markdown file for LLM context."""
    target_path = Path(target_dir).resolve()
    out_path = Path(output_file).resolve()
    normalized_allowed_exts = normalize_allowed_exts(allowed_exts)

    if not target_path.is_dir():
        print(f"❌ Error: '{target_path}' is not a valid directory.")
        return

    print(f"🔍 Scanning: {target_path}")
    gitignore_patterns = load_gitignore_patterns(target_path)
    if gitignore_patterns:
        print(f"📝 Loaded {len(gitignore_patterns)} patterns from .gitignore")

    processed_count = 0

    with open(out_path, 'w', encoding='utf-8') as out:
        out.write(f"# Codebase Context: {target_path.name}\n")
        out.write(f"> Generated at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
        out.write("---\n\n")

        for root, dirs, files in os.walk(target_path):
            # In-place modification of dirs to skip ignored ones
            dirs[:] = [
                d for d in dirs
                if not should_ignore(Path(root) / d, target_path, gitignore_patterns, verbose)
            ]

            for file in files:
                filepath = Path(root) / file

                if filepath == out_path:
                    continue  # Don't include the output file itself

                if should_ignore(filepath, target_path, gitignore_patterns, verbose):
                    continue

                if normalized_allowed_exts and filepath.suffix.lower() not in normalized_allowed_exts:
                    continue

                if is_text_file(filepath):
                    relative_path = filepath.relative_to(target_path).as_posix()
                    ext = filepath.suffix.lstrip('.') or 'text'

                    try:
                        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                            content = f.read().strip()
                        # The fence must be longer than any run of backticks in the file
                        longest = max(map(len, re.findall(r'`+', content)), default=0)
                        fence = '`' * max(3, longest + 1)
                        out.write(f"## File: `{relative_path}`\n\n")
                        out.write(f"{fence}{ext}\n{content}\n{fence}\n\n---\n\n")
                        processed_count += 1
                        if verbose:
                            print(f"✅ Processed: {relative_path}")
                    except Exception as e:
                        print(f"⚠️  Error reading {relative_path}: {e}")

    print(f"\n🚀 Success! {processed_count} files aggregated.")
    print(f"📄 Saved to: {out_path}")

if __name__ == "__main__":
    # Consoles without emoji support (e.g. redirected output on Windows) must not crash the run
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')
    parser = argparse.ArgumentParser(description="Pack your project into a single Markdown for ChatGPT/Claude.")
    parser.add_argument("dir", nargs="?", default=".", help="Target directory (default: current)")
    parser.add_argument("-o", "--output", default="llm_context.md", help="Output filename (default: llm_context.md)")
    parser.add_argument("-e", "--ext", nargs="+", help="Filter by extensions or groups (e.g. -e .py .js @content)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show detailed processing logs")

    args = parser.parse_args()
    generate_context(args.dir, args.output, args.ext, args.verbose)
