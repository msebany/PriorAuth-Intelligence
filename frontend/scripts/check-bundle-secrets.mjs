// npm run test:bundle — after `npm run build`, proves no server secret reached the browser.
//
// Scans everything the browser can download: .next/static/** (JS, CSS, source maps, ...) and
// the prerendered pages and RSC payloads under .next/server/app. Fails if it finds the value
// of BACKEND_API_KEY, BLOB_READ_WRITE_TOKEN, AUTH_SECRET, BACKEND_URL or
// BACKEND_PROTECTION_BYPASS (the values the build ran with), or the name BACKEND_API_KEY.
//
// Fails too when it could not check anything: no build output, or BACKEND_API_KEY unset or
// too short to be a meaningful search. CI builds with a throwaway sentinel key for this.
// Never prints a secret: only its variable name and the file it was found in.
import { existsSync, readdirSync, readFileSync } from "node:fs"
import { dirname, join, relative } from "node:path"
import { fileURLToPath } from "node:url"

const root = join(dirname(fileURLToPath(import.meta.url)), "..")
const nextDir = join(root, ".next")
const MIN_LENGTH = 8
const REQUIRED = "BACKEND_API_KEY"
const SECRET_VARS = [
  "BACKEND_API_KEY",
  "BLOB_READ_WRITE_TOKEN",
  "AUTH_SECRET",
  "BACKEND_URL",
  "BACKEND_PROTECTION_BYPASS",
]
// Names that must never appear in browser code. BLOB_READ_WRITE_TOKEN is not listed: the
// @vercel/blob client library mentions it in its own error messages.
const FORBIDDEN_NAMES = ["BACKEND_API_KEY"]

function fail(message) {
  console.error(`check-bundle-secrets: ${message}`)
  process.exit(1)
}

function* walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) yield* walk(path)
    else yield path
  }
}

const required = (process.env[REQUIRED] ?? "").trim()
if (required.length < 16) {
  fail(
    `${REQUIRED} must be set (16+ characters) to the value the build used, or there is ` +
      "nothing to search for. Example: BACKEND_API_KEY=bundle-sentinel-0123456789 npm run build"
  )
}

const needles = []
for (const name of SECRET_VARS) {
  const value = (process.env[name] ?? "").trim()
  if (value.length >= MIN_LENGTH) needles.push({ label: `value of ${name}`, text: value })
}
for (const name of FORBIDDEN_NAMES) needles.push({ label: `name ${name}`, text: name })

const staticDir = join(nextDir, "static")
if (!existsSync(staticDir)) fail(".next/static not found. Run `npm run build` first.")

const files = [...walk(staticDir)]
const prerendered = join(nextDir, "server", "app")
if (existsSync(prerendered)) {
  files.push(...[...walk(prerendered)].filter((f) => /\.(html|rsc|body)$/.test(f)))
}
if (files.length === 0) fail("the build output is empty.")

const leaks = []
for (const file of files) {
  const text = readFileSync(file, "latin1")
  for (const { label, text: needle } of needles) {
    if (text.includes(needle)) leaks.push(`${label} in ${relative(root, file)}`)
  }
}

if (leaks.length > 0) {
  fail(`server secrets reached files the browser can load:\n  ${leaks.join("\n  ")}`)
}
console.log(
  `No server secrets in ${files.length} browser-visible files ` +
    `(checked: ${needles.map((n) => n.label).join(", ")}).`
)
