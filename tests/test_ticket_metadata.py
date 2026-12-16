import unittest

from ticket_metadata import parse_ticket_metadata, serialize_ticket_metadata


class TicketMetadataTests(unittest.TestCase):
    def test_round_trip(self):
        topic = serialize_ticket_metadata(
            user_id=123456789012345678,
            role_name="💎「VIP Member」",
            message_id=223456789012345678,
        )
        self.assertEqual(
            parse_ticket_metadata(topic),
            {
                "user_id": 123456789012345678,
                "role_name": "💎「VIP Member」",
                "message_id": 223456789012345678,
                "status": "pending",
            },
        )

    def test_accepts_completed_status(self):
        topic = serialize_ticket_metadata(
            user_id=123456789012345678,
            role_name="Royal VIP",
            message_id=223456789012345678,
            status="approved",
        )
        self.assertEqual(parse_ticket_metadata(topic)["status"], "approved")

    def test_ignores_unrelated_or_malformed_topics(self):
        self.assertIsNone(parse_ticket_metadata(None))
        self.assertIsNone(parse_ticket_metadata("ordinary channel topic"))
        self.assertIsNone(parse_ticket_metadata("disvip-ticket:{broken"))

    def test_rejects_unhashable_status_in_untrusted_topic(self):
        self.assertIsNone(
            parse_ticket_metadata(
                'disvip-ticket:{"user_id":2,"role_name":"VIP","status":[]}'
            )
        )

    def test_serializer_rejects_invalid_status(self):
        with self.assertRaises(ValueError):
            serialize_ticket_metadata(
                user_id=123456789012345678,
                role_name="VIP",
                message_id=None,
                status="unknown",
            )

    def test_rejects_invalid_metadata(self):
        self.assertIsNone(
            parse_ticket_metadata(
                'disvip-ticket:{"user_id":-1,"role_name":"VIP","status":"pending"}'
            )
        )
        self.assertIsNone(
            parse_ticket_metadata(
                'disvip-ticket:{"user_id":2,"role_name":"VIP","status":"unknown"}'
            )
        )


if __name__ == "__main__":
    unittest.main()
