"""SAML 2.0 Service Provider core (card 003).

Implements the HTTP-POST binding Web SSO profile:
- SP metadata XML (``sp_metadata_xml``)
- AuthnRequest creation (``build_authn_request``, HTTP-Redirect + deflate)
- Response validation (``parse_and_verify_response``): single enveloped XML
  signature verified with ``signxml`` against the configured IdP X.509 cert
  (rejecting unsigned / wrongly-signed documents), Issuer match, Destination /
  Audience / Recipient checks, NotBefore/NotOnOrAfter with clock skew, and
  single-use assertion-id replay protection (via ``saml_states``).
"""

from __future__ import annotations

import base64
import secrets
import zlib
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from lxml import etree
from signxml import SignatureConfiguration, SignatureMethod, XMLVerifier

NS_SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
NS_SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"
NS_MD = "urn:oasis:names:tc:SAML:2.0:metadata"
NS = {"saml": NS_SAML, "samlp": NS_SAMLP, "ds": NS_DS, "md": NS_MD}

ALLOWED_SIGNATURE_METHODS = frozenset({
    SignatureMethod.RSA_SHA256,
    SignatureMethod.ECDSA_SHA256,
    SignatureMethod.RSA_SHA384,
    SignatureMethod.ECDSA_SHA384,
    SignatureMethod.RSA_SHA512,
    SignatureMethod.ECDSA_SHA512,
})


class SamlError(ValueError):
    """Any SAML request/response validation failure."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def new_request_id() -> str:
    return "_" + secrets.token_hex(20)


def sp_metadata_xml(*, entity_id: str, acs_url: str, slo_url: str | None = None,
                    want_assertions_signed: bool = True) -> str:
    slo = (f'\n    <md:SingleLogoutService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
           f'Location="{slo_url}"/>' if slo_url else "")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<md:EntityDescriptor xmlns:md="{NS_MD}" entityID="{entity_id}">
  <md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="{'true' if want_assertions_signed else 'false'}" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
    <md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</md:NameIDFormat>
    <md:AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" Location="{acs_url}" index="0" isDefault="true"/>{slo}
  </md:SPSSODescriptor>
  <md:Organization>
    <md:OrganizationName xml:lang="en">AegisTrace</md:OrganizationName>
    <md:OrganizationDisplayName xml:lang="en">AegisTrace</md:OrganizationDisplayName>
    <md:OrganizationURL xml:lang="en">https://aegistrace.dev</md:OrganizationURL>
  </md:Organization>
</md:EntityDescriptor>
"""


def build_authn_request(*, idp_sso_url: str, sp_entity_id: str, acs_url: str,
                        request_id: str, relay_state: str | None = None) -> str:
    """Return the HTTP-Redirect redirect URL carrying a deflated AuthnRequest."""
    issue_instant = _utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = (
        f'<samlp:AuthnRequest xmlns:samlp="{NS_SAMLP}" xmlns:saml="{NS_SAML}" '
        f'ID="{request_id}" Version="2.0" IssueInstant="{issue_instant}" '
        f'Destination="{idp_sso_url}" AssertionConsumerServiceURL="{acs_url}" '
        f'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST">'
        f'<saml:Issuer>{sp_entity_id}</saml:Issuer>'
        f'<samlp:NameIDPolicy Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress" '
        f'AllowCreate="true"/>'
        f'</samlp:AuthnRequest>'
    )
    deflater = zlib.compressobj(wbits=-15)  # raw deflate (RFC 1951), as SAML requires
    compressed = deflater.compress(xml.encode("utf-8")) + deflater.flush()
    params = {
        "SAMLRequest": base64.b64encode(compressed).decode("ascii"),
    }
    if relay_state:
        params["RelayState"] = relay_state
    return f"{idp_sso_url}{'&' if '?' in idp_sso_url else '?'}{urlencode(params)}"


def _text(node) -> str | None:
    if node is None:
        return None
    return (node.text or "").strip()


def parse_and_verify_response(xml_data: str | bytes, *, idp_x509_cert: str | bytes,
                              expected_issuer: str | None, sp_entity_id: str,
                              acs_url: str, now: datetime | None = None,
                              clock_skew_seconds: int = 120) -> dict:
    """Verify a signed SAMLResponse and extract the asserted identity.

    Raises :class:`SamlError` on any signature, issuer, audience, recipient,
    validity-window or missing-attribute failure. Never returns unverified data.
    """
    from cryptography import x509 as crypto_x509
    from cryptography.hazmat.primitives.serialization import Encoding

    raw = xml_data.encode("utf-8") if isinstance(xml_data, str) else xml_data
    cert = idp_x509_cert
    if isinstance(cert, bytes):
        cert = cert.decode("ascii")
    try:
        parsed_cert = crypto_x509.load_pem_x509_certificate(cert.encode("ascii"))
        cert = parsed_cert.public_bytes(Encoding.PEM).decode("ascii")
    except Exception as exc:  # noqa: BLE001
        raise SamlError("IdP signing certificate is not a valid PEM X.509 certificate") from exc

    config = SignatureConfiguration(
        require_x509=True,
        location=".//",
        expect_references=1,
        signature_methods=ALLOWED_SIGNATURE_METHODS,
    )
    try:
        verified = XMLVerifier().verify(raw, x509_cert=cert, expect_config=config)
        root = verified.signed_xml
    except Exception as exc:  # noqa: BLE001 - any signature/parse failure is fatal
        raise SamlError(f"SAML signature verification failed: {exc}") from exc
    if root is None:
        raise SamlError("SAML document has no verified XML element")

    # Ensure we verified a Response or Assertion, not some unrelated element.
    tag = etree.QName(root).localname if hasattr(root, "tag") else ""
    if tag not in ("Response", "Assertion"):
        raise SamlError(f"unexpected signed SAML element: {tag}")

    # If only the Assertion was signed, root is the Assertion; find the Response
    # wrapper only when present for Destination/Status checks.
    response_el = root if tag == "Response" else None
    assertion_el = root if tag == "Assertion" else root.find("saml:Assertion", NS)
    if assertion_el is None:
        raise SamlError("SAML response has no assertion")

    ts = now or _utcnow()
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    skew = timedelta(seconds=max(0, clock_skew_seconds))

    if response_el is not None:
        status_code = response_el.find("samlp:Status/samlp:StatusCode", NS)
        code = status_code.get("Value") if status_code is not None else None
        if code != "urn:oasis:names:tc:SAML:2.0:status:Success":
            raise SamlError(f"SAML response status is not Success ({code})")
        dest = response_el.get("Destination")
        if dest and dest.rstrip("/") != acs_url.rstrip("/"):
            raise SamlError("SAML response Destination does not match the ACS URL")

    issuer_el = assertion_el.find("saml:Issuer", NS)
    if issuer_el is None and response_el is not None:
        issuer_el = response_el.find("saml:Issuer", NS)
    issuer = _text(issuer_el)
    if not issuer:
        raise SamlError("SAML assertion missing Issuer")
    if expected_issuer and issuer.rstrip("/") != expected_issuer.rstrip("/"):
        raise SamlError("SAML assertion Issuer does not match the configured IdP")

    assertion_id = assertion_el.get("ID")
    if not assertion_id:
        raise SamlError("SAML assertion missing ID")

    subject = assertion_el.find("saml:Subject", NS)
    name_id_el = subject.find("saml:NameID", NS) if subject is not None else None
    name_id = _text(name_id_el)
    if not name_id:
        raise SamlError("SAML assertion missing Subject/NameID")

    conditions = assertion_el.find("saml:Conditions", NS)
    if conditions is None:
        raise SamlError("SAML assertion missing Conditions")
    not_before = conditions.get("NotBefore")
    not_on_or_after = conditions.get("NotOnOrAfter")
    if not not_before or not not_on_or_after:
        raise SamlError("SAML assertion Conditions missing NotBefore/NotOnOrAfter")
    try:
        nb = _aware(datetime.fromisoformat(not_before.replace("Z", "+00:00")))
        noa = _aware(datetime.fromisoformat(not_on_or_after.replace("Z", "+00:00")))
    except ValueError as exc:
        raise SamlError("SAML assertion has malformed time conditions") from exc
    if ts + skew < nb:
        raise SamlError("SAML assertion is not yet valid (NotBefore)")
    if ts - skew >= noa:
        raise SamlError("SAML assertion has expired (NotOnOrAfter)")

    audience_ok = False
    for aud in conditions.findall("saml:AudienceRestriction/saml:Audience", NS):
        if _text(aud) and _text(aud).rstrip("/") == sp_entity_id.rstrip("/"):
            audience_ok = True
            break
    if not audience_ok:
        raise SamlError("SAML assertion audience does not include this SP entity ID")

    subject_conf = assertion_el.find(
        "saml:Subject/saml:SubjectConfirmation/saml:SubjectConfirmationData", NS)
    if subject_conf is None:
        raise SamlError("SAML assertion missing SubjectConfirmationData")
    recipient = subject_conf.get("Recipient")
    if recipient and recipient.rstrip("/") != acs_url.rstrip("/"):
        raise SamlError("SAML assertion Recipient does not match the ACS URL")
    sconf_noa = subject_conf.get("NotOnOrAfter")
    if sconf_noa:
        try:
            cnoa = _aware(datetime.fromisoformat(sconf_noa.replace("Z", "+00:00")))
        except ValueError as exc:
            raise SamlError("SAML SubjectConfirmationData has malformed NotOnOrAfter") from exc
        if ts - skew >= cnoa:
            raise SamlError("SAML subject confirmation has expired")

    attrs: dict[str, list[str]] = {}
    for attr in assertion_el.findall("saml:AttributeStatement/saml:Attribute", NS):
        name = attr.get("Name") or ""
        values = [(_text(v) or "") for v in attr.findall("saml:AttributeValue", NS)]
        values = [v for v in values if v]
        if name:
            attrs.setdefault(name, []).extend(values)

    return {
        "issuer": issuer,
        "assertion_id": assertion_id,
        "name_id": name_id,
        "session_index": assertion_el.get("SessionIndex"),
        "attributes": attrs,
        "signed_element": tag,
    }


def extract_email(result: dict) -> str | None:
    """Pick the email claim from common SAML attribute names / NameID."""
    attrs = result.get("attributes") or {}
    for key in ("email", "mail", "Email", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
                "urn:oid:0.9.2342.19200300.100.1.3"):
        for value in attrs.get(key, []):
            if "@" in value:
                return value
    name_id = result.get("name_id") or ""
    if "@" in name_id:
        return name_id
    return None
