#!/usr/bin/env node

const fs = require("node:fs");
const path = require("node:path");

function usage() {
  console.error("Usage: node set_chrome_pref.js <preferences-json-path> <dot.key.path> <json-value>");
  process.exit(1);
}

const [, , filePath, keyPath, rawValue] = process.argv;

if (!filePath || !keyPath || rawValue === undefined) {
  usage();
}

const absolutePath = path.resolve(filePath);
const source = fs.readFileSync(absolutePath, "utf8");
const data = JSON.parse(source);
const keys = keyPath.split(".");

let cursor = data;
for (let index = 0; index < keys.length - 1; index += 1) {
  const key = keys[index];
  if (!cursor[key] || typeof cursor[key] !== "object" || Array.isArray(cursor[key])) {
    cursor[key] = {};
  }
  cursor = cursor[key];
}

let value;
try {
  value = JSON.parse(rawValue);
} catch {
  value = rawValue;
}

cursor[keys[keys.length - 1]] = value;

const backupPath = `${absolutePath}.codex.bak`;
if (!fs.existsSync(backupPath)) {
  fs.copyFileSync(absolutePath, backupPath);
}

fs.writeFileSync(absolutePath, JSON.stringify(data), "utf8");
console.log(JSON.stringify({ ok: true, filePath: absolutePath, keyPath, value, backupPath }, null, 2));
