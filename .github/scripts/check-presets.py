#!/usr/bin/env python3
# Copy of Ollie Child Kit tools/check-presets.py (newlocalmedia/ollie-child-kit); change it there first.
"""Check that theme.json presets used in CSS, PHP, JS and JSON are defined.

Standard library only; WordPress is not needed. The checks follow the ones in
Anders Norén's Specimen plugin (specimen-style-switcher, GPLv2 or later),
reimplemented here for CI:
https://andersnoren.se/introducing-specimen/

Kit mode (default), from the repository root:

    python3 tools/check-presets.py

Every var(--wp--preset--TYPE--SLUG) and var:preset|TYPE|SLUG in the kit's
assets, includes, modules and blocks must be a slug Ollie defines, from the
pinned snapshot in tools/fixtures/preset-slugs.json. Ollie turns off core's
default presets, so core slugs don't count. An undefined slug with a CSS
fallback, var(--wp--preset--color--x, currentColor), is a warning; without
one it is an error.

Theme mode, for a child theme's repository:

    python3 tools/check-presets.py --theme . --parent ../ollie

Reports problems in the theme's own files only, never the parent's:
theme.json and styles/**/*.json that aren't valid JSON; presets used in them
but not defined (a style variation's presets replace the theme's of the same
type, so the theme's own styles are checked against what is left while the
variation is picked); font files (file:./…) that don't exist in the theme or
its parent; and variations in the same group that share a title.

Refresh the snapshot after an Ollie update:

    python3 tools/check-presets.py --update path/to/ollie/theme.json

Exit status is 1 when there are errors, 0 otherwise.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / 'tools' / 'fixtures' / 'preset-slugs.json'
KIT_DIRS = ('assets', 'includes', 'modules', 'blocks')
KIT_SUFFIXES = ('.css', '.php', '.js', '.json', '.html')
SKIP = ('node_modules', 'vendor', '.git', 'build', 'dist', 'tests')

# Preset types: the CSS custom property name, and where theme.json defines them.
TYPES = {
    'color': ('color', 'palette'),
    'gradient': ('color', 'gradients'),
    'duotone': ('color', 'duotone'),
    'font-size': ('typography', 'fontSizes'),
    'font-family': ('typography', 'fontFamilies'),
    'spacing': ('spacing', 'spacingSizes'),
    'shadow': ('shadow', 'presets'),
}
# The setting that turns core's default presets of each type on or off.
DEFAULTS = {
    'color': ('color', 'defaultPalette'),
    'gradient': ('color', 'defaultGradients'),
    'duotone': ('color', 'defaultDuotone'),
    'font-size': ('typography', 'defaultFontSizes'),
    'spacing': ('spacing', 'defaultSpacingSizes'),
    'shadow': ('shadow', 'defaultPresets'),
}
# Core's own default slugs (wp-includes/theme.json, WordPress 6.6 to 7.x).
CORE = {
    'color': ['black', 'cyan-bluish-gray', 'white', 'pale-pink', 'vivid-red', 'luminous-vivid-orange',
              'luminous-vivid-amber', 'light-green-cyan', 'vivid-green-cyan', 'pale-cyan-blue',
              'vivid-cyan-blue', 'vivid-purple'],
    'gradient': ['vivid-cyan-blue-to-vivid-purple', 'light-green-cyan-to-vivid-green-cyan',
                 'luminous-vivid-amber-to-luminous-vivid-orange', 'luminous-vivid-orange-to-vivid-red',
                 'very-light-gray-to-cyan-bluish-gray', 'cool-to-warm-spectrum', 'blush-light-purple',
                 'blush-bordeaux', 'luminous-dusk', 'pale-ocean', 'electric-grass', 'midnight'],
    'duotone': ['dark-grayscale', 'grayscale', 'purple-yellow', 'blue-red', 'midnight', 'magenta-yellow',
                'purple-green', 'blue-orange'],
    'font-size': ['small', 'medium', 'large', 'x-large', 'xx-large'],
    'spacing': ['20', '30', '40', '50', '60', '70', '80'],
    'shadow': ['natural', 'deep', 'sharp', 'outlined', 'crisp'],
}

CSS_REF = re.compile(r'var\(\s*--wp--preset--(' + '|'.join(TYPES) + r')--([A-Za-z0-9_-]+)\s*(,)?')
JSON_REF = re.compile(r'var:preset\|(' + '|'.join(TYPES) + r')\|([A-Za-z0-9_-]+)')


def kebab(slug):
    """WordPress turns a preset slug into its custom property with _wp_to_kebab_case()."""
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1-\2', str(slug))
    s = re.sub(r'([a-zA-Z])([0-9])', r'\1-\2', s)
    s = re.sub(r'([0-9])([a-zA-Z])', r'\1-\2', s)
    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')


def refs(text):
    """Every preset reference: (type, slug, line, has_fallback)."""
    found = []
    for pattern, fallback in ((CSS_REF, True), (JSON_REF, False)):
        for m in pattern.finditer(text):
            line = text.count('\n', 0, m.start()) + 1
            found.append((m.group(1), m.group(2), line, bool(fallback and m.group(3))))
    return found


def slugs_in(settings):
    """The preset slugs a settings object defines, by type; a type it doesn't define is absent."""
    out = {}
    for kind, (section, key) in TYPES.items():
        value = (settings.get(section) or {}).get(key) if isinstance(settings.get(section), dict) else None
        if isinstance(value, dict):  # Older theme.json files may key presets by origin.
            value = value.get('theme')
        if isinstance(value, list):
            out[kind] = {kebab(p['slug']) for p in value if isinstance(p, dict) and 'slug' in p}
    return out


def defined(settings_chain):
    """Slugs in effect, given settings from the parent first to the child last."""
    slugs, flags = {}, {}
    for settings in settings_chain:
        slugs.update(slugs_in(settings))
        for kind, (section, key) in DEFAULTS.items():
            sec = settings.get(section)
            if isinstance(sec, dict) and key in sec:
                flags[kind] = bool(sec[key])
    for kind, core in CORE.items():
        if flags.get(kind, True):
            slugs[kind] = slugs.get(kind, set()) | set(core)
    return slugs


def is_defined(kind, slug, slugs):
    return kebab(slug) in slugs.get(kind, set())


def finding(severity, path, line, message, needles=()):
    return {'severity': severity, 'path': str(path), 'line': line, 'message': message, 'needles': needles}


def check_text(path, text, slugs):
    out = []
    for kind, slug, line, fallback in refs(text):
        if is_defined(kind, slug, slugs):
            continue
        needles = (f'--wp--preset--{kind}--{slug}', f'var:preset|{kind}|{slug}')
        if fallback:
            out.append(finding('warning', path, line, f'Uses the {kind} preset “{slug}”, which isn’t defined; '
                                                      'its fallback is used instead.', needles))
        else:
            out.append(finding('error', path, line, f'Uses the {kind} preset “{slug}”, which isn’t defined.',
                               needles))
    return out


def kit_mode(root):
    snapshot = json.loads(SNAPSHOT.read_text())
    slugs = {k: set(v) for k, v in snapshot['slugs'].items()}
    out = []
    for d in KIT_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob('*')):
            if not p.is_file() or p.suffix not in KIT_SUFFIXES or any(x in p.relative_to(root).parts for x in SKIP):
                continue
            out += check_text(p.relative_to(root).as_posix(), p.read_text(errors='replace'), slugs)
    return out


def load(path, out, rel):
    try:
        data = json.loads(path.read_text())
    except (ValueError, UnicodeDecodeError) as e:
        out.append(finding('error', rel, 0, f'Isn’t valid JSON ({e}), so WordPress lists it as an empty style '
                                            'named after the file.'))
        return None
    return data if isinstance(data, dict) else None


def variation_group(data):
    """Where WordPress lists a variation: colours only, typography only, or full styles."""
    found = set()

    def walk(value):
        if isinstance(value, dict):
            for k, v in value.items():
                if k in ('color', 'typography', 'spacing', 'border', 'shadow', 'dimensions', 'layout',
                         'background', 'position', 'css', 'filter', 'outline'):
                    found.add(k)
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
    walk({'settings': data.get('settings', {}), 'styles': data.get('styles', {})})
    found.discard('css')
    if found and found <= {'color'}:
        return 'color'
    if found and found <= {'typography'}:
        return 'typography'
    return 'style'


def theme_mode(theme, parent):
    out = []
    parent_data = {}
    if parent and (parent / 'theme.json').is_file():
        parent_data = load(parent / 'theme.json', [], 'parent theme.json') or {}
    own = {}
    tj = theme / 'theme.json'
    if tj.is_file():
        data = load(tj, out, 'theme.json')
        if data is not None:
            own['theme.json'] = (tj, data)
    for p in sorted((theme / 'styles').rglob('*.json')) if (theme / 'styles').is_dir() else []:
        rel = p.relative_to(theme).as_posix()
        data = load(p, out, rel)
        if data is not None:
            own[rel] = (p, data)

    parent_settings = parent_data.get('settings') or {}
    child_settings = own['theme.json'][1].get('settings', {}) if 'theme.json' in own else {}
    theme_slugs = defined([parent_settings, child_settings])

    # theme.json's own styles (including styles.css) against what the theme and its parent define.
    if 'theme.json' in own:
        p, data = own['theme.json']
        text = json.dumps(data.get('styles', {}), indent=1)
        out += [dict(f, line=line_of(p, f)) for f in check_text('theme.json', text, theme_slugs)]
    theme_styles_text = json.dumps(own['theme.json'][1].get('styles', {})) if 'theme.json' in own else ''

    groups = {}
    if parent and (parent / 'styles').is_dir():
        for p in (parent / 'styles').rglob('*.json'):
            rel = p.relative_to(parent).as_posix()
            if rel in own:
                continue  # The child's file of the same name replaces the parent's.
            data = load(p, [], rel)
            if data and 'blockTypes' not in data and (data.get('settings') or data.get('styles')):
                groups.setdefault((variation_group(data), str(data.get('title', p.stem)).lower()), []).append(
                    ('parent', rel))

    for rel, (p, data) in own.items():
        settings = data.get('settings') or {}
        if rel != 'theme.json':
            styles_text = json.dumps(data.get('styles', {}), indent=1)
            if 'blockTypes' in data:  # Block style partials add styles and use the theme's presets.
                out += [dict(f, line=line_of(p, f)) for f in check_text(rel, styles_text, theme_slugs)]
            else:
                own_slugs = slugs_in(settings)
                slugs = defined([parent_settings, child_settings, settings])
                out += [dict(f, line=line_of(p, f)) for f in check_text(rel, styles_text, slugs)]
                # Presets this variation replaces that the theme's own styles still use.
                seen = set()
                for kind, slug, _, fallback in refs(theme_styles_text):
                    if kind in own_slugs and not is_defined(kind, slug, slugs) and is_defined(kind, slug, theme_slugs) \
                            and (kind, slug) not in seen:
                        seen.add((kind, slug))
                        out.append(finding('warning' if fallback else 'error', rel,
                                           line_of(p, {}, '"' + TYPES[kind][1] + '"'),
                                           f'Doesn’t define the {kind} preset “{slug}”, which theme.json uses. '
                                           'This variation’s presets of that type replace the theme’s, so it’s '
                                           'missing while the variation is picked.'))
                if settings or data.get('styles'):
                    group = variation_group(data)
                    groups.setdefault((group, str(data.get('title', p.stem)).lower()), []).append(('own', rel))
                    folder = p.parent.name
                    meant = 'color' if folder in ('colors', 'color') else (
                        'typography' if folder in ('typography', 'fonts') else '')
                    if meant and meant != group:
                        out.append(finding('warning', rel, 1, f'In a {folder} folder, but WordPress lists it '
                                                               f'under {group} because it sets more than {meant}.'))
        # Font files.
        for family in (settings.get('typography') or {}).get('fontFamilies') or []:
            for face in family.get('fontFace') or [] if isinstance(family, dict) else []:
                srcs = face.get('src', []) if isinstance(face, dict) else []
                for src in [srcs] if isinstance(srcs, str) else srcs:
                    if isinstance(src, str) and src.startswith('file:./'):
                        file = src[len('file:./'):]
                        if not (theme / file).is_file() and not (parent and (parent / file).is_file()):
                            out.append(finding('error', rel, line_of(p, {}, file),
                                               f'The font file {file} doesn’t exist.'))

    for (group, title), files in groups.items():
        if len(files) > 1:
            for origin, rel in files:
                if origin == 'own':
                    others = ', '.join(r for o, r in files if r != rel)
                    out.append(finding('warning', rel, 0, f'Shares its title with {others}, so the {group} '
                                                          'list shows two presets with the same name.'))
    return out


def line_of(path, f, needle=None):
    """The line in the file where a finding's reference (or the given text) first appears, or 0."""
    needles = (needle,) if needle else f.get('needles', ())
    for i, line in enumerate(path.read_text(errors='replace').splitlines(), 1):
        if any(n in line for n in needles):
            return i
    return 0


def update(theme_json):
    data = json.loads(Path(theme_json).read_text())
    slugs = defined([data.get('settings') or {}])
    version = ''
    style = Path(theme_json).parent / 'style.css'
    if style.is_file():
        m = re.search(r'^\s*\*?\s*Version:\s*(\S+)', style.read_text(), re.M)
        version = m.group(1) if m else ''
    SNAPSHOT.write_text(json.dumps({
        'source': f'Ollie {version} theme.json, with core defaults only where Ollie keeps them on'.replace('  ', ' '),
        'slugs': {k: sorted(v) for k, v in sorted(slugs.items())},
    }, indent=2, ensure_ascii=False) + '\n')
    print(f'Wrote {SNAPSHOT.relative_to(ROOT)}')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--theme', type=Path, help='check a block theme directory instead of the kit')
    ap.add_argument('--parent', type=Path, help='the parent theme directory, for theme mode')
    ap.add_argument('--update', metavar='THEME_JSON', help='rewrite the kit snapshot from Ollie’s theme.json')
    args = ap.parse_args(argv)
    if args.update:
        update(args.update)
        return 0
    findings = theme_mode(args.theme, args.parent) if args.theme else kit_mode(ROOT)
    findings.sort(key=lambda f: (f['severity'] != 'error', f['path'], f['line']))
    for f in findings:
        print(f"{f['severity']}: {f['path']}:{f['line']}: {f['message']}")
    errors = sum(f['severity'] == 'error' for f in findings)
    print(f'{errors} error(s), {len(findings) - errors} warning(s).')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
