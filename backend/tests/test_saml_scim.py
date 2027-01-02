"""Card 003: SAML 2.0 SSO (signature-verified) and SCIM 2.0 provisioning tests."""

from __future__ import annotations

import base64
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SAML_NS = "urn:oasis:names:tc:SAML:2.0:assertion"
SAMLP_NS = "urn:oasis:names:tc:SAML:2.0:protocol"


def _idp_material():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp.test")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject)
        .public_key(key.public_key()).serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    return key, cert_pem


def _signed_response(key, cert_pem: str, *, issuer: str, audience: str,
                     acs_url: str, email: str, response_id: str | None = None,
                     status: str = "urn:oasis:names:tc:SAML:2.0:status:Success",
                     not_before: dt.datetime | None = None,
                     not_on_or_after: dt.datetime | None = None,
                     destination: str | None = None, sign: bool = True) -> str:
    from lxml import etree
    from signxml import XMLSigner

    now = dt.datetime.now(dt.timezone.utc)
    nb = (not_before or now - dt.timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    noa = (not_on_or_after or now + dt.timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rid = response_id or ("_resp" + base64.b16encode(now.strftime("%H%M%S%f").encode()).decode())
    aid = "_assert" + rid
    dest = destination or acs_url
    xml = f"""<samlp:Response xmlns:samlp="{SAMLP_NS}" xmlns:saml="{SAML_NS}" ID="{rid}" Version="2.0" IssueInstant="{now.strftime('%Y-%m-%dT%H:%M:%SZ')}" Destination="{dest}">
  <saml:Issuer>{issuer}</saml:Issuer>
  <samlp:Status><samlp:StatusCode Value="{status}"/></samlp:Status>
  <saml:Assertion ID="{aid}" Version="2.0" IssueInstant="{now.strftime('%Y-%m-%dT%H:%M:%SZ')}">
    <saml:Issuer>{issuer}</saml:Issuer>
    <saml:Subject>
      <saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">{email}</saml:NameID>
      <saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
        <saml:SubjectConfirmationData NotOnOrAfter="{noa}" Recipient="{dest}"/>
      </saml:SubjectConfirmation>
    </saml:Subject>
    <saml:Conditions NotBefore="{nb}" NotOnOrAfter="{noa}">
      <saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction>
    </saml:Conditions>
    <saml:AttributeStatement>
      <saml:Attribute Name="email"><saml:AttributeValue>{email}</saml:AttributeValue></saml:Attribute>
    </saml:AttributeStatement>
  </saml:Assertion>
</samlp:Response>"""
    root = etree.fromstring(xml.encode("utf-8"))
    if not sign:
        return etree.tostring(root, xml_declaration=True, encoding="UTF-8").decode("utf-8")
    signer = XMLSigner(
        signature_algorithm="rsa-sha256", digest_algorithm="sha256",
        c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#",
    )
    signed = signer.sign(root, key=key, cert=cert_pem, reference_uri=f"#{rid}")
    return etree.tostring(signed, xml_declaration=True, encoding="UTF-8").decode("utf-8")


def _configure_saml(client, cert_pem: str) -> dict:
    s = client.app.state.settings
    keys = ("saml_enabled", "saml_idp_entity_id", "saml_idp_sso_url", "saml_idp_x509_cert",
            "saml_sp_entity_id", "saml_acs_url", "saml_allowed_domains",
            "saml_auto_provision", "saml_default_role", "saml_clock_skew_seconds")
    old = {k: getattr(s, k) for k in keys}
    s.saml_enabled = True
    s.saml_idp_entity_id = "https://idp.test/metadata"
    s.saml_idp_sso_url = "https://idp.test/sso"
    s.saml_idp_x509_cert = cert_pem
    s.saml_sp_entity_id = "https://aegistrace.test/sp"
    s.saml_acs_url = "http://testserver/api/v1/auth/saml/acs"
    s.saml_allowed_domains = []
    s.saml_auto_provision = True
    s.saml_default_role = "operator"
    s.saml_clock_skew_seconds = 120
    return old


def _restore(client, old: dict) -> None:
    s = client.app.state.settings
    for k, v in old.items():
        setattr(s, k, v)


def _set_oldest_plan(client, plan: str) -> str:
    from sqlalchemy import select
    from backend.app.domain import models
    with client.app.state.session_factory() as db:
        t = db.execute(select(models.Tenant).order_by(
            models.Tenant.created_at.asc(), models.Tenant.id.asc())).scalars().first()
        t.plan = plan
        db.commit()
        return str(t.id)


def _post_acs(client, xml: str, relay: str | None = None):
    data = {"SAMLResponse": base64.b64encode(xml.encode("utf-8")).decode("ascii")}
    if relay:
        data["RelayState"] = relay
    return client.post("/api/v1/auth/saml/acs", data=data)


def test_saml_disabled_by_default_and_metadata(client):
    cfg = client.get("/api/v1/auth/saml/config").json()
    assert cfg["enabled"] is False
    assert client.get("/api/v1/auth/saml/start").status_code == 409
    assert client.post("/api/v1/auth/saml/acs", data={"SAMLResponse": "x"}).status_code == 409
    md = client.get("/api/v1/auth/saml/metadata")
    assert md.status_code == 200
    assert "AssertionConsumerService" in md.text and "EntityDescriptor" in md.text
    assert "http://localhost:3000/api/auth/saml/acs" in md.text


def test_saml_full_flow_and_rejections(client):
    key, cert_pem = _idp_material()
    old = _configure_saml(client, cert_pem)
    try:
        tenant_id = _set_oldest_plan(client, "enterprise")
        cfg = client.get("/api/v1/auth/saml/config").json()
        assert cfg["enabled"] is True and cfg["sp_entity_id"] == "https://aegistrace.test/sp"

        start = client.get("/api/v1/auth/saml/start?relay_state=%2Fapp")
        assert start.status_code == 200, start.text
        url = start.json()["authorization_url"]
        assert url.startswith("https://idp.test/sso?") and "SAMLRequest=" in url

        xml = _signed_response(key, cert_pem, issuer="https://idp.test/metadata",
                               audience="https://aegistrace.test/sp",
                               acs_url="http://testserver/api/v1/auth/saml/acs",
                               email="Saml.User@Corp.Test", response_id="_r1")
        r = _post_acs(client, xml, relay="/app")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["auth_method"] == "saml" and body["session_token"].startswith("ats_")
        assert body["user"]["email"] == "saml.user@corp.test"
        assert body["user"]["role"] == "operator"
        assert body["user"]["auth_provider"] == "saml"
        assert body["tenant_id"] == tenant_id
        me = client.get("/api/v1/auth/me", headers={"X-API-Key": body["session_token"]}).json()
        assert me["auth_type"] == "session" and me["role"] == "operator"

        # second login reuses user (no duplicate) — same NameID subject as first login
        xml2 = _signed_response(key, cert_pem, issuer="https://idp.test/metadata",
                                audience="https://aegistrace.test/sp",
                                acs_url="http://testserver/api/v1/auth/saml/acs",
                                email="Saml.User@Corp.Test", response_id="_r2")
        r2 = _post_acs(client, xml2)
        assert r2.status_code == 200 and r2.json()["user"]["id"] == body["user"]["id"]

        # replay same assertion id -> 401
        r3 = _post_acs(client, xml2)
        assert r3.status_code == 401

        # unsigned -> 401
        unsigned = _signed_response(key, cert_pem, issuer="https://idp.test/metadata",
                                    audience="https://aegistrace.test/sp",
                                    acs_url="http://testserver/api/v1/auth/saml/acs",
                                    email="x@corp.test", response_id="_r3", sign=False)
        assert _post_acs(client, unsigned).status_code == 401

        # signed with a different key/cert -> 401
        other_key, other_cert = _idp_material()
        wrong_sig = _signed_response(other_key, other_cert, issuer="https://idp.test/metadata",
                                     audience="https://aegistrace.test/sp",
                                     acs_url="http://testserver/api/v1/auth/saml/acs",
                                     email="x@corp.test", response_id="_r4")
        assert _post_acs(client, wrong_sig).status_code == 401

        # wrong issuer / audience / expired / bad status -> 401
        for kwargs in (
            {"issuer": "https://evil.idp/metadata"},
            {"audience": "https://other-sp.test"},
            {"not_on_or_after": dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=10),
             "not_before": dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=20)},
            {"status": "urn:oasis:names:tc:SAML:2.0:status:Requester"},
            {"destination": "http://evil.example/acs"},
        ):
            base = dict(issuer="https://idp.test/metadata", audience="https://aegistrace.test/sp",
                        acs_url="http://testserver/api/v1/auth/saml/acs", email="x@corp.test")
            base.update(kwargs)
            bad = _signed_response(key, cert_pem, response_id="_bad" + str(abs(hash(str(kwargs))))[:8], **base)
            assert _post_acs(client, bad).status_code == 401, kwargs

        # community plan -> 402
        _set_oldest_plan(client, "community")
        xml_c = _signed_response(key, cert_pem, issuer="https://idp.test/metadata",
                                 audience="https://aegistrace.test/sp",
                                 acs_url="http://testserver/api/v1/auth/saml/acs",
                                 email="new.user@corp.test", response_id="_r5")
        assert _post_acs(client, xml_c).status_code == 402
        _set_oldest_plan(client, "enterprise")

        # auto_provision disabled -> 403
        client.app.state.settings.saml_auto_provision = False
        xml_d = _signed_response(key, cert_pem, issuer="https://idp.test/metadata",
                                 audience="https://aegistrace.test/sp",
                                 acs_url="http://testserver/api/v1/auth/saml/acs",
                                 email="nobody@corp.test", response_id="_r6")
        assert _post_acs(client, xml_d).status_code == 403
        client.app.state.settings.saml_auto_provision = True

        # allowed domains
        client.app.state.settings.saml_allowed_domains = ["corp.test"]
        xml_e = _signed_response(key, cert_pem, issuer="https://idp.test/metadata",
                                 audience="https://aegistrace.test/sp",
                                 acs_url="http://testserver/api/v1/auth/saml/acs",
                                 email="out@evil.test", response_id="_r7")
        assert _post_acs(client, xml_e).status_code == 403
        client.app.state.settings.saml_allowed_domains = []

        # audit trail
        with client.app.state.session_factory() as db:
            from sqlalchemy import select
            from backend.app.domain import models
            rows = db.execute(select(models.AuditLog).where(
                models.AuditLog.action == "auth.login")).scalars().all()
        assert any((r.detail or {}).get("method") == "saml" for r in rows)
    finally:
        _restore(client, old)


def _set_plan(client, tenant_id: str, plan: str) -> None:
    import uuid as _uuid
    from backend.app.domain import models
    with client.app.state.session_factory() as db:
        t = db.get(models.Tenant, _uuid.UUID(tenant_id))
        t.plan = plan
        db.commit()


def test_scim_disabled_and_plan_gating(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    # disabled by default -> 404
    r = client.get("/scim/v2/Users", headers=admin)
    assert r.status_code == 404
    # enable, but community plan -> 402
    client.app.state.settings.scim_enabled = True
    try:
        assert client.get("/scim/v2/ServiceProviderConfig").status_code == 200
        r = client.get("/scim/v2/Users", headers=admin)
        assert r.status_code == 402
        _set_plan(client, provisioned["tenant_id"], "enterprise")
        # viewer cannot call SCIM even on Enterprise
        assert client.get("/scim/v2/Users",
                          headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 403
    finally:
        client.app.state.settings.scim_enabled = False


def test_scim_user_lifecycle_groups_and_isolation(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    settings = client.app.state.settings
    settings.scim_enabled = True
    _set_plan(client, provisioned["tenant_id"], "enterprise")
    try:
        # provision
        r = client.post("/scim/v2/Users", headers=admin, json={
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "externalId": "ext-1", "userName": "Provisioned.User@Corp.Test",
            "displayName": "Provisioned User", "active": True,
            "roles": [{"value": "operator"}],
        })
        assert r.status_code == 201, r.text
        user = r.json()
        assert user["userName"] == "provisioned.user@corp.test"
        assert user["active"] is True and user["roles"][0]["value"] == "operator"
        uid = user["id"]

        # duplicate -> 409
        r = client.post("/scim/v2/Users", headers=admin,
                        json={"userName": "provisioned.user@corp.test"})
        assert r.status_code == 409

        # list + filter
        listed = client.get("/scim/v2/Users", headers=admin).json()
        assert listed["totalResults"] >= 1
        filtered = client.get('/scim/v2/Users?filter=userName eq "provisioned.user@corp.test"',
                              headers=admin).json()
        assert any(u["id"] == uid for u in filtered["Resources"])

        # get
        r = client.get(f"/scim/v2/Users/{uid}", headers=admin)
        assert r.status_code == 200 and r.json()["id"] == uid

        # PATCH deactivate -> active false
        r = client.patch(f"/scim/v2/Users/{uid}", headers=admin,
                         json={"Operations": [{"op": "replace", "path": "active", "value": False}]})
        assert r.status_code == 200, r.text
        assert r.json()["active"] is False
        # PATCH displayName
        r = client.patch(f"/scim/v2/Users/{uid}", headers=admin,
                         json={"Operations": [{"op": "replace", "path": "displayName", "value": "New Name"}]})
        assert r.status_code == 200 and r.json()["displayName"] == "New Name"

        # DELETE deactivates
        r = client.delete(f"/scim/v2/Users/{uid}", headers=admin)
        assert r.status_code == 200 and r.json()["deactivated"] == uid
        assert client.get(f"/scim/v2/Users/{uid}", headers=admin).json()["active"] is False

        # Groups CRUD
        r = client.post("/scim/v2/Groups", headers=admin, json={
            "displayName": "Security Admins", "externalId": "grp-1",
            "members": [{"value": uid}],
        })
        assert r.status_code == 201, r.text
        gid = r.json()["id"]
        assert r.json()["displayName"] == "Security Admins" and r.json()["members"] == [{"value": uid}]
        groups = client.get("/scim/v2/Groups", headers=admin).json()
        assert any(g["id"] == gid for g in groups["Resources"])
        assert client.get(f"/scim/v2/Groups/{gid}", headers=admin).status_code == 200
        assert client.delete(f"/scim/v2/Groups/{gid}", headers=admin).status_code == 200
        assert client.get(f"/scim/v2/Groups/{gid}", headers=admin).status_code == 404

        # cross-tenant isolation: another tenant's admin sees none of these users
        from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
        from backend.app.domain import models
        other = generate_api_key()
        with client.app.state.session_factory() as db:
            t = models.Tenant(name="other-scim", plan="enterprise", settings={})
            db.add(t)
            db.flush()
            db.add(models.ApiKey(tenant_id=t.id, name="admin", key_hash=hash_api_key(other),
                                 prefix=key_prefix(other), role=models.Role.ADMIN))
            db.commit()
        other_hdr = {"X-API-Key": other}
        assert client.get(f"/scim/v2/Users/{uid}", headers=other_hdr).status_code == 404
        assert client.get("/scim/v2/Users", headers=other_hdr).json()["totalResults"] == 0

        # audit rows
        with client.app.state.session_factory() as db:
            from sqlalchemy import select
            rows = db.execute(select(models.AuditLog).where(
                models.AuditLog.tenant_id == __import__("uuid").UUID(provisioned["tenant_id"]))
            ).scalars().all()
        assert any((r.detail or {}).get("via") == "scim" for r in rows)
    finally:
        settings.scim_enabled = False


def test_scim_cannot_disable_or_demote_last_active_admin(client, provisioned):
    """SEC-002 regression: SCIM must enforce the same last-active-admin invariant as users.py."""
    admin = {"X-API-Key": provisioned["admin_key"]}
    settings = client.app.state.settings
    settings.scim_enabled = True
    _set_plan(client, provisioned["tenant_id"], "enterprise")
    try:
        # provision an admin user via SCIM (this tenant has exactly one active admin)
        r = client.post("/scim/v2/Users", headers=admin, json={
            "userName": "scim.admin@corp.test", "displayName": "SCIM Admin",
            "roles": [{"value": "admin"}], "active": True,
        })
        assert r.status_code == 201, r.text
        uid = r.json()["id"]

        # PATCH active=false on the only active admin -> 422 mutability
        r = client.patch(f"/scim/v2/Users/{uid}", headers=admin,
                         json={"Operations": [{"op": "replace", "path": "active", "value": False}]})
        assert r.status_code == 422 and r.json().get("scimType") == "mutability", r.text

        # PATCH role -> viewer -> 422 mutability
        r = client.patch(f"/scim/v2/Users/{uid}", headers=admin,
                         json={"Operations": [{"op": "replace", "value": {"roles": [{"value": "viewer"}]}}]})
        assert r.status_code == 422 and r.json().get("scimType") == "mutability", r.text

        # DELETE the only active admin -> 422
        r = client.delete(f"/scim/v2/Users/{uid}", headers=admin)
        assert r.status_code == 422, r.text

        # once a second active admin exists, disabling the first is allowed
        r = client.post("/scim/v2/Users", headers=admin, json={
            "userName": "scim.admin2@corp.test", "roles": [{"value": "admin"}], "active": True,
        })
        assert r.status_code == 201, r.text
        r = client.patch(f"/scim/v2/Users/{uid}", headers=admin,
                         json={"Operations": [{"op": "replace", "path": "active", "value": False}]})
        assert r.status_code == 200 and r.json()["active"] is False, r.text
    finally:
        settings.scim_enabled = False
