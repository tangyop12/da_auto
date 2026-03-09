#!/usr/bin/env node

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

function parseArgs(argv) {
  const args = {
    provider: "manual",
    track: "people",
    limit: 8,
    waitSeconds: 5,
    headless: false,
  };
  for (let index = 2; index < argv.length; index += 1) {
    const token = argv[index];
    const next = argv[index + 1];
    if (token === "--url") {
      args.url = next;
      index += 1;
    } else if (token === "--output-dir") {
      args.outputDir = next;
      index += 1;
    } else if (token === "--provider") {
      args.provider = next;
      index += 1;
    } else if (token === "--track") {
      args.track = next;
      index += 1;
    } else if (token === "--label") {
      args.label = next;
      index += 1;
    } else if (token === "--limit") {
      args.limit = Number(next);
      index += 1;
    } else if (token === "--wait-seconds") {
      args.waitSeconds = Number(next);
      index += 1;
    } else if (token === "--headless") {
      args.headless = true;
    }
  }
  if (!args.url) {
    throw new Error("--url is required");
  }
  if (!args.outputDir) {
    throw new Error("--output-dir is required");
  }
  return args;
}

async function autoScroll(page) {
  for (let count = 0; count < 4; count += 1) {
    await page.mouse.wheel(0, 1400);
    await page.waitForTimeout(1200);
  }
  await page.evaluate(() => window.scrollTo(0, 0));
}

async function markCandidates(page) {
  return page.evaluate(() => {
    const seen = new Set();
    const candidates = [];
    const images = Array.from(document.querySelectorAll("img"));
    let counter = 0;
    for (const img of images) {
      const rect = img.getBoundingClientRect();
      if (rect.width < 220 || rect.height < 220) {
        continue;
      }
      const src = img.currentSrc || img.src || "";
      if (!src || src.startsWith("data:")) {
        continue;
      }
      const key = `${Math.round(rect.width)}x${Math.round(rect.height)}:${src}`;
      if (seen.has(key)) {
        continue;
      }
      seen.add(key);
      const ref = `codex-ref-${counter}`;
      counter += 1;
      img.setAttribute("data-codex-ref", ref);
      candidates.push({
        ref,
        src,
        width: Math.round(rect.width),
        height: Math.round(rect.height),
        alt: img.alt || "",
      });
    }
    return candidates;
  });
}

async function main() {
  const args = parseArgs(process.argv);
  const timestamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\..+/, "");
  const label = args.label || `${args.provider}_${args.track}_${timestamp}`;
  const outputDir = path.resolve(args.outputDir, args.track, args.provider, label);
  fs.mkdirSync(outputDir, { recursive: true });

  const browser = await chromium.launch({ headless: args.headless });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1600 } });
  await page.goto(args.url, { waitUntil: "domcontentloaded", timeout: 120000 });
  await page.waitForTimeout(Math.max(args.waitSeconds, 1) * 1000);
  await autoScroll(page);

  const candidates = await markCandidates(page);
  const saved = [];
  for (const candidate of candidates.slice(0, Math.max(args.limit, 1))) {
    const locator = page.locator(`[data-codex-ref="${candidate.ref}"]`).first();
    const filename = `${String(saved.length + 1).padStart(2, "0")}_${candidate.width}x${candidate.height}.png`;
    const outputPath = path.join(outputDir, filename);
    try {
      await locator.screenshot({ path: outputPath });
      saved.push({
        ...candidate,
        path: outputPath,
      });
    } catch (error) {
      // Skip detached or hidden nodes and keep going.
    }
  }

  const payload = {
    capturedAt: new Date().toISOString(),
    url: args.url,
    provider: args.provider,
    track: args.track,
    label,
    captureCount: saved.length,
    files: saved,
  };
  fs.writeFileSync(path.join(outputDir, "metadata.json"), JSON.stringify(payload, null, 2));
  console.log(JSON.stringify(payload, null, 2));
  await browser.close();
}

main().catch((error) => {
  console.error(error.stack || String(error));
  process.exit(1);
});
