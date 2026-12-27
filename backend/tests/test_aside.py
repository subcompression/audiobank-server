import asyncio
import os
from concurrent.futures.process import BrokenProcessPool

import pytest

from app.services.aside import Aside


async def _crash():
    aside = Aside()
    try:
        assert await aside.run(os.path.basename, "a/b") == "b"
        with pytest.raises(BrokenProcessPool):
            await aside.run(os._exit, 3)
        assert await aside.run(os.path.basename, "a/c") == "c"
    finally:
        aside.close()


def test_a_crash_stays_in_its_own_process():
    asyncio.run(_crash())
