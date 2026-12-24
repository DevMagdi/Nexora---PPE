---
title: Nexora PPE
emoji: 🦺
colorFrom: indigo
colorTo: gray
sdk: docker
app_port: 8000
pinned: false
---

The console and the API in one container. `docker/Dockerfile.render` is copied here as the
Space's Dockerfile at upload time; the database connection string arrives as a Space secret
(`DATABASE_URL`), never in the image.
