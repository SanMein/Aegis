from __future__ import annotations

import unittest

from verna.registration import (
    generate_registration_codes,
    normalize_roblox_username,
    validate_callsign,
)


class RegistrationCodeTests(unittest.TestCase):
    def test_registration_code_matches_msf_rs_format(self) -> None:
        msf_code, audit_code = generate_registration_codes()
        self.assertRegex(msf_code, r"^MSF-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$")
        self.assertRegex(audit_code, r"^MSF-D-[0-9]{6}-[0-9]$")

    def test_callsign_accepts_two_to_ten_cyrillic_letters(self) -> None:
        self.assertTrue(validate_callsign("Ястреб"))
        self.assertTrue(validate_callsign("АБ"))
        self.assertTrue(validate_callsign("А" * 10))

    def test_callsign_rejects_invalid_values(self) -> None:
        for value in ("Astra", "Я", "Ястреб7", "Ястреб Я", "Я" * 11):
            with self.subTest(value=value):
                self.assertFalse(validate_callsign(value))

    def test_roblox_name_is_normalized_with_at_sign(self) -> None:
        self.assertEqual(normalize_roblox_username("@Operator_043"), "@Operator_043")
        self.assertEqual(normalize_roblox_username("Operator043"), "@Operator043")

    def test_roblox_name_rejects_invalid_values(self) -> None:
        for value in ("ab", "bad name", "name!", "имя", "a" * 21):
            with self.subTest(value=value):
                self.assertIsNone(normalize_roblox_username(value))


if __name__ == "__main__":
    unittest.main()
