import os
import unittest
from unittest.mock import MagicMock, patch

from webapp.verification_delivery import (
    VerificationDeliveryError,
    deliver_verification_code,
)


class VerificationDeliveryTests(unittest.TestCase):
    def test_email_delivery_requires_configuration(self):
        with self.assertRaisesRegex(VerificationDeliveryError, "not configured"):
            deliver_verification_code("email", "user@example.test", "123456", {})

    @patch.dict(os.environ, {"RAMA_SMTP_USERNAME": "rama", "RAMA_SMTP_PASSWORD": "test-secret"})
    @patch("webapp.verification_delivery.smtplib.SMTP")
    def test_email_delivery_uses_tls_and_never_returns_the_code(self, smtp_class):
        client = MagicMock()
        smtp_class.return_value.__enter__.return_value = client

        result = deliver_verification_code("email", "user@example.test", "123456", {
            "email": {
                "smtp_host": "smtp.example.test",
                "smtp_port": 587,
                "from_address": "Rama <noreply@example.test>",
                "security": "starttls",
            },
        })

        self.assertIsNone(result)
        client.starttls.assert_called_once()
        client.login.assert_called_once_with("rama", "test-secret")
        message = client.send_message.call_args.args[0]
        self.assertEqual(message["To"], "user@example.test")
        self.assertIn("123456", message.get_content())

    @patch.dict(os.environ, {
        "RAMA_TWILIO_ACCOUNT_SID": "AC123",
        "RAMA_TWILIO_AUTH_TOKEN": "test-secret",
    })
    @patch("webapp.verification_delivery.urlopen")
    def test_phone_delivery_uses_configured_twilio_endpoint(self, urlopen_mock):
        response = MagicMock()
        response.status = 201
        urlopen_mock.return_value.__enter__.return_value = response

        deliver_verification_code("phone", "+15551234567", "123456", {
            "sms": {"provider": "twilio", "from_number": "+15557654321"},
        })

        request = urlopen_mock.call_args.args[0]
        self.assertIn("/Accounts/AC123/Messages.json", request.full_url)
        self.assertEqual(request.get_method(), "POST")
        self.assertIn("123456", request.data.decode("ascii"))


if __name__ == "__main__":
    unittest.main()
