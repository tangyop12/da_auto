#!/usr/bin/env node

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

function usage() {
  console.error(
    "Usage: node chatgpt_generate_active_tab.js <prompt> <output-path> [--timeout-seconds N] [--poll-seconds N] [--reset-chat]"
  );
  process.exit(1);
}

function runAppleScript(lines) {
  const script = Array.isArray(lines) ? lines.join("\n") : lines;
  const result = spawnSync("osascript", ["-"], {
    input: script,
    encoding: "utf8",
    maxBuffer: 10 * 1024 * 1024,
  });
  if (result.status !== 0) {
    throw new Error((result.stderr || result.stdout || "osascript failed").trim());
  }
  return (result.stdout || "").trim();
}

function execChromeJs(source) {
  const script = [
    'tell application "Google Chrome"',
    "  activate",
    "  if (count of windows) = 0 then error \"Google Chrome window not found.\"",
    "  tell active tab of front window",
    `    execute javascript ${JSON.stringify(source)}`,
    "  end tell",
    "end tell",
  ];
  return runAppleScript(script);
}

function execChromeJson(source) {
  const output = execChromeJs(source);
  if (!output) {
    return null;
  }
  return JSON.parse(output);
}

function openChatGptInFrontWindow() {
  const script = [
    'tell application "Google Chrome"',
    "  activate",
    "  if (count of windows) = 0 then",
    "    make new window",
    "  end if",
    '  set URL of active tab of front window to "https://chatgpt.com/"',
    "end tell",
  ];
  runAppleScript(script);
}

function resolveDownloadDirectory() {
  const prefPath = path.join(
    os.homedir(),
    "Library",
    "Application Support",
    "Google",
    "Chrome",
    "Profile 1",
    "Preferences"
  );
  try {
    const raw = fs.readFileSync(prefPath, "utf8");
    const payload = JSON.parse(raw);
    const configured = payload.download && payload.download.default_directory;
    if (configured) {
      return configured;
    }
  } catch {}
  return path.join(os.homedir(), "Downloads");
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function extensionForMimeType(mimeType) {
  const lowered = (mimeType || "").toLowerCase();
  if (lowered.includes("png")) {
    return "png";
  }
  if (lowered.includes("webp")) {
    return "webp";
  }
  if (lowered.includes("jpeg") || lowered.includes("jpg")) {
    return "jpg";
  }
  return "png";
}

function snapshotImageCandidates() {
  return (
    execChromeJson(`
      JSON.stringify((() => {
        const isGeneratedImage = (row) => {
          if (!row.src) return false;
          if (/cdn\\.openai\\.com\\/sora\\/images\\/profile_placeholder/i.test(row.src)) return false;
          return (
            /chatgpt\\.com\\/backend-api\\/estuary\\/content/i.test(row.src) ||
            /files\\.oaiusercontent\\.com/i.test(row.src) ||
            /^blob:/i.test(row.src) ||
            /^data:image/i.test(row.src) ||
            /생성된 이미지|generated image/i.test(row.alt || '')
          );
        };
        const rows = [...document.images].map((image) => ({
          src: image.currentSrc || image.src || "",
          width: image.naturalWidth || image.width || 0,
          height: image.naturalHeight || image.height || 0,
          alt: image.alt || "",
        })).filter((row) => row.src && row.width >= 256 && row.height >= 256 && isGeneratedImage(row));
        return { url: location.href, title: document.title, images: rows };
      })())
    `) || { images: [] }
  );
}

function waitForComposerReady(timeoutSeconds) {
  const deadline = Date.now() + timeoutSeconds * 1000;
  return (async () => {
    while (Date.now() < deadline) {
      const status =
        execChromeJson(`
          JSON.stringify((() => {
            const editor = document.querySelector('#prompt-textarea');
            const visible = !!editor && (() => {
              const rect = editor.getBoundingClientRect();
              const style = getComputedStyle(editor);
              return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            })();
            return { ok: visible, url: location.href, title: document.title };
          })())
        `) || { ok: false };
      if (status.ok) {
        return status;
      }
      await sleep(1000);
    }
    throw new Error("Timed out waiting for the ChatGPT composer.");
  })();
}

function populatePrompt(prompt) {
  const payload = execChromeJson(`
    JSON.stringify((() => {
      const editor = document.querySelector('#prompt-textarea');
      if (!editor) {
        return { ok: false, reason: 'editor_not_found', url: location.href, title: document.title };
      }
      editor.focus();
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(editor);
      range.collapse(true);
      selection.removeAllRanges();
      selection.addRange(range);
      document.execCommand('selectAll', false, null);
      document.execCommand('insertText', false, ${JSON.stringify(prompt)});
      if ((editor.innerText || '').trim() !== ${JSON.stringify(prompt)}.trim()) {
        editor.innerHTML = '';
        const paragraph = document.createElement('p');
        paragraph.textContent = ${JSON.stringify(prompt)};
        editor.appendChild(paragraph);
      }
      editor.dispatchEvent(new InputEvent('beforeinput', {
        bubbles: true,
        cancelable: true,
        inputType: 'insertText',
        data: ${JSON.stringify(prompt)},
      }));
      editor.dispatchEvent(new InputEvent('input', {
        bubbles: true,
        inputType: 'insertText',
        data: ${JSON.stringify(prompt)},
      }));
      editor.dispatchEvent(new Event('change', { bubbles: true }));
      return {
        ok: true,
        text: editor.innerText,
        url: location.href,
        title: document.title,
      };
    })())
  `);
  if (!payload || !payload.ok) {
    throw new Error(`Failed to populate prompt: ${JSON.stringify(payload)}`);
  }
  return payload;
}

function sendButtonStatus() {
  return execChromeJson(`
    JSON.stringify((() => {
      const sendButton = document.querySelector('button[data-testid="send-button"]');
      return {
        exists: !!sendButton,
        disabled: sendButton ? !!sendButton.disabled : null,
        aria: sendButton ? sendButton.getAttribute('aria-label') : null,
        text: sendButton ? (sendButton.innerText || '').trim() : null,
      };
    })())
  `);
}

function clickSendButton() {
  const payload = execChromeJson(`
    JSON.stringify((() => {
      const sendButton = document.querySelector('button[data-testid="send-button"]');
      if (!sendButton || sendButton.disabled) {
        return { ok: false };
      }
      sendButton.click();
      return { ok: true };
    })())
  `);
  if (!payload || !payload.ok) {
    throw new Error(`Failed to click send button: ${JSON.stringify(payload)}`);
  }
}

function latestFreshImage(previousSources) {
  const previousJson = JSON.stringify(Array.from(previousSources));
  return execChromeJson(`
    JSON.stringify((() => {
      const previous = new Set(${previousJson});
      const isGeneratedImage = (row) => {
        if (!row.src) return false;
        if (/cdn\\.openai\\.com\\/sora\\/images\\/profile_placeholder/i.test(row.src)) return false;
        return (
          /chatgpt\\.com\\/backend-api\\/estuary\\/content/i.test(row.src) ||
          /files\\.oaiusercontent\\.com/i.test(row.src) ||
          /^blob:/i.test(row.src) ||
          /^data:image/i.test(row.src) ||
          /생성된 이미지|generated image/i.test(row.alt || '')
        );
      };
      const rows = [...document.images].map((image) => ({
        src: image.currentSrc || image.src || "",
        width: image.naturalWidth || image.width || 0,
        height: image.naturalHeight || image.height || 0,
        alt: image.alt || "",
      })).filter((row) => row.src && row.width >= 512 && row.height >= 512 && !previous.has(row.src) && isGeneratedImage(row));
      rows.sort((left, right) => (right.width * right.height) - (left.width * left.height));
      const bodyText = document.body ? document.body.innerText.slice(-2000) : "";
      return {
        url: location.href,
        title: document.title,
        fresh: rows[0] || null,
        bodyText,
      };
    })())
  `);
}

function largestCurrentImage() {
  return execChromeJson(`
    JSON.stringify((() => {
      const isGeneratedImage = (row) => {
        if (!row.src) return false;
        if (/cdn\\.openai\\.com\\/sora\\/images\\/profile_placeholder/i.test(row.src)) return false;
        return (
          /chatgpt\\.com\\/backend-api\\/estuary\\/content/i.test(row.src) ||
          /files\\.oaiusercontent\\.com/i.test(row.src) ||
          /^blob:/i.test(row.src) ||
          /^data:image/i.test(row.src) ||
          /생성된 이미지|generated image/i.test(row.alt || '')
        );
      };
      const rows = [...document.images].map((image) => ({
        src: image.currentSrc || image.src || "",
        width: image.naturalWidth || image.width || 0,
        height: image.naturalHeight || image.height || 0,
        alt: image.alt || "",
      })).filter((row) => row.src && row.width >= 512 && row.height >= 512 && isGeneratedImage(row));
      rows.sort((left, right) => (right.width * right.height) - (left.width * left.height));
      const bodyText = document.body ? document.body.innerText.slice(-2000) : "";
      return {
        url: location.href,
        title: document.title,
        image: rows[0] || null,
        bodyText,
      };
    })())
  `);
}

function triggerDownload(src, baseName) {
  return execChromeJson(`
    JSON.stringify((() => {
      window.__codexDownload = { status: 'starting' };
      const src = ${JSON.stringify(src)};
      const baseName = ${JSON.stringify(baseName)};
      const inferExt = (mimeType, fallbackSrc) => {
        const lowered = (mimeType || '').toLowerCase();
        if (lowered.includes('png') || fallbackSrc.startsWith('data:image/png')) return 'png';
        if (lowered.includes('webp') || fallbackSrc.startsWith('data:image/webp')) return 'webp';
        if (lowered.includes('jpeg') || lowered.includes('jpg') || fallbackSrc.startsWith('data:image/jpeg')) return 'jpg';
        return 'png';
      };
      (async () => {
        try {
          const response = await fetch(src, { credentials: 'include' });
          if (!response.ok) throw new Error('fetch_failed_' + response.status);
          const blob = await response.blob();
          const ext = inferExt(blob.type, src);
          const fileName = baseName + '.' + ext;
          const objectUrl = URL.createObjectURL(new File([blob], fileName, { type: blob.type || 'image/png' }));
          const anchor = document.createElement('a');
          anchor.href = objectUrl;
          anchor.download = fileName;
          anchor.style.display = 'none';
          document.body.appendChild(anchor);
          anchor.click();
          anchor.remove();
          setTimeout(() => URL.revokeObjectURL(objectUrl), 5000);
          window.__codexDownload = { status: 'triggered', fileName, mimeType: blob.type || 'image/png' };
        } catch (error) {
          try {
            const ext = inferExt('', src);
            const fileName = baseName + '.' + ext;
            const anchor = document.createElement('a');
            anchor.href = src;
            anchor.download = fileName;
            anchor.style.display = 'none';
            document.body.appendChild(anchor);
            anchor.click();
            anchor.remove();
            window.__codexDownload = { status: 'triggered', fileName, mimeType: 'image/' + ext };
          } catch (fallbackError) {
            window.__codexDownload = {
              status: 'error',
              error: String(error),
              fallbackError: String(fallbackError),
            };
          }
        }
      })();
      return { ok: true };
    })())
  `);
}

function readDownloadStatus() {
  return execChromeJson(`
    JSON.stringify((() => window.__codexDownload || null)())
  `);
}

async function waitForDownloadedFile(downloadDir, fileName, timeoutSeconds) {
  const deadline = Date.now() + timeoutSeconds * 1000;
  const target = path.join(downloadDir, fileName);
  const partial = `${target}.crdownload`;
  while (Date.now() < deadline) {
    if (fs.existsSync(target)) {
      return target;
    }
    if (fs.existsSync(partial)) {
      await sleep(1000);
      continue;
    }
    await sleep(1000);
  }
  throw new Error(`Timed out waiting for downloaded file ${fileName} in ${downloadDir}`);
}

async function main() {
  const args = process.argv.slice(2);
  if (args.length < 2) {
    usage();
  }

  const resetChat = args.includes("--reset-chat");
  const timeoutIndex = args.indexOf("--timeout-seconds");
  const pollIndex = args.indexOf("--poll-seconds");
  const timeoutSeconds = timeoutIndex >= 0 ? Number(args[timeoutIndex + 1]) : 300;
  const pollSeconds = pollIndex >= 0 ? Number(args[pollIndex + 1]) : 4;
  const filteredArgs = args.filter((value, index) => {
    if (value === "--reset-chat") {
      return false;
    }
    if (index === timeoutIndex || index === timeoutIndex + 1 || index === pollIndex || index === pollIndex + 1) {
      return false;
    }
    return true;
  });

  const [prompt, outputPathRaw] = filteredArgs;
  if (!prompt || !outputPathRaw) {
    usage();
  }

  const outputPath = path.resolve(outputPathRaw);
  const outputDir = path.dirname(outputPath);
  fs.mkdirSync(outputDir, { recursive: true });

  if (resetChat) {
    openChatGptInFrontWindow();
  }
  await waitForComposerReady(30);

  const before = snapshotImageCandidates();
  const previousSources = new Set((before.images || []).map((item) => item.src));

  const sendDeadline = Date.now() + 15000;
  let sendReady = false;
  while (Date.now() < sendDeadline) {
    const promptState = populatePrompt(prompt);
    const status = sendButtonStatus();
    if (status && status.exists && status.disabled === false) {
      clickSendButton();
      sendReady = true;
      break;
    }
    if (!promptState || promptState.text !== prompt) {
      await sleep(500);
      continue;
    }
    await sleep(500);
  }
  if (!sendReady) {
    throw new Error(`Send button never became ready: ${JSON.stringify(sendButtonStatus())}`);
  }

  const deadline = Date.now() + timeoutSeconds * 1000;
  let selectedImage = null;
  let lastBodyText = "";
  while (Date.now() < deadline) {
    const snapshot = latestFreshImage(previousSources);
    lastBodyText = (snapshot && snapshot.bodyText) || lastBodyText;
    if (snapshot && snapshot.fresh) {
      selectedImage = snapshot.fresh;
      break;
    }
    await sleep(Math.max(1000, pollSeconds * 1000));
  }

  if (!selectedImage) {
    const fallback = largestCurrentImage();
    if (fallback && fallback.image) {
      selectedImage = fallback.image;
      lastBodyText = fallback.bodyText || lastBodyText;
    } else {
      throw new Error(`Timed out waiting for a generated image. Body tail: ${lastBodyText}`);
    }
  }

  const baseName = path.basename(outputPath, path.extname(outputPath));
  triggerDownload(selectedImage.src, baseName);

  const downloadDir = resolveDownloadDirectory();
  let downloadStatus = null;
  let fileName = null;
  const downloadDeadline = Date.now() + Math.max(timeoutSeconds, 120) * 1000;
  while (Date.now() < downloadDeadline) {
    downloadStatus = readDownloadStatus();
    if (downloadStatus && downloadStatus.status === "error") {
      throw new Error(`Download trigger failed: ${JSON.stringify(downloadStatus)}`);
    }
    if (downloadStatus && downloadStatus.fileName) {
      fileName = downloadStatus.fileName;
      break;
    }
    await sleep(1000);
  }

  if (!fileName) {
    throw new Error(`Download trigger did not report a filename: ${JSON.stringify(downloadStatus)}`);
  }

  const downloadedPath = await waitForDownloadedFile(downloadDir, fileName, Math.max(timeoutSeconds, 120));
  fs.renameSync(downloadedPath, outputPath);

  console.log(
    JSON.stringify(
      {
        ok: true,
        outputPath,
        sourceUrl: selectedImage.src,
        width: selectedImage.width,
        height: selectedImage.height,
        downloadDir,
        fileName,
      },
      null,
      2
    )
  );
}

main().catch((error) => {
  console.error(error.stack || String(error));
  process.exit(1);
});
