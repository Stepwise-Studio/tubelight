"""Disposable end-to-end OAuth check. No production identity or database required."""
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import tempfile
import time
import uuid

import httpx

from setup import generate


ROOT = Path(__file__).resolve().parent
ISSUER = "https://keycloak:8443/realms/check"
OIDC = "/realms/check/protocol/openid-connect"
IMAGE = "quay.io/keycloak/keycloak:26.4.7@sha256:9409c59bdfb65dbffa20b11e6f18b8abb9281d480c7ca402f51ed3d5977e6007"


def realm(subject, secret, password):
    return {
        "realm": "check", "enabled": True,
        "users": [{"id": subject, "username": "owner", "enabled": True,
                   "firstName": "Test", "lastName": "Owner", "email": "test@example.org",
                   "emailVerified": True, "credentials": [{"type": "password", "value": password}]}],
        "clients": [{"clientId": "companion-test", "secret": secret, "enabled": True,
                     "directAccessGrantsEnabled": True, "standardFlowEnabled": False,
                     "defaultClientScopes": ["tubelight"]}],
        "clientScopes": [{
            "name": "tubelight", "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "true"},
            "protocolMappers": [{
                "name": "subject", "protocol": "openid-connect",
                "protocolMapper": "oidc-sub-mapper",
                "config": {"access.token.claim": "true", "introspection.token.claim": "true"},
            }, {
                "name": "audience", "protocol": "openid-connect",
                "protocolMapper": "oidc-audience-mapper",
                "config": {"included.custom.audience": "tubelight",
                           "access.token.claim": "true", "introspection.token.claim": "true"},
            }],
        }],
    }


def exercise(tmp):
    subject = str(uuid.uuid4())
    secret, password = secrets.token_hex(24), secrets.token_hex(24)
    generate(tmp / ".env", ISSUER, ISSUER + "/protocol/openid-connect/token/introspect",
             "companion-test", secret, subject)
    (tmp / "check-realm.json").write_text(json.dumps(realm(subject, secret, password)))
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=keycloak", "-addext", "subjectAltName=DNS:keycloak,IP:127.0.0.1",
                    "-keyout", "key.pem", "-out", "cert.pem"], cwd=tmp, check=True, stderr=subprocess.PIPE)
    # Docker's Keycloak user needs read access inside the private temporary directory.
    (tmp / "key.pem").chmod(0o644)
    (tmp / "override.yaml").write_text(f"""
services:
  keycloak:
    image: {IMAGE}
    command: [start-dev, --import-realm, --hostname=https://keycloak:8443,
              --https-certificate-file=/tls/cert.pem, --https-certificate-key-file=/tls/key.pem]
    volumes:
      - {tmp}/check-realm.json:/opt/keycloak/data/import/check-realm.json:ro
      - {tmp}/cert.pem:/tls/cert.pem:ro
      - {tmp}/key.pem:/tls/key.pem:ro
    ports: ["127.0.0.1::8443"]
  api:
    volumes: ["{tmp}/cert.pem:/test-ca.pem:ro"]
    environment:
      SSL_CERT_FILE: /test-ca.pem
""")
    project = "tlcheck" + secrets.token_hex(5)
    command = ["docker-compose"] if shutil.which("docker-compose") else ["docker", "compose"]
    # Shell variables normally override --env-file. Never inherit deployment credentials.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TL_", "COMPOSE_", "ATTACHMENT_", "OPENROUTER_"))}
    env["TL_PORT"] = "0"

    def compose(*args):
        return subprocess.check_output([*command, "-p", project, "--env-file", tmp / ".env",
                                        "-f", ROOT / "compose.yaml", "-f", tmp / "override.yaml",
                                        *args], text=True, env=env).strip()

    try:
        compose("up", "--build", "-d")
        api = "http://" + compose("port", "api", "8787")
        kc = "https://" + compose("port", "keycloak", "8443")
        with httpx.Client(verify=ssl.create_default_context(cafile=str(tmp / "cert.pem")),
                          trust_env=False, timeout=10) as client:
            for _ in range(120):
                try:
                    if (client.get(kc + "/realms/check").is_success
                            and client.get(api + "/health").json().get("db")):
                        break
                except httpx.TransportError:
                    pass
                time.sleep(1)
            else:
                raise RuntimeError("Keycloak or API failed readiness")
            auth = ("companion-test", secret)

            def login():
                result = client.post(kc + OIDC + "/token", auth=auth, data={
                    "grant_type": "password", "username": "owner", "password": password})
                return result.raise_for_status().json()

            def check(session, expected):
                response = client.get(api + "/v1/workspace", headers={
                    "Authorization": "Bearer " + session["access_token"]})
                if response.status_code != expected:
                    raise RuntimeError(f"Expected {expected}, got {response.status_code}")

            first, second = login(), login()
            claims = client.post(kc + OIDC + "/token/introspect", auth=auth, data={
                "token": first["access_token"]}).raise_for_status().json()
            if claims.get("sub") != subject:
                raise RuntimeError("Keycloak introspection did not include the configured owner subject")
            check(first, 200)
            check(second, 200)
            client.post(kc + OIDC + "/logout", auth=auth,
                        data={"refresh_token": first["refresh_token"]}).raise_for_status()
            check(first, 401)
            check(second, 200)
            print("PASS: both sessions authenticated, revoked session denied, other session retained")
    finally:
        compose("down", "-v", "--rmi", "local")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(directory))
