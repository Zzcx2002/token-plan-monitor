"""Shared keyring identity constants.

Lives in ``core`` (below every domain package) so plan-side and metered-side
storage can agree on the keyring service name without either domain package
importing the other. Do not move this into ``metered`` or ``core.storage``:
the former recreates the inverted dependency, the latter widens the storage
module's re-export surface.
"""
from __future__ import annotations

#: Keyring service name for all TokenPlanMonitor secrets (plan credentials,
#: per-account AK/SK, metered API keys). Kept as a plain string constant so
#: both storage mixins address the same namespace on every platform.
KEYRING_SERVICE = "TokenPlanMonitor"
