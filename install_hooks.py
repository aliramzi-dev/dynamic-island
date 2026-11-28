"""Adds (or with --remove, removes) the Claude Code hooks that feed dynamic.
Backs up ~/.claude/settings.json to settings.json.bak-dynamic first.
    python install_hooks.py [path-to-hook.js] [--remove]"""
import json, os, shutil, sys

APP = os.path.join(os.environ['LOCALAPPDATA'], 'Programs', 'dynamic')
args = [a for a in sys.argv[1:] if not a.startswith('--')]
HOOK = (args[0] if args else os.path.join(APP, 'hook.js')).replace('\\', '/')
CMD = f'node "{HOOK}"'
EVENTS = ['UserPromptSubmit', 'PreToolUse', 'Notification', 'Stop', 'SessionEnd']
path = os.path.join(os.path.expanduser('~'), '.claude', 'settings.json')


def ours(h):
    c = h.get('command', '')
    return c.endswith('hook.js"') and '/dynamic/' in c or '127.0.0.1:47890' in c  # also the old curl hook


with open(path, encoding='utf-8') as f:
    d = json.load(f)
shutil.copy(path, path + '.bak-dynamic')
hooks = d.setdefault('hooks', {})
for ev in EVENTS:
    lst = [m for m in hooks.get(ev, []) if not any(ours(h) for h in m.get('hooks', []))]
    if '--remove' not in sys.argv:
        # async: runs in the background, so Claude Code never waits on the island
        lst.append({'hooks': [{'type': 'command', 'command': CMD, 'timeout': 5, 'async': True}]})
    if lst:
        hooks[ev] = lst
    else:
        hooks.pop(ev, None)
with open(path, 'w', encoding='utf-8') as f:
    json.dump(d, f, indent=2, ensure_ascii=False)
print('removed' if '--remove' in sys.argv else f'installed ({CMD})', 'in', path)
