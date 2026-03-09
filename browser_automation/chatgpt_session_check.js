#!/usr/bin/env node

const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const ROOT_DIR = __dirname;
const OUTPUT_DIR = path.join(ROOT_DIR, "output");
const USER_DATA_DIR =
  process.env.CHATGPT_CHROME_USER_DATA_DIR || path.join(process.env.HOME || "", "Library/Application Support/Google/Chrome");
const PROFILE_DIR = process.env.CHATGPT_CHROME_PROFILE_DIR || "Profile 1";
const CHROME_FOR_TESTING_PATH = path.join(
  ROOT_DIR,
  ".playwright",
  "chromium-1212",
  "chrome-mac-arm64",
  "Google Chrome for Testing.app",
  "Contents",
  "MacOS",
  "Google Chrome for Testing"
);
const CDP_URL = process.env.CHATGPT_CDP_URL || "http://127.0.0.1:9222";

async function isHumanCheckPage(page) {
  const [title, bodyText] = await Promise.all([
    page.title().catch(() => ""),
    page.locator("body").innerText().catch(() => ""),
  ]);
  const combined = `${title}\n${bodyText}`;
  return /잠시만 기다리십시오|사람인지 확인|verify you are human|checking your browser|cloudflare/i.test(combined);
}

async function maybeResolveCloudflare(page) {
  await page.waitForTimeout(2000);
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const iframeLocator = page.locator(
      'iframe[title*="Cloudflare"], iframe[title*="cloudflare"], iframe[src*="challenges.cloudflare.com"]'
    );
    const iframeCount = await iframeLocator.count().catch(() => 0);
    const needsCheck = iframeCount > 0 || (await isHumanCheckPage(page));
    if (!needsCheck) {
      return false;
    }

    console.error(`[session-check] attempting to clear cloudflare challenge, attempt=${attempt + 1}`);
    for (const frame of page.frames()) {
      const checkbox = frame.locator('input[type="checkbox"], [role="checkbox"]').first();
      if (await checkbox.count().catch(() => 0)) {
        await checkbox.click({ force: true, timeout: 2000 }).catch(() => null);
      }
    }

    for (let index = 0; index < iframeCount; index += 1) {
      const box = await iframeLocator.nth(index).boundingBox().catch(() => null);
      if (box) {
        await page.mouse.click(box.x + 32, box.y + box.height / 2).catch(() => null);
      }
    }

    await page.waitForTimeout(5000);
    if (!(await isHumanCheckPage(page))) {
      console.error("[session-check] cloudflare challenge cleared");
      return true;
    }
  }

  console.error("[session-check] cloudflare challenge still visible");
  return false;
}

function pickChatGptPage(context) {
  const pages = context.pages();
  return (
    pages.find((page) => /chatgpt\.com/.test(page.url())) ||
    pages.find((page) => page.url() === "about:blank") ||
    pages[0] ||
    null
  );
}

async function openChatGptContext() {
  const preferredMode = process.env.CHATGPT_AUTOMATION_MODE || "persistent";
  let modes;
  if (preferredMode === "cdp") {
    modes = ["cdp", "persistent_testing", "persistent"];
  } else if (preferredMode === "testing" || preferredMode === "persistent_testing") {
    modes = ["persistent_testing", "persistent", "cdp"];
  } else {
    modes = ["persistent", "persistent_testing", "cdp"];
  }
  const errors = [];

  for (const mode of modes) {
    try {
      console.error(`[session-check] trying mode=${mode}`);
      if (mode === "persistent_testing" || mode === "persistent") {
        const launchOptions = {
          headless: false,
          viewport: { width: 1440, height: 960 },
          args: PROFILE_DIR ? [`--profile-directory=${PROFILE_DIR}`] : [],
        };
        if (mode === "persistent_testing") {
          launchOptions.executablePath = CHROME_FOR_TESTING_PATH;
        } else {
          launchOptions.channel = "chrome";
        }
        const context = await chromium.launchPersistentContext(USER_DATA_DIR, {
          ...launchOptions,
        });
        return {
          context,
          page: context.pages()[0] || (await context.newPage()),
          close: async () => context.close(),
          mode,
        };
      }

      const browser = await chromium.connectOverCDP(CDP_URL);
      const context =
        browser.contexts()[0] || (await browser.newContext({ viewport: { width: 1440, height: 960 } }));
      const existingPage = pickChatGptPage(context);
      return {
        context,
        page: existingPage || (await context.newPage()),
        close: async () => {},
        mode,
      };
    } catch (error) {
      errors.push(`${mode}: ${error.message}`);
    }
  }

  throw new Error(`Unable to open ChatGPT automation context. ${errors.join(" | ")}`);
}

async function main() {
  fs.mkdirSync(OUTPUT_DIR, { recursive: true });

  console.error("[session-check] opening automation context");
  const session = await openChatGptContext();
  const { page } = session;
  console.error(`[session-check] context ready mode=${session.mode}`);
  await page.goto("https://chatgpt.com", { waitUntil: "commit", timeout: 45000 }).catch(() => null);
  console.error("[session-check] goto issued");
  await page.waitForLoadState("domcontentloaded", { timeout: 15000 }).catch(() => null);
  console.error("[session-check] domcontentloaded wait finished");
  await maybeResolveCloudflare(page);
  await page.waitForTimeout(3000);

  const url = page.url();
  const title = await page.title();
  const composerVisible = await page
    .locator('textarea, div[contenteditable="true"]')
    .first()
    .isVisible()
    .catch(() => false);

  const screenshotPath = path.join(OUTPUT_DIR, "chatgpt_session_check.png");
  await page.screenshot({ path: screenshotPath, fullPage: true });
  console.error("[session-check] screenshot saved");

  console.log(
    JSON.stringify(
      {
        ok: true,
        url,
        title,
        composerVisible,
        screenshotPath,
        mode: session.mode,
      },
      null,
      2
    )
  );

  await session.close();
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
