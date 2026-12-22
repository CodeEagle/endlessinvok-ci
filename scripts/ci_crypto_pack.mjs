#!/usr/bin/env node
/**
 * Cross-platform (Windows / Linux / macOS) zero-dependency AES-256-GCM directory bundle packer
 * for encrypted inter-job GitHub Actions artifacts (Zero-Leak CI).
 */
import { createCipheriv, createDecipheriv, randomBytes, scryptSync } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { gunzipSync, gzipSync } from "node:zlib";

const MAGIC = Buffer.from("EIC1", "ascii");
const [mode, archivePath, baseDir, ...relTargets] = process.argv.slice(2);
const secret = (process.env.ENDLESSINVOK_CI_ARTIFACT_KEY || "").trim();

if (!secret) {
  console.error("[ci_crypto_pack] Missing ENDLESSINVOK_CI_ARTIFACT_KEY");
  process.exit(1);
}
if (!mode || !archivePath || !baseDir) {
  console.error("Usage: ci_crypto_pack.mjs <pack|unpack> <archivePath> <baseDir> [relTargets...]");
  process.exit(1);
}

function walkFiles(rootDir, curDir, out) {
  if (!existsSync(curDir)) return;
  const st = statSync(curDir);
  if (st.isFile()) {
    out.push(curDir);
    return;
  }
  for (const entry of readdirSync(curDir, { withFileTypes: true })) {
    const full = join(curDir, entry.name);
    if (entry.isDirectory()) walkFiles(rootDir, full, out);
    else if (entry.isFile()) out.push(full);
  }
}

const resolvedArchive = resolve(archivePath);
const resolvedBase = resolve(baseDir);

if (mode === "pack") {
  const files = [];
  const targets = relTargets.length > 0 ? relTargets : ["."];
  for (const rel of targets) {
    walkFiles(resolvedBase, resolve(resolvedBase, rel), files);
  }
  const entries = [];
  const chunks = [];
  for (const file of files) {
    const rel = relative(resolvedBase, file).split("\\").join("/");
    if (!rel || rel.startsWith("..")) continue;
    const data = readFileSync(file);
    entries.push({ path: rel, size: data.byteLength });
    chunks.push(data);
  }
  const headerJson = Buffer.from(JSON.stringify({ version: 1, entries }), "utf8");
  const headerLen = Buffer.alloc(4);
  headerLen.writeUInt32LE(headerJson.byteLength, 0);
  const plain = gzipSync(Buffer.concat([headerLen, headerJson, ...chunks]), { level: 1 });

  const salt = randomBytes(16);
  const iv = randomBytes(12);
  const key = scryptSync(secret, salt, 32);
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  const encrypted = Buffer.concat([cipher.update(plain), cipher.final()]);
  const tag = cipher.getAuthTag();

  mkdirSync(dirname(resolvedArchive), { recursive: true });
  writeFileSync(resolvedArchive, Buffer.concat([MAGIC, salt, iv, tag, encrypted]));
  console.log(`[ci_crypto_pack] Packed ${entries.length} files -> ${resolvedArchive} (${encrypted.byteLength} B)`);
} else if (mode === "unpack") {
  const raw = readFileSync(resolvedArchive);
  if (raw.byteLength < 48 || !raw.subarray(0, 4).equals(MAGIC)) {
    throw new Error("[ci_crypto_pack] Invalid encrypted archive magic");
  }
  const salt = raw.subarray(4, 20);
  const iv = raw.subarray(20, 32);
  const tag = raw.subarray(32, 48);
  const encrypted = raw.subarray(48);

  const key = scryptSync(secret, salt, 32);
  const decipher = createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAuthTag(tag);
  const plain = gunzipSync(Buffer.concat([decipher.update(encrypted), decipher.final()]));

  const headerByteLen = plain.readUInt32LE(0);
  const header = JSON.parse(plain.subarray(4, 4 + headerByteLen).toString("utf8"));
  let offset = 4 + headerByteLen;
  mkdirSync(resolvedBase, { recursive: true });
  for (const item of header.entries) {
    const cleanRel = String(item.path || "").replace(/^\/+/, "");
    if (!cleanRel || cleanRel.includes("..")) throw new Error(`Invalid entry path: ${cleanRel}`);
    const dest = resolve(resolvedBase, cleanRel);
    mkdirSync(dirname(dest), { recursive: true });
    writeFileSync(dest, plain.subarray(offset, offset + item.size));
    offset += item.size;
  }
  console.log(`[ci_crypto_pack] Unpacked ${header.entries.length} files into ${resolvedBase}`);
} else {
  console.error(`Unknown mode: ${mode}`);
  process.exit(1);
}
