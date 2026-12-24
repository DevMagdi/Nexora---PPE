"""Commission a Mantik PPE installation and write the handover record.

The install sequence ends with a document, not a feeling: which checkpoint is loaded, by
which hash, which rules these weights can raise, which rules they can never raise, what
each camera is doing, and where alerts go. That record is what the client keeps and what
the next engineer reads before touching the box.

It reads the running installation over its own API, so it records what the process serves
rather than what a file on disk claims. Nothing here writes to the installation.

    python -m scripts.commission_site --base-url https://mantik.site.lan \\
        --ca-cert /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt \\
        --username admin --out /var/nexora/handover

The password is read from a prompt or from ``--password-stdin``; it is never an argument,
because arguments land in shell history and in the process list.

Exit status is 0 only when every required check passes. A warning is recorded in the
handover and does not fail the run: a fresh install with no camera yet is a real state,
and the record says so instead of pretending.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

# What a demo row looks like on screen. docs/DEMO_SEED.md promises both marks, so the
# check looks for both rather than trusting a single naming habit.
DEMO_MARKERS = ("(بيانات تجريبية)", "DEMO-", "DEMO DATA")

# The Arabic name of each rule key, so the handover speaks the installer's language while
# the key stays the API's. Kept here rather than imported: this script runs on the server
# from the repository checkout, and a commissioning tool that cannot start because a web
# dependency is missing is a tool nobody runs on site.
RULE_LABELS_AR = {
    "helmet": "خوذة أمان",
    "vest": "سترة عاكسة",
    "gloves": "قفازات عمل",
    "boots": "حذاء أمان",
    "goggles": "نظارات واقية",
}

PASS, WARN, FAIL = "pass", "warn", "fail"


@dataclass
class Check:
    key: str
    status: str
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)


def rule_list(keys: list[str]) -> str:
    """`helmet, vest` -> `خوذة أمان (helmet)، سترة عاكسة (vest)`."""
    if not keys:
        return "لا شيء"
    return "، ".join(f"{RULE_LABELS_AR.get(key, key)} ({key})" for key in keys)


def is_demo_name(name: str) -> bool:
    lowered = str(name or "")
    return any(marker in lowered for marker in DEMO_MARKERS)


def dead_rule_split(system: dict[str, Any]) -> tuple[list[str], list[str]]:
    """The two lists an installer must read as two different facts.

    A rule that cannot alert still shows its positive class, so the operator sees equipment
    and gets no alert: quietly useless. A rule that cannot display shows nothing at all.
    Collapsing them into one count hides that difference, so they stay separate.
    """
    cannot_alert = list(system.get("rules_that_cannot_alert") or [])
    cannot_display = list(system.get("rules_that_cannot_display") or [])
    return cannot_alert, cannot_display


class Client:
    def __init__(self, base_url: str, ca_cert: str | None, timeout: float = 15.0) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            verify=ca_cert or True,
            timeout=timeout,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def login(self, username: str, password: str, totp_code: str | None = None) -> None:
        data = {"username": username, "password": password}
        if totp_code:
            data["totp_code"] = totp_code
        response = self._client.post("/api/v1/auth/login", data=data)
        response.raise_for_status()
        body = response.json()
        if body.get("totp_setup_required"):
            # An admin or supervisor has to confirm an authenticator before it may hold a
            # session. Commissioning is usually the first sign-in, so say what to do instead
            # of reporting a bare "did not authenticate".
            raise RuntimeError(
                "this account needs its authenticator set up first: sign in once in the console, "
                "confirm the code, then run this again with --totp-code"
            )
        if not body.get("authenticated"):
            raise RuntimeError(
                "login did not authenticate (an admin or supervisor account needs --totp-code)"
            )

    def get(self, path: str) -> Any:
        response = self._client.get(path)
        response.raise_for_status()
        return response.json()


def _camera_fresh(health: dict[str, Any] | None) -> tuple[bool, str]:
    """Whether a camera is delivering fresh processed frames, said plainly."""
    if not health:
        return False, "لا توجد قراءة صحة للكاميرا (لم تُشغَّل بعد)"
    state = str(health.get("state") or "")
    age = health.get("frame_age_seconds")
    if age is None:
        return False, "لم يصل إطار مُعالج بعد"
    if state and state != "ok":
        return False, f"حالة الصحة {state} · آخر إطار منذ {age:.0f} ثانية"
    if age > 30:
        return False, f"آخر إطار مُعالج منذ {age:.0f} ثانية"
    resolution = health.get("resolution") or {}
    size = f" · {resolution.get('width')}x{resolution.get('height')}" if resolution else ""
    return True, f"آخر إطار مُعالج منذ {age:.0f} ثانية{size}"


def collect(
    client: Client, expected_sha256: str, expected_commit: str = "", expected_tree: str = ""
) -> tuple[list[Check], dict[str, Any]]:
    checks: list[Check] = []
    facts: dict[str, Any] = {}

    health = client.get("/api/v1/ready")
    checks.append(
        Check(
            "api_healthy",
            PASS if health.get("status") == "ok" else FAIL,
            f"status={health.get('status')} database={health.get('database')} "
            f"camera_manager={health.get('camera_manager')}",
            {"health": health},
        )
    )

    system = client.get("/api/v1/meta/system")
    identity = system.get("model_identity") or {}
    facts["install"] = {
        "commit": expected_commit or None,
        "tree": expected_tree or None,
        "expected_sha256": expected_sha256.strip().lower(),
    }
    facts["model"] = {
        "filename": system.get("model"),
        "sha256": identity.get("sha256"),
        "size_bytes": identity.get("size_bytes"),
        "backend": identity.get("backend"),
        "pin": identity.get("pin"),
    }
    loaded = bool(identity.get("loaded"))
    sha = (identity.get("sha256") or "").lower()
    pin = identity.get("pin") or {}
    if not pin.get("enforced"):
        # Without the pin the installation runs whatever file is on disk, so the hash in this
        # record would describe this boot and nothing about the next one.
        checks.append(
            Check(
                "checkpoint_loaded",
                FAIL,
                "PPE_MODEL_SHA256 غير مضبوط: الوزن المحمّل غير مثبّت بالبصمة، فأي استبدال للملف "
                "هيشتغل بصمت. اضبط البصمة وأعد التشغيل",
                {"identity": identity},
            )
        )
    elif not loaded or not sha:
        checks.append(Check("checkpoint_loaded", FAIL, "لم يُبلّغ الكاشف عن بصمة وزن محمّل"))
    elif expected_sha256 and sha != expected_sha256.strip().lower():
        checks.append(
            Check(
                "checkpoint_loaded",
                FAIL,
                f"البصمة المحمّلة {sha} لا تساوي البصمة المتوقعة {expected_sha256}",
                {"identity": identity},
            )
        )
    else:
        checks.append(
            Check(
                "checkpoint_loaded",
                PASS,
                f"{system.get('model')} · {identity.get('backend')} · sha256 {sha} · "
                f"{identity.get('size_bytes')} بايت",
                {"identity": identity},
            )
        )

    known = bool(system.get("capabilities_known"))
    cannot_alert, cannot_display = dead_rule_split(system)
    facts["capabilities"] = {
        "known": known,
        "rules_that_cannot_alert": cannot_alert,
        "rules_that_cannot_display": cannot_display,
        "missing_product_classes": system.get("missing_product_classes"),
        "checkpoint_classes": system.get("checkpoint_classes"),
    }
    if not known:
        checks.append(
            Check("capability_report", FAIL, "لا يعرف النظام فئات الوزن المحمّل، فلا يمكن الحكم")
        )
    else:
        detail = (
            f"قواعد لا يمكن أن تُنبّه بهذا الوزن: {rule_list(cannot_alert)}. "
            f"قواعد لا تعرض شيئًا إطلاقًا: {rule_list(cannot_display)}."
        )
        if cannot_display and set(cannot_display) == set(cannot_alert):
            detail = f"كل القواعد المتوقفة غائبة تمامًا عن الوزن: {rule_list(cannot_display)}."
        checks.append(
            Check("capability_report", PASS, detail, {"capabilities": facts["capabilities"]})
        )

    sites = client.get("/api/v1/sites")
    cameras = client.get("/api/v1/cameras")
    violations = client.get("/api/v1/violations")
    violations_list = violations.get("items") or violations.get("violations") or []
    facts["counts"] = {
        "sites": len(sites),
        "cameras": len(cameras),
        "violations": len(violations_list),
    }
    demo_hits = [
        name
        for name in [site.get("name", "") for site in sites]
        + [camera.get("name", "") for camera in cameras]
        if is_demo_name(name)
    ]
    if demo_hits:
        checks.append(
            Check(
                "no_demo_data",
                FAIL,
                "تثبيت فيه بيانات عرض: " + "، ".join(demo_hits[:5]),
                {"demo_rows": demo_hits},
            )
        )
    else:
        checks.append(
            Check(
                "no_demo_data",
                PASS,
                f"لا صفوف عرض: {len(sites)} موقع، {len(cameras)} كاميرا، "
                f"{len(violations_list)} حدث في أول صفحة",
            )
        )

    me = client.get("/api/v1/auth/me")
    checks.append(
        Check(
            "admin_ready",
            PASS if not me.get("must_change_password") else FAIL,
            f"{me.get('username')} · {me.get('role')} · "
            + (
                "كلمة المرور المؤقتة لم تُغيَّر بعد"
                if me.get("must_change_password")
                else "كلمة المرور دائمة"
            ),
            {"user": me},
        )
    )

    failures = client.get("/api/v1/alerts/failures")
    facts["alerts"] = {
        "can_deliver": failures.get("can_deliver"),
        "configured_channels": failures.get("configured_channels"),
        "summary": failures.get("delivery_summary"),
    }
    checks.append(
        Check(
            "alert_channel",
            PASS if failures.get("can_deliver") else FAIL,
            failures.get("delivery_summary") or "لا توجد قناة تنبيه",
            {"channels": failures.get("configured_channels")},
        )
    )

    if not cameras:
        checks.append(
            Check(
                "camera_ready",
                WARN,
                "لا توجد كاميرا على التثبيت بعد؛ لا شيء يثبت أن الصورة تصل. "
                "شغّل كاميرا واحدة على الأقل قبل التسليم",
            )
        )
    for camera in cameras:
        camera_id = camera.get("id")
        zones = client.get(f"/api/v1/cameras/{camera_id}/zones")
        work_zones = [
            zone for zone in zones if zone.get("kind") == "work" and zone.get("is_enabled")
        ]
        fresh, freshness = _camera_fresh(camera.get("health"))
        enabled = list(camera.get("enabled_classes") or [])
        dead_enabled = [key for key in enabled if key in cannot_alert]
        detail = (
            f"{camera.get('name')}: {camera.get('connection_status')} · {freshness} · "
            f"مناطق عمل {len(work_zones)}"
        )
        status = PASS
        if not camera.get("is_running") or not fresh:
            status = FAIL
        elif not work_zones:
            status = FAIL
            detail += " · لا توجد منطقة عمل مرسومة: الكاميرا صامتة بالتصميم"
        if dead_enabled:
            detail += f" · قواعد مفعّلة لا يمكن أن تُنبّه بهذا الوزن: {rule_list(dead_enabled)}"
            status = WARN if status == PASS else status
        checks.append(
            Check(
                f"camera_{camera_id}",
                status,
                detail,
                {
                    "camera": camera.get("name"),
                    "enabled_classes": enabled,
                    "rules_that_cannot_alert": dead_enabled,
                    "zones": zones,
                },
            )
        )

    return checks, facts


def render_markdown(checks: list[Check], facts: dict[str, Any], base_url: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# سجل تسليم موقع — Mantik PPE",
        "",
        f"- التاريخ: {stamp}",
        f"- العنوان: {base_url}",
        f"- الوزن المحمّل: {facts.get('model', {}).get('filename')}",
        f"- بصمة الوزن: `{facts.get('model', {}).get('sha256')}`",
        f"- الحجم: {facts.get('model', {}).get('size_bytes')} بايت · "
        f"المسار: {facts.get('model', {}).get('backend')}",
        f"- الكوميت المركّب: `{facts.get('install', {}).get('commit') or 'غير مسجَّل'}`",
        f"- شجرة الكوميت: `{facts.get('install', {}).get('tree') or 'غير مسجَّلة'}`",
        "",
        "## ما يمكن لهذا الوزن أن يفعله، وما لا يمكنه",
        "",
    ]
    capabilities = facts.get("capabilities", {})
    lines.append(
        f"- قواعد تُنبّه فعلًا: {rule_list([k for k in RULE_LABELS_AR if k not in (capabilities.get('rules_that_cannot_alert') or [])])}"
    )
    lines.append(
        f"- قواعد لا تُنبّه أبدًا بهذا الوزن (قد تعرض المعدات فقط): "
        f"{rule_list(capabilities.get('rules_that_cannot_alert') or [])}"
    )
    lines.append(
        f"- قواعد لا تعرض شيئًا إطلاقًا (الفئة غائبة عن الوزن): "
        f"{rule_list(capabilities.get('rules_that_cannot_display') or [])}"
    )
    lines += [
        "",
        "هذا السطر يُكتب مرة واحدة عند التسليم ويُقرأ قبل أي وعد للعميل: النظام لا يستطيع "
        "إطلاق قاعدة ليست في الوزن، وليس ضعفًا في الضبط يمكن تحسينه في الموقع.",
        "",
        "## الفحوص",
        "",
        "| # | الفحص | النتيجة | التفصيل |",
        "| --- | --- | --- | --- |",
    ]
    for index, check in enumerate(checks, start=1):
        status = {PASS: "ناجح", WARN: "تحذير", FAIL: "فاشل"}.get(check.status, check.status)
        lines.append(f"| {index} | `{check.key}` | {status} | {check.detail} |")
    failed = [check.key for check in checks if check.status == FAIL]
    warned = [check.key for check in checks if check.status == WARN]
    lines += [
        "",
        "## الحكم",
        "",
        (
            "كل الفحوص المطلوبة نجحت."
            if not failed
            else "فحوص فاشلة: " + "، ".join(f"`{key}`" for key in failed)
        ),
    ]
    if warned:
        lines.append("تحذيرات مسجّلة: " + "، ".join(f"`{key}`" for key in warned))
    lines += [
        "",
        "## التوقيع",
        "",
        "| الدور | الاسم | التاريخ |",
        "| --- | --- | --- |",
        "| مهندس التركيب |  |  |",
        "| مسؤول الموقع |  |  |",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True, help="https://host[:port] of the installation")
    parser.add_argument("--username", default="admin")
    parser.add_argument(
        "--password-stdin", action="store_true", help="read the password from stdin"
    )
    parser.add_argument(
        "--ca-cert",
        default=None,
        help="Caddy's internal root certificate, for a site whose CA is not in the system store",
    )
    parser.add_argument(
        "--expected-sha256",
        required=True,
        help=(
            "the checkpoint hash this site is supposed to run; required, because a record that "
            "does not pin the weights describes one boot and not the installation"
        ),
    )
    parser.add_argument(
        "--expected-commit",
        default="",
        help="the commit this installation was built from; recorded in the handover",
    )
    parser.add_argument(
        "--expected-tree",
        default="",
        help="that commit's tree hash; recorded in the handover so the bytes are identifiable",
    )
    parser.add_argument(
        "--totp-code",
        default=None,
        help="the six-digit code from the account's authenticator; required for an admin or supervisor",
    )
    parser.add_argument("--out", default="handover", help="directory for the record")
    args = parser.parse_args(argv)

    password = (
        sys.stdin.readline().rstrip("\n")
        if args.password_stdin
        else getpass.getpass(f"password for {args.username}: ")
    )

    client = Client(args.base_url, args.ca_cert)
    try:
        client.login(args.username, password, args.totp_code)
        checks, facts = collect(
            client, args.expected_sha256, args.expected_commit, args.expected_tree
        )
    finally:
        client.close()

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"commission-{stamp}.json"
    md_path = out_dir / f"commission-{stamp}.md"
    json_path.write_text(
        json.dumps(
            {
                "generated_at": stamp,
                "base_url": args.base_url,
                "install": facts.get("install"),
                "checks": [asdict(check) for check in checks],
                "facts": facts,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(checks, facts, args.base_url), encoding="utf-8")

    for check in checks:
        print(f"{check.status:4} {check.key}: {check.detail}")
    print(f"\nrecord: {md_path}")
    print(f"json:   {json_path}")
    return 0 if all(check.status != FAIL for check in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
