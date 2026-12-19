import re

KEY = re.compile(r"-----BEGIN (?:[A-Z0-9 ]*PRIVATE KEY)-----.*?-----END (?:[A-Z0-9 ]*PRIVATE KEY)-----", re.S)
TOKEN = re.compile(r"\b(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b")
JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
ASSIGN = re.compile(r'''(?ix)(["']?(?:password|passwd|pwd|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|secret[_-]?key|token)["']?\s*[:=]\s*)(["'])(.*?)(\2)''')
BARE = re.compile(r"(?im)(\b(?:password|passwd|pwd|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|secret[_-]?key|token)\s*[:=]\s*)(?![\"'\[])([^\s,;}]+)")
AUTH = re.compile(r"(?i)(\b(?:Bearer|Basic)\s+)[A-Za-z0-9_+/=.-]{8,}")
URL_AUTH = re.compile(r"(https?://)[^\s/@:]+:[^\s/@]+@", re.I)
DATA = re.compile(r"data:[^\s\"']{0,100};base64,[A-Za-z0-9+/=]+", re.I)


def redact(text):
    text = DATA.sub("[BINARY_ATTACHMENT]", text)
    text = KEY.sub("[REDACTED_PRIVATE_KEY]", text)
    text = TOKEN.sub("[REDACTED_TOKEN]", text)
    text = JWT.sub("[REDACTED_JWT]", text)
    text = ASSIGN.sub(lambda m: m[1] + m[2] + "[REDACTED]" + m[2], text)
    text = BARE.sub(lambda m: m[1] + "[REDACTED]", text)
    text = AUTH.sub(lambda m: m[1] + "[REDACTED]", text)
    return URL_AUTH.sub(r"\1[REDACTED]@", text)
