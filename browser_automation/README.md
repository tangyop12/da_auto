# Browser Automation

This folder holds the local Playwright CLI and Playwright MCP setup used for browser-driven fallbacks.

Installed pieces:

1. Local Playwright CLI in `node_modules/.bin/playwright`
2. Local Playwright MCP in `node_modules/.bin/playwright-mcp`
3. Local Chromium browser in `.playwright/`

Main entrypoints:

- `./open_chatgpt.sh`
  Opens `https://chatgpt.com` in the installed Google Chrome app with the live Chrome user data directory and profile.
  Default target profile is `Profile 1` (`jsyhjj42@gmail.com` on this machine).
  It also tries to enable Chrome remote debugging on port `9222`, but the local scripts do not depend on CDP anymore.
  Use this once to sign in and warm the dedicated profile.

- `./start_playwright_mcp.sh`
  Starts the local Playwright MCP server against the installed Google Chrome channel with the same persistent profile.

- `node chatgpt_session_check.js`
  Reopens the dedicated Chrome profile with Playwright persistent context and confirms the ChatGPT session is reusable.
  If a CDP endpoint is available, it can still attach to that as a fallback.

- `node chatgpt_generate_image.js "<prompt>" "<output-prefix>"`
  Reuses the dedicated Chrome profile, submits a prompt, waits for a newly generated image, and saves it to `output/`.

- `node capture_reference_images.js --url "<ad-library-or-commerce-url>" --provider meta --track people --output-dir ../references`
  Opens a reference page and captures large visible image/card elements as curated reference screenshots.
  Use this for Meta Ad Library, Google Ads Transparency Center, or any commerce creative reference page.

- `./register_playwright_mcp.sh`
  Registers the local MCP server in Codex as `playwright-local`.

Notes:

- The persistent profile is reused, so ChatGPT login can survive across runs.
- You can override the live profile with `CHATGPT_CHROME_USER_DATA_DIR` and `CHATGPT_CHROME_PROFILE_DIR`.
- Login is done in normal Chrome first, then reused by Playwright against the same dedicated profile. This avoids the common auth failure seen in Chrome for Testing.
- The local scripts prefer Playwright persistent context and only fall back to CDP if a debugging endpoint is already available.
- MCP output artifacts such as trace/session files are written into `output/`.
- New MCP tools may require a fresh Codex thread or app restart before they become available inside the current conversation.
