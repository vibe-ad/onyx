"""Secret references in connector credentials and LLM provider keys: only admins
can store them, the database keeps the reference, and the code that uses the
value gets the secret."""

import os
from collections.abc import Generator
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from onyx.configs.constants import DocumentSource
from onyx.connectors.credentials_provider import OnyxDBCredentialsProvider
from onyx.connectors.factory import instantiate_connector
from onyx.connectors.interfaces import LoadConnector
from onyx.connectors.models import InputType
from onyx.db.credentials import create_credential
from onyx.db.llm import fetch_existing_llm_provider, remove_llm_provider
from onyx.db.models import Credential, User
from onyx.error_handling.error_codes import OnyxErrorCode
from onyx.error_handling.exceptions import OnyxError
from onyx.llm.constants import LlmProviderNames
from onyx.server.documents.models import CredentialBase, CredentialSnapshot
from onyx.server.manage.llm.api import _mask_string, put_llm_provider
from onyx.server.manage.llm.models import (
    LLMProviderUpsertRequest,
    LLMProviderView,
    ModelConfigurationUpsertRequest,
)
from onyx.utils import secret_refs
from tests.common.models import CI_OPENAI_MODEL
from tests.external_dependency_unit.conftest import create_test_user, delete_test_user

_SECRET = "acme-token-0123456789abcdef"
_ENV_NAME = "ONYX_SECRET_REF_ACME_TOKEN"
_REF = f"secretref:env:{_ENV_NAME}"


class _RecordingConnector(LoadConnector):
    """Records the credentials it is given and returns refreshed ones, as an
    OAuth connector would."""

    seen: dict[str, Any] | None = None

    def load_credentials(self, credentials: dict[str, Any]) -> dict[str, Any] | None:
        _RecordingConnector.seen = credentials
        return {"token": "refreshed"}

    def load_from_state(self) -> Any:
        yield []


@pytest.fixture
def secret_refs_enabled() -> Generator[None, None, None]:
    with (
        patch.object(secret_refs, "ENABLE_SECRET_REFS", True),
        patch.dict(os.environ, {_ENV_NAME: _SECRET}),
    ):
        yield


@pytest.fixture
def users(db_session: Session) -> Generator[tuple[User, User], None, None]:
    admin = create_test_user(db_session, "secret_ref_admin", is_admin=True)
    basic = create_test_user(db_session, "secret_ref_basic")
    yield admin, basic
    db_session.rollback()
    db_session.execute(
        delete(Credential).where(Credential.user_id.in_([admin.id, basic.id]))
    )
    delete_test_user(db_session, admin, basic)
    db_session.commit()


def _stored_bytes(db_session: Session, credential_id: int) -> bytes:
    return bytes(
        db_session.execute(
            text("SELECT credential_json FROM credential WHERE id = :id"),
            {"id": credential_id},
        ).scalar_one()
    )


def _credential_data() -> CredentialBase:
    return CredentialBase(
        credential_json={"token": _REF, "user": "bot@acme.com"},
        admin_public=True,
        source=DocumentSource.BOOKSTACK,
    )


@pytest.mark.usefixtures("secret_refs_enabled")
class TestCredentialSecretRefs:
    def test_non_admin_cannot_store_a_ref(
        self, db_session: Session, users: tuple[User, User]
    ) -> None:
        _, basic = users
        with pytest.raises(OnyxError) as error:
            create_credential(_credential_data(), basic, db_session)
        assert error.value.error_code is OnyxErrorCode.ADMIN_ONLY

    def test_admin_stores_the_ref_and_connectors_get_the_secret(
        self, db_session: Session, users: tuple[User, User]
    ) -> None:
        admin, _ = users
        credential = create_credential(_credential_data(), admin, db_session)

        stored = _stored_bytes(db_session, credential.id)
        assert _REF.encode() in stored
        assert _SECRET.encode() not in stored

        snapshot = CredentialSnapshot.from_credential_db_model(
            credential, mask_credential_prefix=False
        )
        assert snapshot.credential_json["token"] == _REF

        _RecordingConnector.seen = None
        with (
            patch(
                "onyx.connectors.factory.identify_connector_class",
                return_value=_RecordingConnector,
            ),
            patch("onyx.connectors.factory.build_connector_kwargs", return_value={}),
        ):
            instantiate_connector(
                db_session=db_session,
                source=DocumentSource.BOOKSTACK,
                input_type=InputType.LOAD_STATE,
                connector_specific_config={},
                credential=credential,
            )
        assert _RecordingConnector.seen == {"token": _SECRET, "user": "bot@acme.com"}

        # The refreshed values the connector returned are not written back.
        db_session.expire_all()
        assert _REF.encode() in _stored_bytes(db_session, credential.id)

    def test_credentials_provider_resolves_and_skips_write_back(
        self, db_session: Session, users: tuple[User, User]
    ) -> None:
        admin, _ = users
        credential = create_credential(_credential_data(), admin, db_session)
        provider = OnyxDBCredentialsProvider(
            tenant_id=_tenant_id(),
            source=DocumentSource.BOOKSTACK,
            credential_id=credential.id,
        )
        assert provider.get_credentials()["token"] == _SECRET
        provider.set_credentials({"token": "refreshed", "user": "bot@acme.com"})

        db_session.expire_all()
        assert _REF.encode() in _stored_bytes(db_session, credential.id)


def _tenant_id() -> str:
    from shared_configs.contextvars import get_current_tenant_id

    return get_current_tenant_id()


def _provider_request(name: str) -> LLMProviderUpsertRequest:
    return LLMProviderUpsertRequest(
        name=name,
        provider=LlmProviderNames.OPENAI,
        api_key=_REF,
        api_key_changed=True,
        model_configurations=[
            ModelConfigurationUpsertRequest(name=CI_OPENAI_MODEL, is_visible=True)
        ],
    )


@pytest.mark.usefixtures("secret_refs_enabled")
class TestLLMProviderSecretRefs:
    @pytest.fixture
    def provider_name(self, db_session: Session) -> Generator[str, None, None]:
        name = f"secret-ref-provider-{uuid4().hex[:8]}"
        yield name
        provider = fetch_existing_llm_provider(name=name, db_session=db_session)
        if provider:
            remove_llm_provider(db_session, provider.id)

    def test_non_admin_cannot_store_a_ref(
        self, db_session: Session, users: tuple[User, User], provider_name: str
    ) -> None:
        _, basic = users
        with pytest.raises(OnyxError) as error:
            put_llm_provider(
                llm_provider_upsert_request=_provider_request(provider_name),
                is_creation=True,
                user=basic,
                db_session=db_session,
            )
        assert error.value.error_code is OnyxErrorCode.ADMIN_ONLY

    def test_admin_stores_the_ref_and_the_view_masks_it(
        self, db_session: Session, users: tuple[User, User], provider_name: str
    ) -> None:
        admin, _ = users
        response = put_llm_provider(
            llm_provider_upsert_request=_provider_request(provider_name),
            is_creation=True,
            user=admin,
            db_session=db_session,
        )
        assert response.api_key == _mask_string(_REF)

        provider = fetch_existing_llm_provider(
            name=provider_name, db_session=db_session
        )
        assert provider is not None and provider.api_key is not None
        assert provider.api_key.get_stored_value() == _REF
        assert LLMProviderView.from_model(provider).api_key == _SECRET
