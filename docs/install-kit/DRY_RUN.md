# Dry run — what was executed, on what, and what came out

This is the record of the install kit being run, not described. Every number below came out
of a process on this machine; the artefacts beside this file are the raw logs.

## What was executed and what was only described

| Path | Status | Where the evidence is |
| --- | --- | --- |
| (A) Single server: PostgreSQL + venv + Caddy, systemd units | **Executed from zero**, three times; the third run is the one recorded here | `api.log`, `caddy.log`, `mediamtx.log`, `alerts-received.jsonl`, `handover-record.md`, `evidence-frame.jpg` |
| (B) Docker Compose | **Described only.** This environment has no Docker, so nothing in path B was run | `docs/INSTALL_KIT_AR.md` path B, `docker-compose.yml`, `.github/workflows` |

Two deviations inside path A, both stated rather than hidden:

1. **No systemd.** The units in `deploy/systemd/` were written but the API and Caddy were
   started directly as processes, because this environment is an unprivileged container. The
   commands the units run are the commands that ran.
2. **HTTPS on 8443, not 443.** An unprivileged user cannot bind 443. `setup_onprem.py
   --https-port 8443` wrote the port into `NEXORA_HTTPS_PORT` and into the CORS origin, and
   the site was reached at `https://172.20.8.121:8443` with Caddy's internal root.

## The machine

| Item | Value |
| --- | --- |
| CPU / RAM | 1 vCPU / 2 GB |
| OS | Linux container, unprivileged user |
| Python | 3.11.18 (repo pins 3.11) |
| PostgreSQL | 16.2 |
| torch / ultralytics / OpenCV | 2.16.0 / 8.4.246 / 5.1.0 |
| Caddy | 2.8.4 |
| RTSP server | mediamtx 1.9.3 |

## The installation

| Step | Result |
| --- | --- |
| Checkout | `98be8f6`, tree `f3b6f98906f1b94456def6d36c3817375b54d979`; `Model/ppe.pt` 52,048,402 bytes, sha256 `8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266` |
| `setup_onprem.py --mode venv` | wrote `.env` 0600 with 32-char random secrets; printed the bootstrap password once |
| Database | `CREATE ROLE nexora`, `CREATE DATABASE ppe_detection`, empty |
| Console | built **before** the service started (`npm ci && npm run build`); the boot log says `Frontend bundle found — SPA will be served`, and `GET /` returned 200 with the app shell |
| API boot | 11 migrations applied on boot, checkpoint loaded with `pin=enforced`, bootstrap admin created |
| First login | 200; forced password change; new password accepted |
| First tenant | factory `مصنع النيل للبلاستيك`, site id 1 |
| Demo data | none: `no_demo_data` check passed with 1 site, 1 camera |

From `api.log`:

```text
Serving checkpoint Model/ppe.pt (torch, sha256=8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266, pin=enforced)
Applying database migrations...
Running upgrade  -> bec6d3a1cd21, baseline schema
... (11 revisions) ...
Alembic migration run completed
Bootstrap industrial admin created: username=admin (CHANGE PASSWORD!)
Camera manager started — API is ready
```

## The camera, end to end

**The camera is a local RTSP server serving a video file.** It is not a site camera, and the
picture is not a site picture: the frame is a construction-site photograph from the public
`construction-site-safety` v30 export that is already in this repository's history. That is a
fair substitute for the plumbing (RTSP in, decode, detect, zone, event, alert) and **not** a
fair substitute for the picture: nothing here says how the system performs on a client's
cameras, light or angles.

| Step | Result |
| --- | --- |
| Source | `rtsp://172.20.8.121:8554/live`, allowed by `ALLOWED_RTSP_PREFIXES`, main stream |
| Save response | `rules_the_checkpoint_cannot_raise: ["gloves","boots","goggles"]` |
| Zone | work zone `خط التعبئة`, drawn on the floor (y 0.40–0.995), not around the head |
| Start | `200 started`; camera `running` only after a **processed** frame: `frame_age_seconds 0.1`, `1080x1920` |
| Analyser | `completed 141`, `model_ms 413`, `dropped 483` (one worker, ~2.4 frames/s offered against ~2.4/s processed) |
| Event | `NO-Safety Vest`, **`zone: "خط التعبئة"`**, confidence 0.9394, after **8.2 s** of sustained negative |
| Evidence | `violation_frames/camera_1/violation_1797596987_6e90cd16.jpg`, 518,978 bytes, beside this file |
| Alert delivery | two POSTs arrived at the site's webhook channel: `NO-Hardhat 0.8672` and `NO-Safety Vest 0.9394` (`alerts-received.jsonl`) |
| Handover | `commission_site.py` exit 0, all required checks passed (`handover-record.md`) |

The handover record's capability section, as the installation reported it:

```text
rules_that_cannot_alert:   gloves, boots, goggles
rules_that_cannot_display: boots, goggles
missing_product_classes:   NO-Gloves, Safety Boots, NO-Boot, Goggles, NO-Goggles
```

Which is the distinction an installer has to be able to say out loud: **gloves displays and
never alerts; boots and goggles show nothing at all.**

## The manager sees the negatives, and a damaged stream does not

The per-frame log on the event frame, from the RTSP path itself:

```text
dets=[('Person', 0.95, …), ('NO-Safety Vest', 0.94, …), ('Person', 0.91, …),
      ('NO-Hardhat', 0.87, …), ('NO-Hardhat', 0.83, …), ('NO-Safety Vest', 0.72, …)]
```

The same install, same zone and same code, with a video built from a different frame
(`IMG_3103`), produced **no event in forty seconds**: the manager's log showed only
`Person 0.96`. Running `PPEDetector.detect` on that JPEG directly returns `Person 0.96`,
`NO-Safety Vest 0.95`, `NO-Hardhat 0.94`. The difference is the stream, not the pipeline: the
h264 encode/decode of that frame lost the equipment classes while the person box survived.

That is the failure mode both the installer page and the operator runbook now name: person
boxes, no equipment boxes, no violations, and a dangerous site that reads as a safe one.

## Two defects the dry run found, and fixed

Both were invisible to every test in the repository because the demo and the service-restart
path used the other route:

1. **The work zone's name never reached the violation on a console start.** `app/api/routes/cameras.py`
   built `Zone(kind=…, polygon=…)` and dropped `name`, so every event produced after starting a
   camera from the screen carried `zone: null`, while a service restart named the area
   correctly. Fixed, with `tests/integration/test_camera_start_carries_zone.py`.
2. **The zone gate mode was dropped on the same route.** A camera configured `off` or
   `unanchored` came back as `anchored` after any start from the screen. Fixed in the same
   commit.

The first is exactly what "prove an event appears with the worker located in a zone" is for:
the product would have been signed off on a claim that the alert names the area, and the
first event of the first shift would have said nothing.

## What this run does not prove

- **Site accuracy.** One frame source, one camera, one event. The numbers in
  `docs/ACCURACY.md` and in `docs/CAMERA_PLACEMENT_AR.md` are the measured ones; this run
  does not add to them.
- **Docker path.** Not executed here at all.
- **Systemd units.** Written, not booted by systemd.
- **Load.** One camera on one CPU. `dropped 483` is what one core does with 2.4 fps offered.
- **A real camera's quirks:** I-frame interval, night focus, substream. Documented as stop
  conditions, not measured here.
- **Helmet recognition.** The October checkpoint fired `NO-Hardhat` on a worker whose helmet
  is visible in the picture: the false-positive direction the placement page warns about.

## Reproducing it

The harness used is not part of the kit. The kit is `docs/INSTALL_KIT_AR.md`; following it
produces the same states, and `scripts/commission_site.py` is the last step of it.
