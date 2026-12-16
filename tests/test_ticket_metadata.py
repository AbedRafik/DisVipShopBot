import json
import unittest

from ticket_metadata import parse_ticket_metadata, serialize_ticket_metadata


class TicketMetadataTests(unittest.TestCase):
    def test_round_trip_permanent_duration(self):
        topic = serialize_ticket_metadata(
            user_id=123456789012345678,
            role_name="💎「VIP Member」",
            message_id=223456789012345678,
            duration_days=None,
        )
        parsed = parse_ticket_metadata(topic)
        self.assertEqual(
            parsed,
            {
                "user_id": 123456789012345678,
                "role_name": "💎「VIP Member」",
                "message_id": 223456789012345678,
                "status": "pending",
                "duration_days": None,
                "duration_configured": True,
            },
        )

    def test_round_trip_temporary_duration(self):
        topic = serialize_ticket_metadata(
            user_id=123456789012345678,
            role_name="Royal VIP",
            message_id=223456789012345678,
            duration_days=30,
        )
        parsed = parse_ticket_metadata(topic)
        self.assertEqual(parsed["duration_days"], 30)
        self.assertTrue(parsed["duration_configured"])

    def test_legacy_ticket_without_duration_is_distinguished(self):
        legacy = (
            'disvip-ticket:{"user_id":123456789012345678,'
            '"role_name":"Royal VIP","message_id":223456789012345678,'
            '"status":"pending"}'
        )
        parsed = parse_ticket_metadata(legacy)
        self.assertIsNotNone(parsed)
        self.assertIsNone(parsed["duration_days"])
        self.assertFalse(parsed["duration_configured"])

    def test_accepts_completed_status_and_preserves_duration(self):
        topic = serialize_ticket_metadata(
            user_id=123456789012345678,
            role_name="Royal VIP",
            message_id=223456789012345678,
            status="approved",
            duration_days=60,
        )
        parsed = parse_ticket_metadata(topic)
        self.assertEqual(parsed["status"], "approved")
        self.assertEqual(parsed["duration_days"], 60)

    def test_ignores_unrelated_or_malformed_topics(self):
        self.assertIsNone(parse_ticket_metadata(None))
        self.assertIsNone(parse_ticket_metadata("ordinary channel topic"))
        self.assertIsNone(parse_ticket_metadata("disvip-ticket:{broken"))
        self.assertIsNone(parse_ticket_metadata(json.dumps([])))

    def test_rejects_unhashable_status_in_untrusted_topic(self):
        self.assertIsNone(
            parse_ticket_metadata(
                'disvip-ticket:{"user_id":2,"role_name":"VIP","status":[]}'
            )
        )

    def test_serializer_rejects_invalid_status_and_duration(self):
        with self.assertRaises(ValueError):
            serialize_ticket_metadata(
                user_id=123456789012345678,
                role_name="VIP",
                message_id=None,
                status="unknown",
            )
        for duration in (0, -1, 36501, True, 1.5):
            with self.subTest(duration=duration):
                with self.assertRaises(ValueError):
                    serialize_ticket_metadata(
                        user_id=123456789012345678,
                        role_name="VIP",
                        message_id=None,
                        duration_days=duration,
                    )

    def test_rejects_invalid_ticket_metadata(self):
        cases = [
            '{"user_id":-1,"role_name":"VIP","status":"pending"}',
            '{"user_id":2,"role_name":"VIP","status":"unknown"}',
            '{"user_id":2,"role_name":"VIP","status":"pending","duration_days":0}',
            '{"user_id":2,"role_name":"VIP","status":"pending","duration_days":true}',
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertIsNone(parse_ticket_metadata("disvip-ticket:" + payload))


if __name__ == "__main__":
    unittest.main()
