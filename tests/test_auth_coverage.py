"""Edge-case coverage for bearer/session authentication helpers and routes."""

from datetime import datetime, timedelta, timezone

import pytest
from flask import session
from peewee import IntegrityError
from werkzeug.exceptions import HTTPException


def test_auth_helpers_validate_inputs_and_configuration(app, monkeypatch):
    import app.utils.auth as auth

    with pytest.raises(TypeError):
        auth.hash_key(None)
    assert auth.verify_key(None, "digest") is False
    assert auth.verify_key("raw", "not-a-bcrypt-digest") is False
    with pytest.raises(TypeError):
        auth.key_prefix(None)
    with pytest.raises(TypeError):
        auth.key_lookup(None)

    assert auth.is_expired("not-a-date") is False
    assert auth.is_expired(123) is False
    assert auth.is_expired("2020-01-01T00:00:00") is True
    assert auth.is_expired("2020-01-01T00:00:00z") is True

    with app.app_context():
        monkeypatch.setitem(app.config, "MAX_ACTIVE_API_KEYS", "not-a-number")
        with pytest.raises(RuntimeError):
            auth.max_active_api_keys()
        monkeypatch.setitem(app.config, "MAX_ACTIVE_API_KEYS", 0)
        with pytest.raises(RuntimeError):
            auth.max_active_api_keys()

    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        auth.key_lookup("raw")
    monkeypatch.setenv("API_KEY_MAX_ACTIVE", "not-a-number")
    with pytest.raises(RuntimeError):
        auth.max_active_api_keys()
    monkeypatch.setenv("API_KEY_MAX_ACTIVE", "0")
    with pytest.raises(RuntimeError):
        auth.max_active_api_keys()


def test_issue_api_key_rejects_bad_expiry_and_missing_user(app, seed_auth):
    from app.utils.auth import issue_api_key

    with app.app_context():
        with pytest.raises(ValueError, match="valid datetime"):
            issue_api_key(seed_auth.user.id, expires_at="not-a-date")
        with pytest.raises(ValueError, match="in the future"):
            issue_api_key(
                seed_auth.user.id,
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            )
        with pytest.raises(ValueError, match="User does not exist"):
            issue_api_key(999_999)


def test_touch_api_key_survives_database_errors(app, seed_auth, monkeypatch, caplog):
    from app.models.api_key import ApiKey
    import app.utils.auth as auth

    with app.app_context():
        record = ApiKey.get(ApiKey.user == seed_auth.user.id)
        record.last_used_at = None

        def fail_update(*args, **kwargs):
            raise RuntimeError("database unavailable")

        monkeypatch.setattr(ApiKey, "update", fail_update)
        auth._touch_api_key(record)

    assert "API key last-used update failed" in caplog.text


def test_authenticate_bearer_rejects_invalid_inputs_and_missing_records(
    app, seed_auth, monkeypatch
):
    from app.models.api_key import ApiKey
    from app.models.user import User
    import app.utils.auth as auth

    with app.test_request_context("/"):
        assert auth.authenticate_bearer(None) is None
        assert auth.authenticate_bearer("") is None
        assert auth.authenticate_bearer("x" * 513) is None
        assert auth.authenticate_bearer("has whitespace") is None

    with app.test_request_context("/"):
        monkeypatch.setattr(
            auth, "key_lookup", lambda raw: (_ for _ in ()).throw(RuntimeError("no secret"))
        )
        assert auth.authenticate_bearer("raw-key") is None

    with app.test_request_context("/"):
        monkeypatch.setattr(auth, "verify_key", lambda raw, digest: False)
        assert auth.authenticate_bearer(seed_auth.api_key) is None

    with app.test_request_context("/"):
        monkeypatch.setattr(auth, "verify_key", lambda raw, digest: True)

        def missing_user(*args, **kwargs):
            raise User.DoesNotExist()

        monkeypatch.setattr(User, "get_by_id", missing_user)
        assert auth.authenticate_bearer(seed_auth.api_key) is None

    with app.app_context():
        assert ApiKey.get(ApiKey.user == seed_auth.user.id).user_id == seed_auth.user.id


def test_authenticate_session_rejects_malformed_missing_and_inactive_records(
    app, seed_auth, monkeypatch
):
    from app.models.api_key import ApiKey
    from app.models.user import User
    import app.utils.auth as auth

    record = None
    with app.app_context():
        record = ApiKey.get(ApiKey.user == seed_auth.user.id)

    with app.test_request_context("/"):
        session["user_id"] = True
        session["api_key_id"] = record.id
        assert auth.authenticate_session() is None

        session["user_id"] = "not-an-int"
        session["api_key_id"] = record.id
        assert auth.authenticate_session() is None

        session["user_id"] = seed_auth.user.id
        session["api_key_id"] = 999_999
        assert auth.authenticate_session() is None

        session["api_key_id"] = record.id
        session["user_id"] = seed_auth.user.id + 1
        assert auth.authenticate_session() is None

    with app.test_request_context("/"):
        session["user_id"] = seed_auth.user.id
        session["api_key_id"] = record.id

        def missing_user(*args, **kwargs):
            raise User.DoesNotExist()

        monkeypatch.setattr(User, "get_by_id", missing_user)
        assert auth.authenticate_session() is None

    with app.app_context():
        record.revoked_at = datetime.now(timezone.utc)
        record.save()
    with app.test_request_context("/"):
        session["user_id"] = seed_auth.user.id
        session["api_key_id"] = record.id
        assert auth.authenticate_session() is None


def test_same_origin_csrf_and_allowed_origins(app, monkeypatch):
    import app.utils.auth as auth

    monkeypatch.setenv("SESSION_ALLOWED_ORIGINS", "https://allowed.test/, https://other.test")
    assert auth._allowed_origins() == {"https://allowed.test", "https://other.test"}

    with app.app_context():
        monkeypatch.setitem(
            app.config, "SESSION_ALLOWED_ORIGINS", ["https://cfg.test/", " https://two.test "]
        )
        with app.test_request_context("/"):
            origins = auth._allowed_origins()
            assert "https://cfg.test" in origins
            assert "https://two.test" in origins
            assert "http://localhost" in origins

    with app.test_request_context("/", headers={"Origin": "https://evil.test"}):
        with pytest.raises(HTTPException) as exc:
            auth._validate_same_origin()
        assert exc.value.code == 403

    with app.test_request_context("/", headers={"Referer": "https://evil.test/path"}):
        with pytest.raises(HTTPException) as exc:
            auth._validate_same_origin()
        assert exc.value.code == 403

    with app.test_request_context("/", headers={"Origin": "http://localhost"}):
        auth._validate_same_origin()
        token = auth._csrf_token()
        assert auth._csrf_token() == token


def test_require_auth_clears_session_after_handler_error_and_is_admin_without_user(
    app,
    seed_auth,
):
    from app.models.api_key import ApiKey
    import app.utils.auth as auth

    with app.app_context():
        record = ApiKey.get(ApiKey.user == seed_auth.user.id)
        assert auth.is_admin() is False

    with app.test_request_context("/"):
        session["user_id"] = seed_auth.user.id
        session["api_key_id"] = record.id

        @auth.require_auth
        def explode():
            raise RuntimeError("handler failed")

        with pytest.raises(RuntimeError):
            explode()
        assert "user_id" not in session
        assert "api_key_id" not in session


def test_api_key_revoke_routes_and_missing_key(client, seed_auth):
    assert client.delete("/auth/api-keys/999999").status_code == 404

    created = client.post("/auth/api-keys", json={"name": "temporary"})
    assert created.status_code == 201
    key_id = created.get_json()["id"]
    assert client.post(f"/auth/api-keys/{key_id}/revoke").status_code == 200

    revoked = client.delete("/auth/api-keys")
    assert revoked.status_code == 200
    assert revoked.get_json()["revoked"] >= 1
    assert client.get("/users").status_code == 401


def test_revoke_all_action_route(client, seed_auth):
    response = client.post("/auth/api-keys/revoke-all")
    assert response.status_code == 200
    assert response.get_json()["revoked"] >= 1
    assert client.get("/users").status_code == 401


def test_create_api_key_route_handles_missing_owner_and_expiry_errors(
    client, seed_auth, monkeypatch
):
    import app.routes.auth as auth_routes
    from app.models.user import User

    class MissingUsers:
        DoesNotExist = User.DoesNotExist

        @staticmethod
        def get_by_id(_user_id):
            raise User.DoesNotExist()

    with monkeypatch.context() as m:
        m.setattr(auth_routes, "User", MissingUsers)
        assert client.post("/auth/api-keys", json={"name": "orphan"}).status_code == 401

    with monkeypatch.context() as m:
        m.setattr(
            auth_routes,
            "issue_api_key",
            lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("bad expiry")),
        )
        assert client.post("/auth/api-keys", json={"name": "bad"}).status_code == 400


def test_session_exchange_accepts_json_key_and_rejects_bad_csrf(app, seed_auth):
    client = app.test_client()
    assert client.post("/auth/session").status_code == 401
    assert (
        client.post(
            "/auth/session",
            data="not-json",
            content_type="application/json",
        ).status_code
        == 401
    )

    exchanged = client.post("/auth/session", json={"api_key": seed_auth.api_key})
    assert exchanged.status_code == 200
    csrf = exchanged.get_json()["csrf_token"]
    assert (
        client.post(
            "/auth/api-keys",
            headers={"X-CSRF-Token": "wrong-token"},
            json={"name": "bad-csrf"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/auth/api-keys",
            headers={"X-CSRFToken": csrf},
            json={"name": "alternate-header"},
        ).status_code
        == 201
    )


def test_bootstrap_validation_tokens_and_identity_creation(app, seed_auth, monkeypatch):
    monkeypatch.delenv("ADMIN_BOOTSTRAP_TOKEN", raising=False)
    client = app.test_client()
    assert client.post("/auth/admin/bootstrap", json={}).status_code == 404

    monkeypatch.setenv("ADMIN_BOOTSTRAP_TOKEN", "bootstrap-secret")
    assert (
        client.post(
            "/auth/admin/bootstrap",
            headers={"X-Admin-Token": "wrong"},
            json={},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/admin/bootstrap",
            headers={"X-Bootstrap-Token": "bootstrap-secret"},
            json=["not", "an", "object"],
        ).status_code
        == 400
    )
    created = client.post(
        "/auth/admin/bootstrap",
        json={
            "token": "bootstrap-secret",
            "username": "bootstrap-admin",
            "email": "bootstrap-admin@example.com",
        },
    )
    assert created.status_code == 201
    assert created.get_json()["is_admin"] is True
    assert (
        client.post(
            "/auth/admin/bootstrap",
            headers={"X-Admin-Token": "bootstrap-secret"},
            json={"user_id": seed_auth.user.id},
        ).status_code
        == 409
    )


def test_bootstrap_missing_user_and_storage_failures(app, seed_auth, monkeypatch):
    import app.routes.auth as auth_routes
    from app.utils.auth import ActiveApiKeyLimitReached

    monkeypatch.setenv("ADMIN_BOOTSTRAP_TOKEN", "bootstrap-secret")
    client = app.test_client()
    assert (
        client.post(
            "/auth/admin/bootstrap",
            headers={"X-Admin-Token": "bootstrap-secret"},
            json={"user_id": 999999},
        ).status_code
        == 404
    )

    with monkeypatch.context() as m:
        m.setattr(
            auth_routes,
            "issue_api_key",
            lambda *args, **kwargs: (_ for _ in ()).throw(ActiveApiKeyLimitReached()),
        )
        assert (
            client.post(
                "/auth/admin/bootstrap",
                headers={"X-Admin-Token": "bootstrap-secret"},
                json={"user_id": seed_auth.user.id},
            ).status_code
            == 409
        )

    with monkeypatch.context() as m:
        m.setattr(
            auth_routes,
            "issue_api_key",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("storage down")),
        )
        assert (
            client.post(
                "/auth/admin/bootstrap",
                headers={"X-Admin-Token": "bootstrap-secret"},
                json={"user_id": seed_auth.user.id},
            ).status_code
            == 503
        )

    with monkeypatch.context() as m:
        m.setattr(
            auth_routes,
            "validate",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("unexpected")),
        )
        assert (
            client.post(
                "/auth/admin/bootstrap",
                headers={"X-Admin-Token": "bootstrap-secret"},
                json={"user_id": seed_auth.user.id},
            ).status_code
            == 400
        )

    with monkeypatch.context() as m:
        m.setattr(
            auth_routes.User,
            "create",
            lambda *args, **kwargs: (_ for _ in ()).throw(IntegrityError("duplicate")),
        )
        assert (
            client.post(
                "/auth/admin/bootstrap",
                headers={"X-Admin-Token": "bootstrap-secret"},
                json={"username": "dupe", "email": "dupe@example.com"},
            ).status_code
            == 409
        )


def test_role_management_rejects_missing_user_and_removing_last_admin(app, client, seed_auth):
    with app.app_context():
        seed_auth.user.is_admin = True
        seed_auth.user.save()

    assert (
        client.patch(
            "/admin/users/999999/role",
            json={"is_admin": True},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/admin/users/{seed_auth.user.id}/role",
            json={"is_admin": False},
        ).status_code
        == 409
    )
