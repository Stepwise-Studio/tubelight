"""Disposable end-to-end OAuth check. No production identity or database required."""
import base64
import hashlib
import html
import json
import re
from urllib.parse import parse_qs, urlsplit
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

import sys


ROOT = Path(__file__).resolve().parent
ISSUER = "https://keycloak:8443/realms/check"
OIDC = "/realms/check/protocol/openid-connect"
IMAGE = "quay.io/keycloak/keycloak:26.4.7@sha256:9409c59bdfb65dbffa20b11e6f18b8abb9281d480c7ca402f51ed3d5977e6007"


def realm(subject, secret, password):
    return {
        "realm": "check", "enabled": True,
        # Force the backup factor in this disposable realm so CI cannot skip it.
        "browserFlow": "recovery-check",
        "authenticationFlows": [{
            "alias": "recovery-check", "providerId": "basic-flow", "topLevel": True,
            "authenticationExecutions": [
                {"authenticator": "auth-username-password-form", "requirement": "REQUIRED", "priority": 10},
                {"authenticator": "auth-recovery-authn-code-form", "requirement": "REQUIRED", "priority": 20},
            ],
        }],
        "users": [{"id": subject, "username": "owner", "enabled": True,
                   "firstName": "Test", "lastName": "Owner", "email": "test@example.org",
                   "emailVerified": True, "credentials": [{"type": "password", "value": password}]}],
        "clients": [{"clientId": "tubelight-mobile", "publicClient": True,
                     "redirectUris": ["tubelight://oidc"], "standardFlowEnabled": True,
                     "directAccessGrantsEnabled": False, "defaultClientScopes": ["tubelight"],
                     "attributes": {"pkce.code.challenge.method": "S256"}},
                    {"clientId": "companion-test", "secret": secret, "enabled": True,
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


def submit(client, kc, page, fields):
    form = re.search(r'<form[^>]*action="([^"]+)"', page.text)
    if not form:
        raise RuntimeError(f"Missing Keycloak form ({page.status_code})")
    action = html.unescape(form.group(1))
    if not action.startswith(ISSUER + "/login-actions/"):
        raise RuntimeError("Unexpected fixture sign-in URL")
    return client.post(kc + action.removeprefix("https://keycloak:8443"), data=fields)


def mobile_login(client, kc, api, password, *, code=None, replay=None, project=None, pairings=None):
    """Test the browser redirect and public token exchange against a real realm."""
    info = client.get(api + "/v1/instance").raise_for_status().json()
    config = info["auth"]
    assert config["client_id"] == "tubelight-mobile" and config["issuer"] == ISSUER
    redirect = "tubelight://oidc"
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {"client_id": config["client_id"], "scope": config["scope"], "response_type": "code",
              "redirect_uri": redirect, "state": state}
    assert client.get(kc + OIDC + "/auth", params=params).status_code in (302, 400)
    page = client.get(kc + OIDC + "/auth", params={**params, "code_challenge_method": "S256",
                                                  "code_challenge": challenge}).raise_for_status()
    result = submit(client, kc, page, {"username": "owner", "password": password})
    codes = []
    if code is None:
        if result.status_code == 302:
            result = client.get(kc + result.headers["location"].removeprefix("https://keycloak:8443"))
        fields = dict(re.findall(r'name="(generatedRecoveryAuthnCodes|generatedAt|userLabel)" value="([^"]+)"', result.text))
        codes.extend(re.findall(r'<li>([A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]+)</li>', result.text))
        if len(codes) < 2 or len(fields) != 3:
            raise RuntimeError(f"Missing recovery enrollment ({result.status_code})")
        result = submit(client, kc, result, fields)
    else:
        if "recoveryCodeInput" not in result.text:
            raise RuntimeError("Missing second-factor challenge")
        if replay is not None:
            result = submit(client, kc, result, {"recoveryCodeInput": replay})
            if result.status_code != 200 or "recoveryCodeInput" not in result.text:
                raise RuntimeError("Consumed code did not return to the challenge")
        result = submit(client, kc, result, {"recoveryCodeInput": code})
    if result.status_code != 302 or not result.headers["location"].startswith(redirect + "?"):
        raise RuntimeError(f"Keycloak login did not redirect ({result.status_code})")
    query = parse_qs(urlsplit(result.headers["location"]).query)
    assert query["state"] == [state]
    exchange = {"grant_type": "authorization_code", "client_id": config["client_id"],
                "redirect_uri": redirect, "code": query["code"][0], "code_verifier": verifier}
    tokens = client.post(kc + OIDC + "/token", data=exchange).raise_for_status().json()
    headers = {"Authorization": "Bearer " + tokens["access_token"], "X-Tubelight-Instance": info["instance_id"]}
    owner = client.get(api + "/v1/session", headers=headers).raise_for_status().json()
    assert list(owner) == ["id"] and uuid.UUID(owner["id"])
    if pairings is not None:
        endpoint = api + "/v1/pairing"
        def push(operation, token):
            return client.post(api + "/v1/push/" + operation, headers=headers,
                               json={"platform": "android", "token": token}).raise_for_status().json()["registered"]

        if pairings:
            assert push("check", pairings["push"])
            assert not push("remove", pairings["push"])
            assert not push("check", pairings["push"])
            previous = pairings["pairing_id"]
            client.delete(endpoint + "/" + previous, headers=headers).raise_for_status()
            assert client.delete(endpoint + "/" + previous, headers=headers).status_code == 404
        issued = client.post(endpoint, headers=headers).raise_for_status().json()
        request = {"device_id": str(uuid.uuid4()), "code": issued["code"]}
        result = client.post(endpoint + "/redeem", headers=headers, json=request).raise_for_status().json()
        assert result["pairing_id"] == issued["pairing_id"]
        assert client.post(endpoint + "/redeem", headers=headers, json=request).status_code == 404
        pairings["pairing_id"] = issued["pairing_id"]
        pairings["push"] = "ExponentPushToken[" + secrets.token_hex(12) + "]"
        assert push("register", pairings["push"])
        assert push("register", pairings["push"])
        assert push("check", pairings["push"])
    projects = api + "/v1/projects"
    if project is None:
        denied = client.post(projects, headers=headers, json={"name": "Missing", "teammate_ids": [str(uuid.uuid4())]})
        assert denied.status_code == 404, denied.status_code
        created = client.post(projects, headers=headers, json={"name": "Portable"}).raise_for_status().json()
        project = created["project"]
        assert project["owner_id"] == owner["id"] and created["members"] == []
    workspace = client.get(api + "/v1/workspace", headers=headers).raise_for_status().json()
    assert [p["id"] for p in workspace["projects"]] == [project["id"]]
    assert any(t["id"] == "proj:" + project["id"] for t in workspace["threads"])
    if replay is not None:
        client.delete(projects + "/" + project["id"], headers=headers).raise_for_status()
    refreshed = client.post(kc + OIDC + "/token", data={"grant_type": "refresh_token",
        "client_id": config["client_id"], "refresh_token": tokens["refresh_token"]}).raise_for_status().json()
    headers["Authorization"] = "Bearer " + refreshed["access_token"]
    assert client.get(api + "/v1/session", headers=headers).json() == owner
    client.post(kc + OIDC + "/revoke", data={"client_id": config["client_id"],
                "token_type_hint": "refresh_token", "token": refreshed["refresh_token"]}).raise_for_status()
    rejected = client.get(api + "/v1/session", headers=headers)
    assert rejected.status_code == 401
    assert rejected.headers.get("www-authenticate") == 'Bearer error="invalid_token"'
    return owner, project, codes


def exercise(tmp, *, export=None, recover=None):
    subject = str(uuid.uuid4())
    secret, password = secrets.token_hex(24), secrets.token_hex(24)
    # Exercise the same entry point as a fresh operator, without touching their .env.
    shutil.copyfile(ROOT / "setup.py", tmp / "setup.py")
    answers = "\n".join([ISSUER, ISSUER + "/protocol/openid-connect/token/introspect",
                         "companion-test", secret, subject, "tubelight-mobile", ""])
    result = subprocess.run([sys.executable, "setup.py"], cwd=tmp, input=answers, text=True,
                            capture_output=True, start_new_session=True, timeout=15)
    assert result.returncode == 0 and secret not in result.stdout + result.stderr
    assert (tmp / ".env").stat().st_mode & 0o077 == 0
    print("PASS: isolated setup CLI created private settings without printing the secret")
    expected_owner = next(line.split("'")[1] for line in (tmp / ".env").read_text().splitlines()
                          if line.startswith("TL_OWNER="))
    other_subject, other_owner = str(uuid.uuid4()), str(uuid.uuid4())
    owners = json.dumps({subject: expected_owner, other_subject: other_owner})
    settings_file = tmp / ".env"
    settings_file.write_text(re.sub(r"(?m)^TL_OAUTH_OWNERS=.*$", f"TL_OAUTH_OWNERS='{owners}'", settings_file.read_text()))
    fixture = realm(subject, secret, password)
    fixture["users"].append({**fixture["users"][0], "id": other_subject,
                             "username": "other", "email": "other@example.org"})
    (tmp / "check-realm.json").write_text(json.dumps(fixture))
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
      TL_PORTABLE_PUSH: "1"
""")
    compose_project = "tlcheck" + secrets.token_hex(5)
    extra = []
    if recover:
        from cold_backup import restore
        fixture_data = json.loads((recover / "fixture.json").read_text())
        compose_project = fixture_data["project_name"]
        if not re.fullmatch(r"tlcheck[0-9a-f]{10}", compose_project):
            raise ValueError("Expected a disposable test project")
        label = "label=com.docker.compose.project=" + compose_project
        for command in (["ps", "-aq"], ["volume", "ls", "-q"], ["network", "ls", "-q"]):
            if subprocess.check_output(["docker", *command, "--filter", label]).strip():
                raise ValueError("Refusing to replace an existing Compose project")
        target = tmp / "target"
        restore(compose_project, recover / "snapshot", target)
        shutil.copyfile(target / ".env", tmp / ".env")
        extra = ["-f", target / "restore.yaml"]
        # Fresh TLS certificate, no realm import and no access to the source containers.
        h2 = tmp / "h2"
        h2.mkdir()
        shutil.copyfile(recover / "keycloak.mv.db", h2 / "keycloakdb.mv.db")
        (h2 / "keycloakdb.mv.db").chmod(0o666)
        h2.chmod(0o777)
        override = tmp / "override.yaml"
        override.write_text(override.read_text().replace("--import-realm, ", "").replace(
            f"{tmp}/check-realm.json:/opt/keycloak/data/import/check-realm.json:ro",
            f"{h2}:/opt/keycloak/data/h2"))
    command = ["docker-compose"] if shutil.which("docker-compose") else ["docker", "compose"]
    # Shell variables normally override --env-file. Never inherit deployment credentials.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TL_", "COMPOSE_", "ATTACHMENT_", "OPENROUTER_"))}
    env["TL_PORT"] = "0"

    def compose(*args):
        return subprocess.check_output([*command, "-p", compose_project, "--env-file", tmp / ".env",
                                        "-f", ROOT / "compose.yaml", "-f", tmp / "override.yaml",
                                        *extra, *args], text=True, env=env).strip()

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
            if recover:
                recovered, _, _ = mobile_login(client, kc, api, fixture_data["password"],
                    code=fixture_data["next"], replay=fixture_data["used"], project=fixture_data["project"],
                    pairings=fixture_data["pairings"])
                assert recovered == fixture_data["owner"]
                print("PASS: restored provider rejected used code and reauthenticated the original project owner")
                return
            pairings = {} if export else None
            owner, project, codes = mobile_login(client, kc, api, password, pairings=pairings)
            assert owner["id"] == expected_owner
            print("PASS: public PKCE sign-in, workspace identity, refresh and logout")
            for code, replay in [(codes[0], None), (codes[1], codes[0])]:
                client.cookies.clear()
                recovered, _, _ = mobile_login(client, kc, api, password, code=code,
                                                replay=replay, project=project)
                assert recovered == owner
                if export:
                    from cold_backup import backup
                    export.mkdir(mode=0o700)
                    container = compose("ps", "-q", "keycloak")
                    compose("stop", "api", "records", "db", "keycloak")
                    backup(compose_project, settings_file, export / "snapshot")
                    subprocess.run(["docker", "cp", container + ":/opt/keycloak/data/h2/keycloakdb.mv.db",
                                    export / "keycloak.mv.db"], check=True)
                    (export / "fixture.json").write_text(json.dumps({
                        "project_name": compose_project, "password": password, "owner": owner,
                        "project": project, "pairings": pairings, "used": codes[0], "next": codes[1]}))
                    print("PASS: stopped synthetic installation and exported the enrolled identity provider")
                    return
            print("PASS: recovery enrollment, single use, replay rejection and stable owner")
            auth = ("companion-test", secret)

            def login(username="owner"):
                result = client.post(kc + OIDC + "/token", auth=auth, data={
                    "grant_type": "password", "username": username, "password": password})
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
            def execute(statement):
                return compose("exec", "-T", "db", "psql", "-U", "postgres", "-XqAt",
                               "-v", "ON_ERROR_STOP=1", "-c", statement)

            headers = {"Authorization": "Bearer " + second["access_token"]}
            body = {"name": "Checkpoint outage fixture"}
            count = "select count(*) from public.projects where name='Checkpoint outage fixture'"
            assert execute(count) == "0"
            execute("alter table langgraph.checkpoints rename to offline_fixture")
            try:
                assert not client.get(api + "/health").json()["db"]
                denied = client.post(api + "/v1/projects", headers=headers, json=body)
                assert denied.status_code == 503 and denied.headers["retry-after"] == "5"
                assert execute(count) == "0"
            finally:
                execute("alter table langgraph.offline_fixture rename to checkpoints")
            assert client.get(api + "/health").json()["db"]
            client.post(api + "/v1/projects", headers=headers, json=body).raise_for_status()
            assert execute(count) == "1"
            print("PASS: portable API refused writes during checkpoint loss and resumed without restart")
            execute(f"insert into public.profiles(id,display_name) values ('{other_owner}', 'Other')")
            other = {"Authorization": "Bearer " + login("other")["access_token"]}
            assert client.get(api + "/v1/session", headers=other).raise_for_status().json()["id"] == other_owner
            device = {"token": "synthetic:fcm-123", "platform": "fcm"}
            for operation, actor, status, registered in [
                ("register", headers, 200, True), ("check", other, 200, False),
                ("register", other, 409, None), ("remove", other, 200, False),
                ("check", headers, 200, True), ("remove", headers, 200, False),
            ]:
                response = client.post(api + "/v1/push/" + operation, headers=actor, json=device)
                assert response.status_code == status and device["token"] not in response.text
                if status == 200:
                    assert response.json()["registered"] is registered
            print("PASS: registration ownership and cross-owner removal protection")
            foreign = client.get(api + "/v1/workspace", headers=other).raise_for_status().json()
            assert foreign["projects"] == []
            project_id = execute("select id from public.projects where name='Checkpoint outage fixture'")
            denied = client.delete(api + "/v1/projects/" + project_id, headers=other)
            assert denied.status_code == 404 and execute(count) == "1"
            files = api + "/v1/attachments"
            for sender, stranger, owner_id in ((headers, other, expected_owner), (other, headers, other_owner)):
                payload = secrets.token_bytes(256)
                uploaded = client.post(files, headers=sender, params={"name": "same.bin"},
                                       content=payload).raise_for_status().json()
                path = uploaded["path"]
                assert path.startswith(owner_id + "/")
                assert client.post(files + "/link", headers=stranger, json={"path": path}).status_code == 404
                link = client.post(files + "/link", headers=sender, json={"path": path}).raise_for_status().json()
                assert link["url"].startswith("/v1/attachments/content/")
                assert client.get(api + link["url"]).raise_for_status().content == payload
            print("PASS: two OIDC owners isolated projects and same-name private attachments")
            from cold_backup import backup, restore
            vault_rows = []
            for sender, stranger in ((headers, other), (other, headers)):
                content = secrets.token_bytes(128)
                row = client.post(api + "/vault/upload", headers=sender,
                                  files={"file": ("same.bin", content)}).raise_for_status().json()
                assert client.delete(api + "/vault/" + row["id"], headers=stranger).status_code == 404
                assert client.get(api + row["url"]).raise_for_status().content == content
                vault_rows.append((row, content))
            try:
                backup(compose_project, tmp / ".env", tmp / "live")
            except ValueError as exc:
                assert "Stop the API" in str(exc)
            else:
                raise AssertionError("Accepted a live backup")
            def verify_secret(operation):
                # Use the application's private key and store against synthetic data only.
                compose("exec", "-T", "api", "python", "-c", """
import asyncio, sys
from app import memory, passwords

async def check():
    mode, owner, other = sys.argv[1:]
    await memory.init()
    try:
        if mode == "seed":
            await passwords.save(owner, "fixture.invalid", "demo", "synthetic-recovery-value")
        assert await passwords.get(other, "fixture.invalid") is None
        assert await passwords.get(owner, "fixture.invalid") == ("demo", "synthetic-recovery-value")
    finally:
        await memory.close()

asyncio.run(check())
""", operation, expected_owner, other_owner)

            verify_secret("seed")
            run = str(uuid.uuid4())
            execute(f"""
                insert into public.runs(id,owner_id,thread_id,status)
                  values ('{run}','{expected_owner}','proj:{project_id}','waiting_approval');
                insert into public.approvals(owner_id,thread_id,run_id,tool_name,title)
                  values ('{expected_owner}','proj:{project_id}','{run}','fixture','Pending backup test');
                insert into langgraph.mem_entities(owner,kind,name)
                  values ('{expected_owner}','project','Restore fixture');
                insert into langgraph.checkpoints(thread_id,checkpoint_id,checkpoint)
                  values ('backup-fixture','{run}','{{}}');
            """)
            lock = 0x545542454C495447
            invariants = f"""
              select (select count(*) from public.approvals where run_id='{run}' and status='pending'),
                     (select count(*) from public.runs where id='{run}' and status='waiting_approval'),
                     (select count(*) from langgraph.mem_entities where owner='{expected_owner}' and name='Restore fixture'),
                     (select count(*) from langgraph.checkpoints where checkpoint_id='{run}'),
                     (select count(*) from pg_locks where locktype='advisory' and granted
                       and classid={lock >> 32} and objid={lock & 0xffffffff} and objsubid=1)
            """
            assert execute(invariants) == "1|1|1|1|1"
            compose("stop", "api", "records", "db")
            snapshot, restored = tmp / "snapshot", tmp / "restore"
            backup(compose_project, tmp / ".env", snapshot)
            settings = snapshot / "settings.env"
            original = settings.read_bytes()
            settings.write_bytes(original + b"changed")
            try:
                restore(compose_project, snapshot, restored)
            except ValueError as exc:
                assert "integrity" in str(exc)
            else:
                raise AssertionError("Accepted changed configuration")
            settings.write_bytes(original)
            # Simulate a fresh host while keeping the old volumes available for rollback.
            compose("rm", "-f", "api", "records", "migrate", "db")
            restore(compose_project, snapshot, restored)
            override = restored / "restore.yaml"
            try:
                for target in (restored, tmp):
                    recovery = ["-f", override] if target == restored else []
                    def stack(*args):
                        return subprocess.check_output([*command, "-p", compose_project, "--env-file", target / ".env",
                            "-f", ROOT / "compose.yaml", "-f", tmp / "override.yaml", *recovery, *args],
                            text=True, env=env).strip()
                    stack("up", "-d", "--force-recreate", "--wait", "api")
                    api = "http://" + stack("port", "api", "8787")
                    verify_secret("read")
                    assert execute(count) == "1" and execute(invariants) == "1|1|1|1|1"
                    for username, (row, content) in zip(("owner", "other"), vault_rows):
                        token = login(username)["access_token"]
                        items = client.get(api + "/vault", headers={"Authorization": "Bearer " + token}).raise_for_status().json()["items"]
                        assert [item["id"] for item in items] == [row["id"]]
                        assert client.get(api + row["url"]).raise_for_status().content == content
                    assert client.get(api + link["url"]).raise_for_status().content == payload
                    if target == restored:
                        stack("stop", "api", "records", "db")
                        backup(compose_project, restored / ".env", tmp / "second-backup")
                print("PASS: isolated Vault, cold restore, signing keys and rollback to original volumes")
            finally:
                for volume in json.loads(override.read_text())["volumes"].values():
                    subprocess.run(["docker", "volume", "rm", volume["name"]], check=False)
        # Exercise the actual image command, including the runtime DB role.
        compose("stop", "api")
        compose("exec", "-T", "db", "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1",
                "-c", "update tubelight.restore_state set state='imported' where singleton")
        blocked = subprocess.run([*command, "-p", compose_project, "--env-file", tmp / ".env",
                                  "-f", ROOT / "compose.yaml", "-f", tmp / "override.yaml",
                                  "run", "--rm", "--no-deps", "-T", "api"],
                                 text=True, capture_output=True, timeout=30, env=env)
        if blocked.returncode == 0 or "Portable restore incomplete" not in blocked.stderr + blocked.stdout:
            raise RuntimeError("Portable container failed to enforce restore hold")
        print("PASS: portable container refused unverified records before API startup")
    finally:
        compose("down", "-v", "--rmi", "local")
        if recover:
            for volume in json.loads((target / "restore.yaml").read_text())["volumes"].values():
                subprocess.run(["docker", "volume", "rm", volume["name"]], check=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--export-fixture", type=Path)
    modes.add_argument("--recover-fixture", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(directory), export=args.export_fixture, recover=args.recover_fixture)
