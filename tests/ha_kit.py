"""Home Assistant's test helpers, from whichever kit is installed.

Home Assistant publishes pytest-homeassistant, with a release for each version including betas. The
minimum version these tests pin is older than its first release, so that run uses the community
pytest-homeassistant-custom-component instead. Never install both: their fixtures overlap.
"""

from __future__ import annotations

try:
    from pytest_homeassistant.common import MockConfigEntry, async_capture_events
    from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
except ImportError:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_capture_events,
    )
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

__all__ = ["AiohttpClientMocker", "MockConfigEntry", "async_capture_events"]
