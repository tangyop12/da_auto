#!/usr/bin/env node

const { spawnSync } = require("node:child_process");

function usage() {
  console.error("Usage: node chatgpt_active_tab_prompt.js <prompt> [--submit]");
  process.exit(1);
}

const args = process.argv.slice(2);
if (args.length === 0) {
  usage();
}

const submit = args.includes("--submit");
const prompt = args.filter((arg) => arg !== "--submit").join(" ").trim();

if (!prompt) {
  usage();
}

function runChromeJs(source) {
  const appleScript = `
tell application "Google Chrome"
  tell active tab of front window
    execute javascript ${JSON.stringify(source)}
  end tell
end tell
`;
  const result = spawnSync("osascript", ["-"], {
    input: appleScript,
    encoding: "utf8",
  });

  if (result.status !== 0) {
    process.stderr.write(result.stderr || result.stdout || "osascript failed\n");
    process.exit(result.status || 1);
  }

  return (result.stdout || "").trim();
}

const pageScript = `
(() => {
  const prompt = ${JSON.stringify(prompt)};
  const submit = ${submit ? "true" : "false"};
  const editor = document.querySelector('#prompt-textarea');
  if (!editor) {
    return JSON.stringify({ ok: false, reason: 'editor_not_found', url: location.href, title: document.title });
  }

  editor.focus();
  const selection = window.getSelection();
  const range = document.createRange();
  range.selectNodeContents(editor);
  range.collapse(true);
  selection.removeAllRanges();
  selection.addRange(range);
  document.execCommand('selectAll', false, null);
  document.execCommand('insertText', false, prompt);

  const sendButton = document.querySelector('button[data-testid="send-button"]');
  const payload = {
    ok: true,
    url: location.href,
    title: document.title,
    text: editor.innerText,
    hasSendButton: !!sendButton,
    sendDisabled: sendButton ? !!sendButton.disabled : null,
  };

  if (submit && sendButton && !sendButton.disabled) {
    sendButton.click();
    payload.submitted = true;
  } else {
    payload.submitted = false;
  }

  return JSON.stringify(payload);
})()
`;

const output = runChromeJs(pageScript);
console.log(output);
