"""Credential handling shared by project exports and application logs."""
import logging
import re

TOKEN = re.compile(
    r"AIza[\w-]{35}|AQ\.[\w.-]{18,}|ya29\.[\w.-]{15,}|1//[\w-]{20,}|GOCSPX-[\w-]{20,}|"
    r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----[\s\S]*?"
    r"-----END (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"
)
FIELD = re.compile(
    r"(?i)(?:.*(?:apikey|accesstoken|refreshtoken|clientsecret|privatekey|password|authorization)|geminiapikeyenc|youtubesigninenc)"
)
ASSIGNMENT = re.compile(
    r"""(?i)((?:x-goog-api-key|api[_-]?key|access_token|refresh_token|client_secret|code_verifier|authorization|password|[?&](?:key|code|upload_id))["']?\s*[:=]\s*["']?(?:bearer\s+)?|bearer\s+)[^\s"',&}]+"""
)


def redact(text):
    return ASSIGNMENT.sub(r"\1[REDACTED]", TOKEN.sub("[REDACTED]", text))


def public_data(value):
    if isinstance(value, dict):
        return {
            k: public_data(v) for k, v in value.items()
            if not FIELD.fullmatch(re.sub("[^a-zA-Z]", "", str(k)))
        }
    if isinstance(value, (tuple, list)):
        return [public_data(item) for item in value]
    return TOKEN.sub("[REDACTED]", value) if isinstance(value, str) else value


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))
