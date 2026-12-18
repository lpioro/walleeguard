"""Bounded built-in detectors; no user-supplied regular expressions."""
import re
from datetime import date

EMAIL = re.compile(r"(?<![\w.!#$%&'*+/=?^\x60{|}~@-])[A-Za-z0-9!#$%&'*+/=?^_\x60{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_\x60{|}~-]+)*@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}(?![\w@-])")
PESEL = re.compile(r'(?<!\w)[0-9]{11}(?!\w)')

# Keep in sync with extension/rules.js via tests/secret_cases.json.
REDACTED = '[WALLEEGUARD: UKRYTO TREŚĆ Z SEKRETEM]'
_SECRET_FIELD = re.compile(r"""(?<![A-Za-z0-9])(?=((?:password|passwd|passphrase|passcode|pwd|has[łl]o|klucz(?:[ _-]?(?:api|prywatny|dost[eę]pu))?|(?:api|access|refresh|auth|bearer|session|id|private|secret|client|signing|encryption|webhook|service)[ _-]?(?:key|token|secret)|secret|key|token?|bearer|authorization|kod[ _-]dost[eę]pu))["']?([ \t]*(?:=>|[:=]|[–—]|->|-[ \t])[ \t]*|[ \t]+(?:(?:to|is)[ \t]+)?)(?:(?:bearer|basic)[ \t]+)?(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\s"',;<>]+)))""", re.I)
_SECRET_FORMAT = re.compile(r"""-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|(?<![A-Za-z0-9])(?:(?:gh[pousr]_|github_pat_|glpat-|sk-(?:proj-)?|(?:sk|rk)_(?:live|test)_|xox[baprs]-|AIza)[A-Za-z0-9_-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,})""")
_PLACEHOLDER = re.compile(r"""(?:\*+|•+|\[E-MAIL\]|\[PESEL\]|\[REDACTED\]|REDACTED|null|true|false|none|\$\{[A-Za-z0-9_]+\}|\{\{[A-Za-z0-9_]+\}\})""", re.I)


def _opaque_token(text):
    # Long mixed opaque values. Skip UUIDs, plain hashes and ordinary words.
    for match in re.finditer(r'[A-Za-z0-9_-]{32,}', text):
        value = match.group()
        if (len(set(value)) >= 15 and re.search('[a-z]', value)
                and re.search('[A-Z]', value) and re.search('[0-9]', value)
                and not re.fullmatch('[a-fA-F0-9-]+', value)):
            return True
    return False


def has_secret(text):
    if _SECRET_FORMAT.search(text) or _opaque_token(text):
        return True
    for match in _SECRET_FIELD.finditer(text):
        label, separator, *parts = match.groups()
        value = next(v for v in parts if v is not None)
        if _PLACEHOLDER.fullmatch(value):
            continue
        if (separator.strip().lower() not in ('', 'to', 'is') or parts[0] or parts[1]
                or (label.lower() == 'bearer' and len(value) >= 8)
                or re.fullmatch('[0-9]{4,}', value)):
            return True
        # Unpunctuated labels also occur in ordinary questions.
        if len(value) >= 6 and (re.search(r'[0-9]', value) or
                                re.search(r'[!@#$%^&*_+=/~-]', value) or
                                (len(value) >= 12 and re.search('[a-z]', value) and re.search('[A-Z]', value))):
            return True
    return False


def safe_prompt(text):
    return REDACTED if has_secret(text) else text


def valid_pesel(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{11}', value):
        return False
    digits = [int(c) for c in value]
    year, month, day = int(value[:2]), int(value[2:4]), int(value[4:6])
    centuries = {0: 1900, 1: 2000, 2: 2100, 3: 2200, 4: 1800}
    century = centuries.get(month // 20)
    if century is None:
        return False
    try:
        date(century + year, month % 20, day)
    except ValueError:
        return False
    return (10 - sum(d * w for d, w in zip(digits[:10], [1, 3, 7, 9, 1, 3, 7, 9, 1, 3])) % 10) % 10 == digits[10]


def matches(rule, text):
    kind = rule.get('type', 'contains')
    if not rule.get('enabled', 1):
        return False
    if kind == 'secret':
        return has_secret(text)
    if kind == 'email':
        return EMAIL.search(text) is not None
    if kind == 'pesel':
        return any(valid_pesel(m.group()) for m in PESEL.finditer(text))
    return rule['contains'].casefold() in text.casefold()


def validate_rule(data):
    name = data.get('name')
    kind = data.get('type', 'contains')
    contains = data.get('contains', '')
    severity = data.get('severity')
    enabled = data.get('enabled', True)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError('Invalid rule name')
    if kind not in ('contains', 'email', 'pesel', 'secret'):
        raise ValueError('Invalid rule type')
    if not isinstance(contains, str) or len(contains) > 500 or (kind == 'contains' and not contains.strip()):
        raise ValueError('Invalid rule text')
    if severity not in ('info', 'warning', 'critical') or type(enabled) not in (bool, int) or enabled not in (0, 1):
        raise ValueError('Invalid severity or enabled state')
    return dict(name=name.strip(), type=kind, contains=contains.strip() if kind == 'contains' else '',
                severity=severity, enabled=int(enabled))
