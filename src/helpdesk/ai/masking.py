"""Mask personal data before anything goes to a language model, and put it back in the answer.

    "Hi, I'm Anna Birkholz, call me on +49 0000 123456 or anna@example.com"
 -> "Hi, I'm [CUSTOMER_NAME], call me on [PHONE_1] or [EMAIL_1]"

Known values (the customer's name, e-mail and phone from the database) are replaced first, then anything that
looks like an e-mail address, a phone number or an IBAN. Order numbers, products and dates are kept: the model
needs them, and they don't identify a person on their own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b")
PHONE = re.compile(r"(?<![\w-])\+?\(?\d[\d\s/().-]{6,}\d(?![\w-])")
DATE_LIKE = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{2,4})")


@dataclass
class Masker:
    known: dict[str, str] = field(default_factory=dict)   # placeholder -> real value
    _values: dict[str, str] = field(default_factory=dict)  # placeholder -> real value (everything masked)
    _counts: dict[str, int] = field(default_factory=dict)
    replacements: int = 0                                  # how many pieces of personal data were masked

    @classmethod
    def for_customer(cls, customer: dict | None) -> Masker:
        known = {}
        if customer:
            name = (customer.get("name") or "").strip()
            if name:
                known["[CUSTOMER_NAME]"] = name
                known["[CUSTOMER_FIRST_NAME]"] = name.split()[0]
            for key, placeholder in (("email", "[EMAIL_1]"), ("phone", "[PHONE_1]")):
                if customer.get(key):
                    known[placeholder] = customer[key]
        masker = cls(known=known)
        masker._values.update(known)
        masker._counts.update({"EMAIL": int("[EMAIL_1]" in known), "PHONE": int("[PHONE_1]" in known)})
        return masker

    def add_known(self, placeholder: str, value: str) -> None:
        self.known[placeholder] = value
        self._values[placeholder] = value

    def _placeholder(self, kind: str, value: str) -> str:
        self.replacements += 1
        for placeholder, existing in self._values.items():
            if existing == value and placeholder.startswith(f"[{kind}"):
                return placeholder
        self._counts[kind] = self._counts.get(kind, 0) + 1
        placeholder = f"[{kind}_{self._counts[kind]}]"
        self._values[placeholder] = value
        return placeholder

    def mask(self, text: str) -> str:
        # longest known values first, so "Anna Birkholz" is replaced before "Anna"
        for placeholder, value in sorted(self.known.items(), key=lambda kv: -len(kv[1])):
            if len(value) >= 2:
                text, n = re.subn(rf"(?<!\w){re.escape(value)}(?!\w)", placeholder, text, flags=re.IGNORECASE)
                self.replacements += n
        text = EMAIL.sub(lambda m: self._placeholder("EMAIL", m.group(0)), text)
        text = IBAN.sub(lambda m: self._placeholder("IBAN", m.group(0)), text)

        def phone(m: re.Match) -> str:
            value = m.group(0).strip()
            digits = re.sub(r"\D", "", value)
            if len(digits) < 8 or DATE_LIKE.match(value):
                return m.group(0)
            return self._placeholder("PHONE", value)

        return PHONE.sub(phone, text)

    @property
    def masked_count(self) -> int:
        return self.replacements

    def unmask(self, text: str) -> str:
        for placeholder, value in sorted(self._values.items(), key=lambda kv: -len(kv[0])):
            text = text.replace(placeholder, value)
        return text
