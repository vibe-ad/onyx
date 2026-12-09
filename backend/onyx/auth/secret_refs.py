from typing import Any

from onyx.auth.permissions import has_global_permission
from onyx.db.enums import Permission
from onyx.db.models import User
from onyx.error_handling.error_codes import OnyxErrorCode
from onyx.error_handling.exceptions import OnyxError
from onyx.utils.secret_refs import (
    SecretRefError,
    collect_secret_refs,
    validate_secret_ref,
)


def assert_can_store_secret_refs(
    user: User, new_value: Any, stored_value: Any = None
) -> None:
    """Refuses a write that adds a secret reference unless ``user`` is an admin
    and the reference is enabled and allowed.

    A reference already in ``stored_value`` may be sent back unchanged by
    anyone who may edit the value, so a form that shows it can still be
    saved."""
    new_refs = collect_secret_refs(new_value) - collect_secret_refs(stored_value)
    if not new_refs:
        return
    if not has_global_permission(user, Permission.FULL_ADMIN_PANEL_ACCESS):
        raise OnyxError(
            OnyxErrorCode.ADMIN_ONLY, "Only admins can store secret references."
        )
    for ref in sorted(new_refs):
        try:
            validate_secret_ref(ref)
        except SecretRefError as e:
            raise OnyxError(OnyxErrorCode.INVALID_INPUT, str(e)) from e
