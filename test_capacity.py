import asyncio
import unittest
from capacity import Admission, Busy


class CapacityTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_timeout_cancel_and_reuse(self):
        gate = Admission(1, 1, 0.05)
        async def enter():
            async with gate.slot():
                return True
        async with gate.slot():
            waiting = asyncio.create_task(enter())
            await asyncio.sleep(0)
            with self.assertRaises(Busy):
                await enter()
            waiting.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiting
            with self.assertRaises(Busy):
                await enter()
        self.assertTrue(await enter())
        self.assertEqual(gate.rejected, 2)
        self.assertEqual(gate.pending, 0)
