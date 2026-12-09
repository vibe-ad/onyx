"""Secret references resolve only when enabled and inside the allowlist, and
their errors never contain a secret."""

import json
import os
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from onyx.auth.secret_refs import assert_can_store_secret_refs
from onyx.db.credentials import backend_update_credential_json
from onyx.db.models import Credential
from onyx.error_handling.error_codes import OnyxErrorCode
from onyx.error_handling.exceptions import OnyxError
from onyx.utils import secret_refs
from onyx.utils.secret_refs import (
    SecretRefError,
    collect_secret_refs,
    resolve_secret_refs,
    validate_secret_ref,
)
from onyx.utils.sensitive import SensitiveValue

_SECRET = "s3cr3t-value-0123456789"
_ENV_NAME = "ONYX_SECRET_REF_TEST_TOKEN"
_ENV_REF = f"secretref:env:{_ENV_NAME}"


@pytest.fixture
def secret_dir(tmp_path: Path) -> Generator[Path, None, None]:
    directory = tmp_path / "secret-refs"
    directory.mkdir()
    with (
        patch.object(secret_refs, "ENABLE_SECRET_REFS", True),
        patch.object(secret_refs, "SECRET_REF_FILE_DIR", str(directory)),
        patch.dict(os.environ, {_ENV_NAME: _SECRET}),
    ):
        yield directory


def _assert_no_secret(error: BaseException) -> None:
    assert _SECRET not in str(error)


@pytest.mark.usefixtures("secret_dir")
class TestResolve:
    def test_env_ref(self) -> None:
        assert resolve_secret_refs(_ENV_REF) == _SECRET

    def test_file_ref_strips_one_trailing_newline(self, secret_dir: Path) -> None:
        (secret_dir / "token").write_text(f"{_SECRET}\n\n")
        assert (
            resolve_secret_refs(f"secretref:file:{secret_dir}/token") == f"{_SECRET}\n"
        )

    def test_file_ref_strips_crlf(self, secret_dir: Path) -> None:
        (secret_dir / "token").write_bytes(f"{_SECRET}\r\n".encode())
        assert resolve_secret_refs(f"secretref:file:{secret_dir}/token") == _SECRET

    def test_nested_json(self, secret_dir: Path) -> None:
        (secret_dir / "key.pem").write_text("PEM")
        value: dict[str, Any] = {
            "plain": "keep",
            "count": 3,
            "nested": {
                "token": _ENV_REF,
                "list": ["a", f"secretref:file:{secret_dir}/key.pem"],
            },
        }
        resolved = resolve_secret_refs(value)
        assert resolved == {
            "plain": "keep",
            "count": 3,
            "nested": {"token": _SECRET, "list": ["a", "PEM"]},
        }
        # The input is left as stored.
        assert value["nested"]["token"] == _ENV_REF

    def test_value_without_refs_is_returned_as_is(self) -> None:
        value = {"token": "literal"}
        assert resolve_secret_refs(value) is value

    def test_collect(self) -> None:
        assert collect_secret_refs({"a": _ENV_REF, "b": ["x", _ENV_REF], "c": 1}) == {
            _ENV_REF
        }


@pytest.mark.usefixtures("secret_dir")
class TestRejected:
    def test_disabled(self) -> None:
        with (
            patch.object(secret_refs, "ENABLE_SECRET_REFS", False),
            pytest.raises(SecretRefError, match="disabled") as error,
        ):
            resolve_secret_refs(_ENV_REF)
        _assert_no_secret(error.value)

    @pytest.mark.parametrize(
        "ref",
        [
            "secretref:env:POSTGRES_PASSWORD",
            "secretref:env:ONYX_SECRET_REF_",
            "secretref:env:ONYX_SECRET_REF_BAD-NAME",
            "secretref:unknown:anything",
            "secretref:",
        ],
    )
    def test_env_names_outside_the_allowlist(self, ref: str) -> None:
        with pytest.raises(SecretRefError):
            resolve_secret_refs(ref)

    def test_file_outside_the_directory(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside"
        outside.write_text(_SECRET)
        with pytest.raises(SecretRefError, match="not allowed") as error:
            resolve_secret_refs(f"secretref:file:{outside}")
        _assert_no_secret(error.value)

    def test_path_traversal(self, secret_dir: Path, tmp_path: Path) -> None:
        (tmp_path / "outside").write_text(_SECRET)
        with pytest.raises(SecretRefError, match="not allowed"):
            resolve_secret_refs(f"secretref:file:{secret_dir}/../outside")

    def test_symlink_escape(self, secret_dir: Path, tmp_path: Path) -> None:
        (tmp_path / "outside").write_text(_SECRET)
        (secret_dir / "link").symlink_to(tmp_path / "outside")
        with pytest.raises(SecretRefError, match="not allowed"):
            resolve_secret_refs(f"secretref:file:{secret_dir}/link")

    def test_relative_path(self) -> None:
        with pytest.raises(SecretRefError, match="absolute"):
            resolve_secret_refs("secretref:file:token")

    def test_directory_itself(self, secret_dir: Path) -> None:
        with pytest.raises(SecretRefError, match="not allowed"):
            resolve_secret_refs(f"secretref:file:{secret_dir}")

    def test_missing_env(self) -> None:
        with pytest.raises(SecretRefError, match="ONYX_SECRET_REF_MISSING"):
            resolve_secret_refs("secretref:env:ONYX_SECRET_REF_MISSING")

    def test_empty_env(self) -> None:
        with (
            patch.dict(os.environ, {"ONYX_SECRET_REF_EMPTY": ""}),
            pytest.raises(SecretRefError, match="no value"),
        ):
            resolve_secret_refs("secretref:env:ONYX_SECRET_REF_EMPTY")

    def test_missing_file(self, secret_dir: Path) -> None:
        ref = f"secretref:file:{secret_dir}/missing"
        with pytest.raises(SecretRefError, match="cannot be read") as error:
            resolve_secret_refs(ref)
        assert ref in str(error.value)

    def test_validate_does_not_read_the_secret(self, secret_dir: Path) -> None:
        validate_secret_ref(f"secretref:file:{secret_dir}/not-yet-mounted")


@pytest.mark.usefixtures("secret_dir")
class TestSensitiveValue:
    def _value(self, stored: Any, resolve: bool) -> SensitiveValue:
        is_json = isinstance(stored, dict)
        raw = json.dumps(stored) if is_json else stored
        return SensitiveValue(
            encrypted_bytes=raw.encode(),
            decrypt_fn=lambda data: data.decode(),
            is_json=is_json,
            resolve_secret_refs=resolve,
        )

    def test_resolves_only_unmasked_reads(self) -> None:
        value = self._value({"token": _ENV_REF}, resolve=True)
        assert value.get_value(apply_mask=False) == {"token": _SECRET}
        assert value.get_stored_value() == {"token": _ENV_REF}
        masked = value.get_value(apply_mask=True)
        assert _SECRET[:4] not in json.dumps(masked)

    def test_off_by_default(self) -> None:
        value = self._value(_ENV_REF, resolve=False)
        assert value.get_value(apply_mask=False) == _ENV_REF

    def test_rotation_needs_no_new_object(self) -> None:
        value = self._value(_ENV_REF, resolve=True)
        assert value.get_value(apply_mask=False) == _SECRET
        with patch.dict(os.environ, {_ENV_NAME: "rotated"}):
            assert value.get_value(apply_mask=False) == "rotated"

    def test_equality_uses_stored_value(self) -> None:
        with_ref = self._value(_ENV_REF, resolve=True)
        literal = self._value(_SECRET, resolve=True)
        assert with_ref != literal


class TestStoreGate:
    @pytest.fixture
    def admin(self) -> Generator[None, None, None]:
        with patch("onyx.auth.secret_refs.has_global_permission", return_value=True):
            yield

    @pytest.fixture
    def non_admin(self) -> Generator[None, None, None]:
        with patch("onyx.auth.secret_refs.has_global_permission", return_value=False):
            yield

    @pytest.mark.usefixtures("secret_dir", "non_admin")
    def test_non_admin_cannot_add_a_ref(self) -> None:
        with pytest.raises(OnyxError) as error:
            assert_can_store_secret_refs(MagicMock(), {"token": _ENV_REF})
        assert error.value.error_code is OnyxErrorCode.ADMIN_ONLY

    @pytest.mark.usefixtures("secret_dir", "non_admin")
    def test_non_admin_can_keep_a_stored_ref(self) -> None:
        assert_can_store_secret_refs(
            MagicMock(), {"token": _ENV_REF, "user": "new"}, {"token": _ENV_REF}
        )

    @pytest.mark.usefixtures("secret_dir", "non_admin")
    def test_values_without_refs_pass(self) -> None:
        assert_can_store_secret_refs(MagicMock(), {"token": "literal"})

    @pytest.mark.usefixtures("secret_dir", "admin")
    def test_admin_can_add_an_allowed_ref(self) -> None:
        assert_can_store_secret_refs(MagicMock(), {"token": _ENV_REF})

    @pytest.mark.usefixtures("secret_dir", "admin")
    def test_admin_cannot_add_a_ref_outside_the_allowlist(self) -> None:
        with pytest.raises(OnyxError) as error:
            assert_can_store_secret_refs(
                MagicMock(), {"token": "secretref:env:POSTGRES_PASSWORD"}
            )
        assert error.value.error_code is OnyxErrorCode.INVALID_INPUT

    @pytest.mark.usefixtures("admin")
    def test_admin_cannot_add_a_ref_when_disabled(self) -> None:
        with (
            patch.object(secret_refs, "ENABLE_SECRET_REFS", False),
            pytest.raises(OnyxError) as error,
        ):
            assert_can_store_secret_refs(MagicMock(), _ENV_REF)
        assert error.value.error_code is OnyxErrorCode.INVALID_INPUT


class TestWriteBack:
    def test_skipped_when_the_credential_holds_a_ref(self) -> None:
        credential = Credential(id=1, credential_json={"token": _ENV_REF})
        db_session = MagicMock()
        backend_update_credential_json(
            credential, credential.source, {"token": _SECRET}, db_session
        )
        assert credential.credential_json is not None
        assert credential.credential_json.get_stored_value() == {"token": _ENV_REF}
        db_session.commit.assert_not_called()

    def test_written_without_refs(self) -> None:
        credential = Credential(id=1, credential_json={"token": "old"})
        db_session = MagicMock()
        with patch(
            "onyx.db.credentials.to_stored_credential_json",
            side_effect=lambda _source, new, _stored: new,
        ):
            backend_update_credential_json(
                credential, credential.source, {"token": "new"}, db_session
            )
        assert credential.credential_json is not None
        assert credential.credential_json.get_stored_value() == {"token": "new"}
        db_session.commit.assert_called_once()
