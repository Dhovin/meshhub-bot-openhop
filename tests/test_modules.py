"""Unit tests for Autoresponder, WeatherBot, and NetSessionEngine modules."""

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from openhop_meshhub_bot.hub import BotHub
from openhop_meshhub_bot.modules.autoresponder import BOTS_MENU_MESSAGE


class TestModules(unittest.IsolatedAsyncioTestCase):
    async def test_autoresponder_case_insensitive_keywords_and_hops(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001
            ar = hub.modules["autoresponce"]
            ar.apply_config(
                {
                    "enabled": True,
                    "channels": ["#test"],
                    "keywords": ["PiNg", "TeSt"],
                    "exactMatch": True,
                    "maxHops": 4,
                    "responseTemplate": "@[{sender}] ACK ({hops_label})",
                }
            )

            # Standalone uppercase keyword match with punctuation and hops <= 4
            await ar.on_message(
                {"sender": "Alice", "text": "PING!", "channel": "#test", "hops": 2}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][2], "@[Alice] ACK (2 hops)")

            # Mention prefix with standalone keyword
            await ar.on_message(
                {"sender": "Charlie", "text": "@[MeshHub] tEsT", "channel": "#test", "hops": 0}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[1][2], "@[Charlie] ACK (Direct (0 hops))")

            # Conversational sentence with keyword embedded -> ignored when exactMatch is True
            await ar.on_message(
                {"sender": "Dave", "text": "Can you test this link?", "channel": "#test", "hops": 1}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 2)

            # Conversational extra words -> ignored
            await ar.on_message(
                {"sender": "Eve", "text": "ping check", "channel": "#test", "hops": 1}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 2)

            # Exceeding maxHops -> ignored
            await ar.on_message(
                {"sender": "Bob", "text": "ping", "channel": "#test", "hops": 6}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 2)

            # When exactMatch is False, substring matches work
            ar.apply_config(
                {"enabled": True, "channels": ["#test"], "exactMatch": False, "keywords": ["ping"]}
            )
            await ar.on_message(
                {"sender": "Frank", "text": "ping check", "channel": "#test", "hops": 1}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 3)

    async def test_autoresponder_secret_marco_command(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001
            ar = hub.modules["autoresponce"]
            ar.apply_config(
                {
                    "enabled": True,
                    "channels": ["#test"],
                    "keywords": ["test", "ping"],
                    "exactMatch": True,
                    "maxHops": 4,
                    "responseTemplate": "@[{sender}] ACK ({hops_label})",
                }
            )

            # Exact secret !marco triggers on #test within maxHops (distinct senders)
            await ar.on_message(
                {"sender": "Alice", "text": "!marco", "channel": "#test", "hops": 1}
            )
            await ar.on_message(
                {"sender": "Bob", "text": "!MARCO!", "channel": "#test", "hops": 0}
            )
            await ar.on_message(
                {"sender": "Charlie", "text": "@[MeshHub] !marco", "channel": "#test", "hops": 2}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 3)
            self.assertEqual([item[2] for item in sent], ["Polo", "Polo", "Polo"])
            self.assertEqual(hub._activity[0]["event"], "marco_polo")

            # Missing leading '!' -> ignored
            await ar.on_message(
                {"sender": "Dave", "text": "marco", "channel": "#test", "hops": 1}
            )
            # Extra words around !marco -> ignored
            await ar.on_message(
                {"sender": "Eve", "text": "hey !marco there", "channel": "#test", "hops": 1}
            )
            # Unmonitored channels (#general and #bot) -> ignored
            await ar.on_message(
                {"sender": "Frank", "text": "!marco", "channel": "#general", "hops": 1}
            )
            await ar.on_message(
                {"sender": "Frank2", "text": "!marco", "channel": "#bot", "hops": 1}
            )
            # Exceeding maxHops -> ignored
            await ar.on_message(
                {"sender": "Grace", "text": "!marco", "channel": "#test", "hops": 5}
            )
            # Per-user rate limit suppresses immediate second !marco from Alice
            await ar.on_message(
                {"sender": "Alice", "text": "!marco", "channel": "#test", "hops": 1}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 3)

    async def test_autoresponder_secret_never_command(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001
            ar = hub.modules["autoresponce"]
            ar.apply_config(
                {
                    "enabled": True,
                    "channels": ["#test"],
                    "keywords": ["test", "ping"],
                    "exactMatch": True,
                    "maxHops": 4,
                    "responseTemplate": "@[{sender}] ACK ({hops_label})",
                }
            )

            await ar.on_message(
                {"sender": "User1", "text": "!never", "channel": "#bots", "hops": 1}
            )
            await ar.on_message(
                {"sender": "User2", "text": "!NEVER!", "channel": "#bots", "hops": 0}
            )
            await asyncio.sleep(0.05)
            self.assertEqual([item[1] for item in sent], ["#bots", "#bots"])
            self.assertEqual(
                [item[2] for item in sent],
                [
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                ],
            )
            self.assertEqual(hub._activity[0]["event"], "secret_cmd")

            # Ignored: missing '!', extra text, #test (wrong channel), #bot, #general, hops > maxHops
            for msg in (
                {"sender": "User3", "text": "never", "channel": "#bots", "hops": 1},
                {"sender": "User4", "text": "I would !never do that", "channel": "#bots", "hops": 1},
                {"sender": "User5", "text": "!never", "channel": "#test", "hops": 1},
                {"sender": "User5b", "text": "!never", "channel": "#bot", "hops": 1},
                {"sender": "User6", "text": "!never", "channel": "#general", "hops": 1},
                {"sender": "User7", "text": "!never", "channel": "#bots", "hops": 5},
            ):
                await ar.on_message(msg)
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 2)

    async def test_autoresponder_secret_spongebob_commands(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001
            ar = hub.modules["autoresponce"]
            ar.apply_config(
                {
                    "enabled": True,
                    "channels": ["#test"],
                    "keywords": ["test", "ping"],
                    "exactMatch": True,
                    "maxHops": 4,
                    "responseTemplate": "@[{sender}] ACK ({hops_label})",
                }
            )

            # #bots is auto-provisioned via required_channels while help stays hidden
            self.assertEqual(ar.required_channels(), ["#test", "#bots"])
            self.assertIn("#bots", hub.collect_required_channels())
            self.assertEqual(ar.get_help_segment(), "ACK(#test)")

            clock = {"now": 100.0}
            with patch(
                "openhop_meshhub_bot.modules.autoresponder.time.monotonic",
                side_effect=lambda: clock["now"],
            ):
                # 1. Out-of-order steps when idle are ignored
                for msg in (
                    {"sender": "Idle1", "text": "I can't hear you!", "channel": "#bots", "hops": 1},
                    {"sender": "Idle2", "text": "Who lives in a pineapple under the sea?", "channel": "#bots", "hops": 1},
                    {"sender": "Idle3", "text": "!pineapple", "channel": "#bots", "hops": 1},
                ):
                    await ar.on_message(msg)
                self.assertEqual(len(sent), 0)

                # SpongeBob triggers sent on #test, #bot, or #general are ignored
                for msg in (
                    {"sender": "WrongCh1", "text": "!ready", "channel": "#test", "hops": 1},
                    {"sender": "WrongCh1b", "text": "!ready", "channel": "#bot", "hops": 1},
                    {"sender": "WrongCh2", "text": "Are ya ready, kids?", "channel": "#general", "hops": 1},
                ):
                    await ar.on_message(msg)
                self.assertEqual(len(sent), 0)
                self.assertNotIn("#bots", ar._spongebob_state)

                # 2. Single user completes full 3-step sequence on #bots with 5s per-user SpongeBob cooldown
                await ar.on_message(
                    {"sender": "SingleUser", "text": "Are ya ready, kids?", "channel": "#bots", "hops": 1}
                )
                self.assertIn("#bots", ar._spongebob_state)
                # Within < 5s cooldown (t=102): rate-limited without breaking sequence state
                clock["now"] = 102.0
                await ar.on_message(
                    {"sender": "SingleUser", "text": "I can't hear you!", "channel": "#bots", "hops": 1}
                )
                self.assertEqual(len(sent), 1)
                # At t=105 (5s elapsed): Step 1 succeeds
                clock["now"] = 105.0
                await ar.on_message(
                    {"sender": "SingleUser", "text": "I can't hear you!", "channel": "#bots", "hops": 1}
                )
                self.assertEqual(len(sent), 2)
                # Within < 5s of Step 1 (t=108): rate-limited without breaking state
                clock["now"] = 108.0
                await ar.on_message(
                    {"sender": "SingleUser", "text": "Who lives in a pineapple under the sea?", "channel": "#bots", "hops": 1}
                )
                self.assertEqual(len(sent), 2)
                # At t=110 (5s elapsed after Step 1): Step 2 succeeds
                clock["now"] = 110.0
                await ar.on_message(
                    {"sender": "SingleUser", "text": "Who lives in a pineapple under the sea?", "channel": "#bots", "hops": 1}
                )
                self.assertNotIn("#bots", ar._spongebob_state)
                # Repeating Step 2 after sequence completes is ignored
                clock["now"] = 116.0
                await ar.on_message(
                    {"sender": "SingleUser2", "text": "!pineapple", "channel": "#bots", "hops": 1}
                )
                self.assertEqual([item[1] for item in sent], ["#bots", "#bots", "#bots"])
                self.assertEqual(
                    [item[2] for item in sent],
                    ["Aye, aye, Captain!", "AYE, AYE, CAPTAIN!", "SpongeBob SquarePants!"],
                )
                self.assertEqual(hub._activity[0]["event"], "secret_cmd")

                # 3. Aliases & out-of-order Step 2 while waiting for Step 1 (does not break sequence)
                clock["now"] = 200.0
                await ar.on_message(
                    {"sender": "AliasA", "text": "!ready", "channel": "#bots", "hops": 1}
                )
                # Out-of-order Step 2, wrong channel (#test / #general), non-exact chat & excessive hops ignored
                await ar.on_message(
                    {"sender": "AliasB", "text": "!pineapple", "channel": "#bots", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasC", "text": "Are ya ready for the net?", "channel": "#bots", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasD", "text": "I can't hear you!", "channel": "#test", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasD2", "text": "I can't hear you!", "channel": "#general", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasE", "text": "I can't hear you!", "channel": "#bots", "hops": 5}
                )
                await ar.on_message(
                    {"sender": "AliasB", "text": "I can\u2019t hear you!", "channel": "#bots", "hops": 0}
                )
                await ar.on_message(
                    {"sender": "AliasF", "text": "!pineapple", "channel": "#bots", "hops": 2}
                )
                self.assertEqual(
                    [item[2] for item in sent[3:]],
                    ["Aye, aye, Captain!", "AYE, AYE, CAPTAIN!", "SpongeBob SquarePants!"],
                )

                # Restart with "Are you ready kids" alias + verify non-! words ignored
                clock["now"] = 250.0
                await ar.on_message(
                    {"sender": "AliasG", "text": "ready", "channel": "#bots", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasG", "text": "Are you ready kids", "channel": "#bots", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasH", "text": "i cant hear you", "channel": "#bots", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasI", "text": "pineapple", "channel": "#bots", "hops": 1}
                )
                await ar.on_message(
                    {"sender": "AliasI", "text": "!pineapple", "channel": "#bots", "hops": 1}
                )
                self.assertEqual(len(sent), 9)

                # 4. 2-minute (120.0s) timeout behavior
                # Step 0 at t=1000 -> Step 1 at t=1121 (121s elapsed) expired & resets state
                clock["now"] = 1000.0
                await ar.on_message(
                    {"sender": "TimeoutUser1", "text": "!ready", "channel": "#bots", "hops": 1}
                )
                clock["now"] = 1121.0
                await ar.on_message(
                    {"sender": "TimeoutUser2", "text": "I can't hear you!", "channel": "#bots", "hops": 1}
                )
                self.assertEqual(len(sent), 10)
                self.assertNotIn("#bots", ar._spongebob_state)

                # Step 0 at t=1300 -> Step 1 at t=1400 (refreshes to 1520) -> Step 2 at t=1521 expired
                clock["now"] = 1300.0
                await ar.on_message(
                    {"sender": "TimeoutUser3", "text": "!ready", "channel": "#bots", "hops": 1}
                )
                clock["now"] = 1400.0
                await ar.on_message(
                    {"sender": "TimeoutUser3", "text": "I can't hear you!", "channel": "#bots", "hops": 1}
                )
                clock["now"] = 1521.0
                await ar.on_message(
                    {"sender": "TimeoutUser3", "text": "!pineapple", "channel": "#bots", "hops": 1}
                )
                self.assertEqual(len(sent), 12)
                self.assertNotIn("#bots", ar._spongebob_state)

                # 5. SpongeBob 5s limiter is independent from main 30s hub.user_limiter
                clock["now"] = 2000.0
                await ar.on_message(
                    {"sender": "SharedUser", "text": "test", "channel": "#test", "hops": 1}
                )
                self.assertEqual(len(sent), 13)
                self.assertEqual(sent[12][2], "@[SharedUser] ACK (1 hop)")

                # 1 second later, same user is blocked on main keyword (#test) but can trigger !ready (#bots)
                clock["now"] = 2001.0
                await ar.on_message(
                    {"sender": "SharedUser", "text": "test", "channel": "#test", "hops": 1}
                )
                self.assertEqual(len(sent), 13)
                await ar.on_message(
                    {"sender": "SharedUser", "text": "!ready", "channel": "#bots", "hops": 1}
                )
                self.assertEqual(len(sent), 14)
                self.assertEqual(sent[13][1], "#bots")
                self.assertEqual(sent[13][2], "Aye, aye, Captain!")

    async def test_bots_channel_menu_and_catchall_bang_commands(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001
            ar = hub.modules["autoresponce"]
            ar.apply_config(
                {
                    "enabled": True,
                    "channels": ["#test"],
                    "keywords": ["test", "!ping"],
                    "exactMatch": True,
                    "maxHops": 4,
                    "responseTemplate": "@[{sender}] ACK ({hops_label})",
                }
            )

            expected_menu = (
                "Checkout:\n"
                "#ack - bot autoresponders\n"
                "#net - weekly Saturday net\n"
                "#wx or #weather - weather\n"
                "#bot - Lodestar bot"
            )
            self.assertEqual(BOTS_MENU_MESSAGE, expected_menu)

            # 1. !help on #bots goes through BotHub dispatcher and returns #bots menu (not hub help)
            await hub._dispatch_incoming_message(
                {"sender": "MenuUser1", "text": "!help", "channel": "#bots", "hops": 1}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0], ("channel", "#bots", expected_menu))
            self.assertEqual(hub._activity[0]["event"], "bots_menu")

            # 2. !help on #test returns channel-specific Test Help; DM returns generic hub.generate_help_message()
            generic_help = hub.generate_help_message()
            test_help = hub.generate_help_message(channel="#test")
            await hub._dispatch_incoming_message(
                {"sender": "HelpTestUser", "text": "!help", "channel": "#test", "hops": 1}
            )
            await hub._dispatch_incoming_message(
                {"sender": "HelpDmUser", "text": "!help", "channel": None, "hops": 0}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 3)
            self.assertEqual(sent[1], ("channel", "#test", test_help))
            self.assertEqual(sent[2], ("dm", "HelpDmUser", generic_help))
            self.assertNotEqual(test_help, expected_menu)
            self.assertNotEqual(generic_help, expected_menu)

            # 3. Unknown ! commands catch-all on #bots return the menu
            for sender, txt in (
                ("Catch1", "!foo"),
                ("Catch2", "!ping"),
                ("Catch3", "!menu"),
                ("Catch4", "@[MeshHub] !anything"),
            ):
                await hub._dispatch_incoming_message(
                    {"sender": sender, "text": txt, "channel": "#bots", "hops": 1}
                )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 7)
            for item in sent[3:]:
                self.assertEqual(item, ("channel", "#bots", expected_menu))

            # 4. Known #bots commands (and out-of-order SpongeBob) do NOT trigger the menu
            await hub._dispatch_incoming_message(
                {"sender": "OutOfOrderPineapple", "text": "!pineapple", "channel": "#bots", "hops": 1}
            )
            await hub._dispatch_incoming_message(
                {"sender": "KnownNever", "text": "!never", "channel": "#bots", "hops": 1}
            )
            await hub._dispatch_incoming_message(
                {"sender": "KnownReady", "text": "!ready", "channel": "#bots", "hops": 1}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 9)
            self.assertEqual(sent[7], ("channel", "#bots", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
            self.assertEqual(sent[8], ("channel", "#bots", "Aye, aye, Captain!"))

            # 5. Ignored inputs & guards: casual non-!, bare ! / !!!, unknown !foo on #test, hops > maxHops, 30s rate limit
            for msg in (
                {"sender": "Skip1", "text": "hello there", "channel": "#bots", "hops": 1},
                {"sender": "Skip2", "text": "!", "channel": "#bots", "hops": 1},
                {"sender": "Skip3", "text": "!!!", "channel": "#bots", "hops": 1},
                {"sender": "Skip4", "text": "!foo", "channel": "#test", "hops": 1},
                {"sender": "Skip5", "text": "!foo", "channel": "#bots", "hops": 5},
                {"sender": "MenuUser1", "text": "!menu", "channel": "#bots", "hops": 1},
            ):
                await hub._dispatch_incoming_message(msg)
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 9)

    async def test_weather_bot_bare_zipcode_in_channel_and_default_location(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            wx = hub.modules["weather_bot"]
            self.assertEqual(wx.zip_code, "76131")
            self.assertAlmostEqual(wx.latitude, 32.8998, places=4)
            self.assertAlmostEqual(wx.longitude, -97.3473, places=4)

            with patch.object(
                wx,
                "fetch_forecast_text",
                new=AsyncMock(return_value="Wx 76131:\nToday: ☀️ H:82 L:61"),
            ):
                # 1. Bare 5-digit ZIP code in #weather with no other text
                await wx.on_message(
                    {"sender": "Alice", "text": "76131", "channel": "#weather", "hops": 1}
                )
                await asyncio.sleep(0.05)
                self.assertEqual(len(sent), 1)
                self.assertIn("Wx 76131", sent[0][2])

                # 2. Bare 5-digit ZIP code preceded by MeshCore sender prefix
                await wx.on_message(
                    {
                        "sender": "Unknown-1a2b3c",
                        "text": "Kae39 📡: 76131",
                        "channel": "#weather",
                        "hops": 1,
                    }
                )
                await asyncio.sleep(0.05)
                self.assertEqual(len(sent), 2)
                self.assertIn("Wx 76131", sent[1][2])

    async def test_net_bot_consolidated_meshwars_behavior_on_net_channel(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            self.assertNotIn("meshwars_bot", hub.modules)
            self.assertIn("net_bot", hub.modules)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            net = hub.modules["net_bot"]
            self.assertEqual(net.channel, "#net")
            self.assertEqual(net.day_of_week, "Saturday")
            self.assertEqual(net.time, "18:00")
            self.assertEqual(net.duration, 6.0)
            self.assertEqual(net.keyword, "!checkin")

            await net.start_net_manual()
            self.assertTrue(net.is_active)
            sent.clear()

            # 1. Explicit !CHECKIN (case-insensitive) gets recorded + ACKed
            await net.on_message(
                {
                    "sender": "KI5ABC",
                    "text": "Hello !CHECKIN",
                    "channel": "#net",
                    "hops": 1,
                    "snr": 9.0,
                }
            )
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0], ("channel", "#net", "Welcome KI5ABC, 1 user has checked in."))

            # 2. Regular chat message on #net (without !checkin) does NOT count toward roster
            await net.on_message(
                {
                    "sender": "W5XYZ",
                    "text": "Good evening everyone on the net!",
                    "channel": "#net",
                    "hops": 3,
                    "snr": 4.5,
                }
            )
            self.assertEqual(len(net.participants), 1)
            self.assertEqual(net.checkins, ["KI5ABC"])
            self.assertEqual(len(sent), 1)

            # 3. Duplicate !checkin from KI5ABC (case-insensitive) keeps count 1 and replies "already checked in"
            hub.user_limiter.reset()
            await net.on_message(
                {
                    "sender": "ki5abc",
                    "text": "!checkin",
                    "channel": "#net",
                    "hops": 1,
                    "snr": 9.0,
                }
            )
            self.assertEqual(len(net.participants), 1)
            self.assertEqual(len(sent), 2)
            self.assertEqual(
                sent[1],
                ("channel", "#net", "ki5abc, you have already checked in! (1 user checked in)"),
            )

            # 4. Explicit !checkin from W5XYZ now increments count to 2
            await net.on_message(
                {
                    "sender": "W5XYZ",
                    "text": "!checkin",
                    "channel": "#net",
                    "hops": 3,
                    "snr": 4.5,
                }
            )
            self.assertEqual(len(net.participants), 2)
            self.assertEqual(net.checkins, ["KI5ABC", "W5XYZ"])
            self.assertEqual(len(sent), 3)
            self.assertEqual(sent[2], ("channel", "#net", "Welcome W5XYZ, 2 users have checked in."))
            await net.stop()

            # Simulate restart while net is still within its 6-hour window
            hub2 = BotHub(data_dir=tmpdir)
            net2 = hub2.modules["net_bot"]
            await net2.start()
            self.assertTrue(net2.is_active)
            self.assertEqual(net2.checkins, ["KI5ABC", "W5XYZ"])
            await net2.stop()

    async def test_net_bot_inactive_checkin_replies_with_schedule(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001
            net = hub.modules["net_bot"]
            self.assertTrue(net.enabled)
            self.assertFalse(net.is_active)

            # 1. Exact !checkin while inactive replies with schedule and leaves roster empty
            await net.on_message(
                {"sender": "Alice", "text": "!checkin", "channel": "#net", "hops": 1}
            )
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][0], "channel")
            self.assertEqual(sent[0][1], "#net")
            reply = sent[0][2]
            self.assertIn("@[Alice]", reply)
            self.assertIn("Saturday", reply)
            self.assertIn("18:00", reply)
            self.assertIn("(6h)", reply)
            self.assertLessEqual(len(reply.encode("utf-8")), 135)
            self.assertEqual(net.participants, [])
            self.assertEqual(hub._activity[0]["event"], "net_inactive_checkin")

            # Case-insensitive keyword inside message + emoji in sender name
            await net.on_message(
                {"sender": "Dhovin 🛻", "text": "Hey !CHECKIN", "channel": "#net", "hops": 0}
            )
            self.assertEqual(len(sent), 2)
            self.assertIn("@[Dhovin 🛻]", sent[1][2])
            self.assertIn("Saturday", sent[1][2])
            self.assertIn("18:00", sent[1][2])
            self.assertLessEqual(len(sent[1][2].encode("utf-8")), 135)
            self.assertEqual(net.participants, [])

            # 2. Regular non-keyword chat on #net while inactive produces no reply
            await net.on_message(
                {"sender": "Bob", "text": "Just chatting on net", "channel": "#net", "hops": 1}
            )
            # 3. !checkin on other channels, Public (0), or DM produces no reply
            for msg in (
                {"sender": "C1", "text": "!checkin", "channel": "#test", "hops": 1},
                {"sender": "C2", "text": "!checkin", "channel": 0, "hops": 1},
                {"sender": "C3", "text": "!checkin", "channel": "#random", "hops": 1},
                {"sender": "C4", "text": "!checkin", "channel": None, "hops": 0},
            ):
                await net.on_message(msg)
            self.assertEqual(len(sent), 2)

            # 4. Per-user rate limit suppresses immediate repeat from Alice
            await net.on_message(
                {"sender": "Alice", "text": "!checkin", "channel": "#net", "hops": 1}
            )
            self.assertEqual(len(sent), 2)

            # 5. Disabled and inactive net ignores !checkin on #net
            net.apply_config({**net.config, "enabled": False})
            await net.on_message(
                {"sender": "Eve", "text": "!checkin", "channel": "#net", "hops": 1}
            )
            self.assertEqual(len(sent), 2)

            # 6. Custom template with {time_12h}, {day}, {tz}, {duration}, {channel}, {keyword}
            net.apply_config(
                {
                    **net.config,
                    "enabled": True,
                    "inactive_checkin_template": (
                        "@[{sender}] {channel} {keyword} opens {day} {time_12h} {tz} for {duration}h."
                    ),
                }
            )
            hub.user_limiter.reset()
            await net.on_message(
                {"sender": "Frank", "text": "!checkin", "channel": "#net", "hops": 1}
            )
            self.assertEqual(len(sent), 3)
            self.assertIn("@[Frank] #net !checkin opens Saturday 6:00 PM ", sent[2][2])
            self.assertIn("for 6h.", sent[2][2])
            self.assertEqual(net.participants, [])

            # 7. Active net checks user in normally; after stopping, off-hours reply resumes
            await net.start_net_manual()
            sent.clear()
            hub.user_limiter.reset()
            await net.on_message(
                {"sender": "Grace", "text": "!checkin", "channel": "#net", "hops": 1}
            )
            self.assertEqual(net.checkins, ["Grace"])
            self.assertEqual(sent[0][2], "Welcome Grace, 1 user has checked in.")

            await net.stop_net_manual(broadcast=False)
            sent.clear()
            hub.user_limiter.reset()
            await net.on_message(
                {"sender": "Grace", "text": "!checkin", "channel": "#net", "hops": 1}
            )
            self.assertEqual(len(sent), 1)
            self.assertIn("@[Grace] #net !checkin opens Saturday 6:00 PM ", sent[0][2])
            await net.stop()

    async def test_weather_seen_alerts_persisted_across_restart(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            wx = hub.modules["weather_bot"]

            future_iso = (datetime.now(ZoneInfo("UTC")) + timedelta(hours=3)).isoformat()
            fake_nws_response = {
                "features": [
                    {
                        "id": "urn:oid:2.49.0.1.840.0.test-alert-1",
                        "properties": {
                            "identifier": "alert-1",
                            "event": "Tornado Warning",
                            "severity": "Extreme",
                            "certainty": "Observed",
                            "areaDesc": "Tarrant County, TX",
                            "onset": datetime.now(ZoneInfo("UTC")).isoformat(),
                            "expires": future_iso,
                            "headline": "Take shelter now",
                        },
                    }
                ]
            }

            with patch(
                "openhop_meshhub_bot.modules.weather.fetch_nws_json",
                new=AsyncMock(return_value=fake_nws_response),
            ):
                res1 = await wx.check_alerts_now()
                self.assertEqual(res1["new_broadcasted"], 1)
                self.assertEqual(len(sent), 1)

                # Simulate service restart -> alert-1 must NOT be re-broadcasted!
                hub2 = BotHub(data_dir=tmpdir)
                hub2.tx_queue._send_fn = capture_send
                wx2 = hub2.modules["weather_bot"]
                res2 = await wx2.check_alerts_now()
                self.assertEqual(res2["new_broadcasted"], 0)
                self.assertEqual(len(sent), 1)

    async def test_weather_wind_emojis_precip_chance_and_compressed_forecast(self):
        from openhop_meshhub_bot.modules.weather import (
            extract_precip_chance,
            format_compressed_forecast,
            format_wind_info,
            get_wind_emoji,
        )

        self.assertEqual(get_wind_emoji(0), "🌬️")
        self.assertEqual(get_wind_emoji(4.9), "🌬️")
        self.assertEqual(get_wind_emoji(5), "💨")
        self.assertEqual(get_wind_emoji(15), "💨")
        self.assertEqual(get_wind_emoji(20), "💨")
        self.assertEqual(get_wind_emoji(21), "🌪️")

        self.assertEqual(format_wind_info("3 mph", "S"), "🌬️S 3mph")
        self.assertEqual(format_wind_info("5 to 15 mph", "SSE"), "💨SSE 5-15mph")
        self.assertEqual(format_wind_info("15 to 25 mph", "NW"), "🌪️NW 15-25mph")

        self.assertEqual(
            extract_precip_chance({"probabilityOfPrecipitation": {"value": 60}}), 60
        )

        periods = [
            {
                "name": "Today",
                "startTime": "2026-07-01T12:00:00-05:00",
                "isDaytime": True,
                "temperature": 85,
                "shortForecast": "Partly Cloudy",
                "windDirection": "S",
                "windSpeed": "10 to 15 mph",
                "probabilityOfPrecipitation": {"value": 10},
            },
            {
                "name": "Tonight",
                "startTime": "2026-07-01T18:00:00-05:00",
                "isDaytime": False,
                "temperature": 69,
                "shortForecast": "Clear",
                "windDirection": "S",
                "windSpeed": "5 mph",
                "probabilityOfPrecipitation": {"value": 15},
            },
            {
                "name": "Thursday",
                "startTime": "2026-07-02T06:00:00-05:00",
                "isDaytime": True,
                "temperature": 82,
                "shortForecast": "Thunderstorms",
                "windDirection": "SSE",
                "windSpeed": "5 to 15 mph",
                "probabilityOfPrecipitation": {"value": 40},
            },
            {
                "name": "Thursday Night",
                "startTime": "2026-07-02T18:00:00-05:00",
                "isDaytime": False,
                "temperature": 69,
                "shortForecast": "Showers",
                "windDirection": "SSE",
                "windSpeed": "10 mph",
                "probabilityOfPrecipitation": {"value": 70},
            },
            {
                "name": "Friday",
                "startTime": "2026-07-03T06:00:00-05:00",
                "isDaytime": True,
                "temperature": 86,
                "shortForecast": "Storms",
                "windDirection": "NW",
                "windSpeed": "15 to 25 mph",
                "probabilityOfPrecipitation": {"value": 25},
            },
        ]
        msg = format_compressed_forecast("76246", periods)
        self.assertLessEqual(len(msg.encode("utf-8")), 130)
        lines = msg.splitlines()
        self.assertEqual(lines[0], "Wx 76246:")
        # 2 rainy days exceed 130 B with full ranges, triggering Stage 1 (~top speed)
        self.assertIn("💨S ~15mph", lines[1])
        self.assertNotIn("💧", lines[1])  # max precip 15% < 20%
        self.assertIn("💧70%", lines[2])   # max(40, 70) >= 20%
        self.assertIn("💨SSE ~15mph", lines[2])
        self.assertIn("💧25%", lines[3])
        self.assertIn("🌪️NW ~25mph", lines[3])

    async def test_weather_live_conditions_now_and_wind_commands(self):
        from openhop_meshhub_bot.modules.weather import format_current_conditions

        # Direct formatter checks: observation station + wind_only + hourly fallback
        obs_now = format_current_conditions(
            "76131",
            "KAFW",
            {
                "temperature": {"value": 25.0, "unitCode": "wmoUnit:degC"},
                "relativeHumidity": {"value": 50},
                "windSpeed": {"value": 16.09, "unitCode": "wmoUnit:km_h-1"},
                "windGust": {"value": 35.4, "unitCode": "wmoUnit:km_h-1"},
                "windDirection": {"value": 180},
                "textDescription": "Partly Cloudy",
            },
        )
        self.assertIn("Now 76131 (KAFW):", obs_now)
        self.assertIn("77°F", obs_now)
        self.assertIn("RH:50%", obs_now)
        self.assertIn("🌪️S 10mph (G22)", obs_now)

        obs_wind = format_current_conditions(
            "76131",
            "KAFW",
            {
                "windSpeed": {"value": 16.09, "unitCode": "wmoUnit:km_h-1"},
                "windDirection": {"value": 180},
            },
            wind_only=True,
        )
        self.assertEqual(obs_wind, "Wind 76131 (KAFW): 💨S 10mph")

        hourly_now = format_current_conditions(
            "76246",
            "",
            None,
            {
                "temperature": 81,
                "temperatureUnit": "F",
                "shortForecast": "Sunny",
                "windSpeed": "5 mph",
                "windDirection": "NW",
            },
        )
        self.assertEqual(hourly_now, "Now 76246: ☀️ 81°F 💨NW 5mph")

        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001
            wx = hub.modules["weather_bot"]

            async def fake_resolve(zip_code, user_agent=""):
                return {"lat": 32.8998, "lon": -97.3473, "displayName": zip_code}

            async def fake_live(zipcode, lat, lon, *, wind_only=False):
                prefix = "Wind" if wind_only else "Now"
                return f"{prefix} {zipcode}: 🌡️78°F RH:52% 💨S 12mph Clear"

            with (
                patch("openhop_meshhub_bot.modules.weather.resolve_us_zip", side_effect=fake_resolve),
                patch.object(wx, "fetch_live_conditions", side_effect=fake_live),
            ):
                await hub._dispatch_incoming_message(
                    {"sender": "WxUser1", "text": "!now", "channel": "#weather", "hops": 1}
                )
                await hub._dispatch_incoming_message(
                    {"sender": "WxUser2", "text": "!wind 76246", "channel": "#weather", "hops": 1}
                )
                # Unmonitored channel & Public '0' must be ignored
                await hub._dispatch_incoming_message(
                    {"sender": "WxUser3", "text": "!now", "channel": "#general", "hops": 1}
                )
                await hub._dispatch_incoming_message(
                    {"sender": "WxUser4", "text": "!now", "channel": 0, "hops": 1}
                )
                await asyncio.sleep(0.05)

            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[0], ("channel", "#weather", "Now 76131: 🌡️78°F RH:52% 💨S 12mph Clear"))
            self.assertEqual(sent[1], ("channel", "#weather", "Wind 76246: 🌡️78°F RH:52% 💨S 12mph Clear"))

    async def test_channel_specific_help_monitored_enforcement_and_net_status(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            hub.tx_queue.min_interval_seconds = 0.001

            # Channel-specific !help on #weather, #net, #test
            await hub._dispatch_incoming_message(
                {"sender": "U_wx", "text": "!help", "channel": "#weather", "hops": 1}
            )
            await hub._dispatch_incoming_message(
                {"sender": "U_net", "text": "!help", "channel": "#net", "hops": 1}
            )
            await hub._dispatch_incoming_message(
                {"sender": "U_net_status", "text": "!net", "channel": "#net", "hops": 1}
            )
            # Public (0) and unmonitored (#random) ignored for both !help and !net
            await hub._dispatch_incoming_message(
                {"sender": "U_pub", "text": "!help", "channel": 0, "hops": 1}
            )
            await hub._dispatch_incoming_message(
                {"sender": "U_rand", "text": "!net", "channel": "#random", "hops": 1}
            )
            await asyncio.sleep(0.05)

            self.assertEqual(len(sent), 3)
            self.assertIn("Wx Help:", sent[0][2])
            self.assertIn("!now", sent[0][2])
            self.assertIn("Net Help:", sent[1][2])
            self.assertIn("!checkin", sent[1][2])
            self.assertIn("!net", sent[1][2])
            self.assertIn("Net (#net):", sent[2][2])
            self.assertIn("Next:", sent[2][2])

            # Custom core.helpChannels restricts !help to configured channel(s) (#bots still uses menu)
            hub.config["core"]["helpChannels"] = ["#weather"]
            sent.clear()
            await hub._dispatch_incoming_message(
                {"sender": "U_wx2", "text": "!help", "channel": "#weather", "hops": 1}
            )
            await hub._dispatch_incoming_message(
                {"sender": "U_test2", "text": "!help", "channel": "#test", "hops": 1}
            )
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][1], "#weather")
            self.assertIn("Wx Help:", sent[0][2])

    async def test_weather_forecast_styles_custom_template_and_daily_toggle(self):
        from openhop_meshhub_bot.mesh.text import split_to_byte_chunks
        from openhop_meshhub_bot.modules.weather import (
            format_compressed_forecast,
            render_custom_forecast_template,
        )

        # Realistic 76131 dry forecast (with two 🌪️ emojis that previously split at 132 B)
        periods_76131 = [
            {
                "name": "Today",
                "startTime": "2026-12-23T06:00:00-06:00",
                "isDaytime": True,
                "temperature": 44,
                "temperatureUnit": "F",
                "shortForecast": "Partly Sunny",
                "windDirection": "NW",
                "windSpeed": "20 to 25 mph",
                "probabilityOfPrecipitation": {"value": 0},
            },
            {
                "name": "Tonight",
                "startTime": "2026-12-23T18:00:00-06:00",
                "isDaytime": False,
                "temperature": 27,
                "temperatureUnit": "F",
                "shortForecast": "Clear",
                "windDirection": "NW",
                "windSpeed": "10 mph",
                "probabilityOfPrecipitation": {"value": 0},
            },
            {
                "name": "Thursday",
                "startTime": "2026-12-24T06:00:00-06:00",
                "isDaytime": True,
                "temperature": 50,
                "temperatureUnit": "F",
                "shortForecast": "Mostly Sunny",
                "windDirection": "W",
                "windSpeed": "5 to 15 mph",
                "probabilityOfPrecipitation": {"value": 0},
            },
            {
                "name": "Thursday Night",
                "startTime": "2026-12-24T18:00:00-06:00",
                "isDaytime": False,
                "temperature": 31,
                "temperatureUnit": "F",
                "shortForecast": "Clear",
                "windDirection": "W",
                "windSpeed": "5 mph",
                "probabilityOfPrecipitation": {"value": 0},
            },
            {
                "name": "Friday",
                "startTime": "2026-12-25T06:00:00-06:00",
                "isDaytime": True,
                "temperature": 63,
                "temperatureUnit": "F",
                "shortForecast": "Sunny",
                "windDirection": "SSW",
                "windSpeed": "10 to 25 mph",
                "probabilityOfPrecipitation": {"value": 0},
            },
            {
                "name": "Friday Night",
                "startTime": "2026-12-25T18:00:00-06:00",
                "isDaytime": False,
                "temperature": 43,
                "temperatureUnit": "F",
                "shortForecast": "Clear",
                "windDirection": "SSW",
                "windSpeed": "10 mph",
                "probabilityOfPrecipitation": {"value": 0},
            },
        ]

        # Option 1: Classic (No Wind)
        opt1 = format_compressed_forecast("76131", periods_76131, style="no_wind")
        self.assertEqual(
            opt1,
            "Wx 76131:\nToday: 🌤️ H:44 L:27\nThu: 🌤️ H:50 L:31\nFri: ☀️ H:63 L:43",
        )
        self.assertEqual(len(split_to_byte_chunks(opt1, 130)), 1)

        # Option 2: Compact with Wind — fits in 1 single 130-byte broadcast even with two 🌪️ emojis!
        opt2 = format_compressed_forecast("76131", periods_76131, style="compact_wind")
        self.assertEqual(
            opt2,
            "Wx 76131:\nToday: 🌤️ 44/27 🌪️NW 20-25mph\nThu: 🌤️ 50/31 💨W 5-15mph\nFri: ☀️ 63/43 🌪️SSW 10-25mph",
        )
        self.assertLessEqual(len(opt2.encode("utf-8")), 130)
        self.assertEqual(len(split_to_byte_chunks(opt2, 130)), 1)

        # Single-period edge cases (daytime-only / nighttime-only) avoid dangling '/'
        day_only = [periods_76131[0]]
        night_only = [periods_76131[1]]
        self.assertEqual(
            format_compressed_forecast("76131", day_only, style="compact_wind"),
            "Wx 76131:\nToday: 🌤️ H:44 🌪️NW 20-25mph",
        )
        self.assertEqual(
            format_compressed_forecast("76131", night_only, style="compact_wind"),
            "Wx 76131:\nToday: ☀️ L:27 💨NW 10mph",
        )

        # Option 3: Custom template tags & whitespace collapsing
        custom = render_custom_forecast_template(
            "{city} ({zip}):\n{d1_name}: {d1_emoji} {d1_temps} {d1_precip} {d1_wind}\n{d2_name}: {d2_hl}",
            "76131",
            periods_76131,
            zipcode="76131",
            city="Fort Worth, TX",
        )
        self.assertEqual(
            custom,
            "Fort Worth, TX (76131):\nToday: 🌤️ 44/27 🌪️NW 20-25mph\nThu: H:50 L:31",
        )

        # Summary block tags + legacy period-0 tags + blank fallback
        summary = render_custom_forecast_template(
            "Forecast {location} ({period} {temp} {short}):\n{days_no_wind}",
            "76131",
            periods_76131,
        )
        self.assertIn("Forecast 76131 (Today 44F Partly Sunny):", summary)
        self.assertIn("Today: 🌤️ H:44 L:27", summary)
        self.assertEqual(
            render_custom_forecast_template("   ", "76131", periods_76131),
            opt2,
        )

        # WeatherBotModule dispatch + dailyForecastEnabled toggle
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = BotHub(data_dir=tmpdir)
            sent = []

            async def capture_send(target_type, target, text):
                sent.append((target_type, target, text))
                return {"ok": True}

            hub.tx_queue._send_fn = capture_send
            wx = hub.modules["weather_bot"]
            wx.cached_forecast_url = "https://api.weather.gov/gridpoints/FWD/1,1/forecast"

            with patch(
                "openhop_meshhub_bot.modules.weather.fetch_nws_json",
                new=AsyncMock(return_value={"properties": {"periods": periods_76131}}),
            ):
                wx.apply_config({**wx.config, "forecastStyle": "no_wind", "dailyForecastEnabled": False})
                wx._schedule_daily_alarm()
                self.assertIsNone(wx._unschedule_alarm)
                self.assertEqual(await wx.fetch_forecast_text(), opt1)

                # Manual broadcast_now() still transmits even when dailyForecastEnabled is False
                await wx.broadcast_now()
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0][2], opt1)

                wx.apply_config(
                    {
                        **wx.config,
                        "forecastStyle": "custom",
                        "forecastTemplate": "Hi {city}: {d1_temps} {d1_wind}",
                    }
                )
                self.assertEqual(
                    await wx.fetch_forecast_text(),
                    "Hi Fort Worth, TX: 44/27 🌪️NW 20-25mph",
                )

                rt = wx.get_runtime_state()
                self.assertFalse(rt["dailyForecastEnabled"])
                self.assertEqual(rt["forecastStyle"], "custom")
                self.assertEqual(rt["forecastTemplate"], "Hi {city}: {d1_temps} {d1_wind}")

    async def test_weather_smart_auto_compacting_rainy_forecasts(self):
        from openhop_meshhub_bot.mesh.text import split_to_byte_chunks
        from openhop_meshhub_bot.modules.weather import (
            format_compressed_forecast,
            format_wind_info,
            render_custom_forecast_template,
        )

        # Direct format_wind_info checks
        self.assertEqual(format_wind_info("20 to 25 mph", "NW"), "🌪️NW 20-25mph")
        self.assertEqual(
            format_wind_info("20 to 25 mph", "NW", compact_range=True, include_unit=True),
            "🌪️NW ~25mph",
        )
        self.assertEqual(
            format_wind_info("20 to 25 mph", "NW", compact_range=True, include_unit=False),
            "🌪️NW ~25",
        )
        self.assertEqual(
            format_wind_info("10 mph", "N", compact_range=True, include_unit=True),
            "💨N 10mph",
        )

        def make_periods(pops, winds, descs):
            dates = [
                ("2026-12-23", "Today", "Tonight"),
                ("2026-12-24", "Thursday", "Thursday Night"),
                ("2026-12-25", "Friday", "Friday Night"),
            ]
            out = []
            for (d_str, day_n, night_n), pop, (w_spd, w_dir), desc in zip(dates, pops, winds, descs):
                out.append(
                    {
                        "name": day_n,
                        "startTime": f"{d_str}T06:00:00-06:00",
                        "isDaytime": True,
                        "temperature": 44,
                        "temperatureUnit": "F",
                        "shortForecast": desc,
                        "windDirection": w_dir,
                        "windSpeed": w_spd,
                        "probabilityOfPrecipitation": {"value": pop},
                    }
                )
                out.append(
                    {
                        "name": night_n,
                        "startTime": f"{d_str}T18:00:00-06:00",
                        "isDaytime": False,
                        "temperature": 27,
                        "temperatureUnit": "F",
                        "shortForecast": "Clear",
                        "windDirection": w_dir,
                        "windSpeed": "5 mph",
                        "probabilityOfPrecipitation": {"value": 0},
                    }
                )
            return out

        # 1. Dry / 1 rainy day stays in normal range format (20-25mph, keeps 💧)
        p_rain1 = make_periods(
            [80, 0, 0],
            [("20 to 25 mph", "NW"), ("5 to 15 mph", "W"), ("10 to 25 mph", "SSW")],
            ["Thunderstorms", "Mostly Sunny", "Sunny"],
        )
        m_rain1 = format_compressed_forecast("76131", p_rain1, style="compact_wind")
        self.assertIn("💧80%", m_rain1)
        self.assertIn("🌪️NW 20-25mph", m_rain1)
        self.assertLessEqual(len(m_rain1.encode("utf-8")), 130)

        # 2. 2 rainy days triggers Stage 1 (~25mph, keeps 💧 and mph)
        p_rain2 = make_periods(
            [80, 40, 0],
            [("20 to 25 mph", "NW"), ("5 to 15 mph", "W"), ("10 to 25 mph", "SSW")],
            ["Thunderstorms", "Showers", "Sunny"],
        )
        m_rain2 = format_compressed_forecast("76131", p_rain2, style="compact_wind")
        self.assertIn("💧80%", m_rain2)
        self.assertIn("💧40%", m_rain2)
        self.assertIn("~25mph", m_rain2)
        self.assertIn("~15mph", m_rain2)
        self.assertNotIn("20-25mph", m_rain2)
        self.assertLessEqual(len(m_rain2.encode("utf-8")), 130)
        self.assertEqual(len(split_to_byte_chunks(m_rain2, 130)), 1)

        # 3. 3 rainy days triggers Stage 2 (~25 without mph, still keeps 💧)
        p_rain3 = make_periods(
            [80, 40, 60],
            [("20 to 25 mph", "NW"), ("5 to 15 mph", "W"), ("10 to 25 mph", "SSW")],
            ["Thunderstorms", "Showers", "Thunderstorms"],
        )
        m_rain3 = format_compressed_forecast("76131", p_rain3, style="compact_wind")
        self.assertIn("💧80%", m_rain3)
        self.assertIn("💧40%", m_rain3)
        self.assertIn("💧60%", m_rain3)
        self.assertIn("~25", m_rain3)
        self.assertNotIn("mph", m_rain3)
        self.assertLessEqual(len(m_rain3.encode("utf-8")), 130)
        self.assertEqual(len(split_to_byte_chunks(m_rain3, 130)), 1)

        # 4. Extreme 3-day worst case (100% rain + 3-letter dirs + three 🌪️) triggers Stage 3 (drops 💧)
        p_extreme = make_periods(
            [100, 100, 100],
            [("20 to 25 mph", "SSW"), ("15 to 25 mph", "WNW"), ("15 to 25 mph", "NNW")],
            ["Thunderstorms", "Thunderstorms", "Thunderstorms"],
        )
        m_extreme = format_compressed_forecast("76131", p_extreme, style="compact_wind")
        self.assertNotIn("💧", m_extreme)
        self.assertNotIn("mph", m_extreme)
        self.assertIn("100%", m_extreme)
        self.assertIn("~25", m_extreme)
        self.assertLessEqual(len(m_extreme.encode("utf-8")), 130)
        self.assertEqual(len(split_to_byte_chunks(m_extreme, 130)), 1)

        # 5. Option 3 custom template exposes {d1_wind_short}
        custom_short = render_custom_forecast_template(
            "{d1_name}: {d1_wind_short}", "76131", p_rain1
        )
        self.assertEqual(custom_short, "Today: 🌪️NW ~25mph")


if __name__ == "__main__":
    unittest.main()
