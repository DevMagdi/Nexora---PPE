import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"
import { defineConfig, devices } from "@playwright/test"

// Optional npm-packaged Linux browser for network-constrained CI. Standard
// Playwright installations use their own sandboxed browser with no overrides.
const bundled =
  process.env.USE_PACKAGED_CHROMIUM === "1" ? await import("@sparticuz/chromium") : null
let launchOptions
if (bundled) {
  const bin = join(dirname(fileURLToPath(import.meta.resolve("@sparticuz/chromium"))), "..", "bin")
  const libraries = await bundled.inflate(join(bin, "al2023.tar.br"))
  launchOptions = {
    executablePath: await bundled.default.executablePath(),
    // Lambda's single-process setting cannot safely reuse Playwright contexts.
    args: bundled.default.args.filter(
      (arg) =>
        ![
          "--single-process",
          "--no-zygote",
          "--disable-web-security",
          "--allow-running-insecure-content",
          "--disable-site-isolation-trials",
        ].includes(arg),
    ),
    env: {
      ...process.env,
      LD_LIBRARY_PATH: `${join(libraries, "lib")}:${process.env.LD_LIBRARY_PATH ?? ""}`,
    },
  }
}

// One suite, two targets: the preview build by default, or a deployed stack when
// PLAYWRIGHT_BASE_URL points at one. The pipeline's `deployed` stage uses the second.
const deployedBaseURL = process.env.PLAYWRIGHT_BASE_URL
const baseURL = deployedBaseURL ?? "http://127.0.0.1:4173"

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  workers: 2,
  retries: 0,
  reporter: process.env.CI
    ? [["github"], ["list"], ["json", { outputFile: "test-results/browser-results.json" }]]
    : [["list"], ["json", { outputFile: "test-results/browser-results.json" }]],
  use: {
    baseURL,
    // A deployed stack serves its own certificate (Caddy, tls internal); the suite is not
    // checking the CA chain here, the deployment's TLS is checked by the readiness wait.
    ignoreHTTPSErrors: Boolean(deployedBaseURL),
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    launchOptions,
  },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 1000 } },
    },
    { name: "mobile", use: { ...devices["Pixel 7"], defaultBrowserType: "chromium" } },
  ],
  // No server of our own when the suite is pointed at a deployed stack: that stack is
  // brought up by the pipeline stage, and starting a preview server next to it would test
  // something nobody deploys.
  webServer: deployedBaseURL
    ? undefined
    : {
        // The build, served by `vite preview`: the dev server strips types instead of
        // checking them, so a suite that ran against it could be green while `tsc -b` was
        // failing. The build is a pipeline step before this one; --strictPort makes a busy
        // port a failure rather than a silent move to another one.
        command: "npm run preview -- --host 127.0.0.1 --port 4173 --strictPort",
        url: "http://127.0.0.1:4173",
        // Never adopt a server that is already running: locally that was a stale dev server
        // on 5173, which is the same divergence this file is fixing.
        reuseExistingServer: false,
      },
})
