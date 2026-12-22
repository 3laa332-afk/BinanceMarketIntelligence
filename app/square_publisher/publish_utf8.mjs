#!/usr/bin/env node
import fs from "fs";
import {
  printPublishSuccess,
  publish,
  resolveApiKey,
} from "../../runtime/binance-skills-hub-main/skills/binance/square-post/scripts/lib.mjs";

const args = process.argv.slice(2);
const index = args.indexOf("--text-file");
if (index === -1 || !args[index + 1]) {
  console.error("Error: --text-file is required");
  process.exit(1);
}

try {
  const raw = fs.readFileSync(args[index + 1]);
  const text = new TextDecoder("utf-8", { fatal: true }).decode(raw);
  if (text.includes("�")) throw new Error("unicode_integrity_failed");
  const result = await publish(resolveApiKey(args), { contentType: 1, bodyTextOnly: text });
  printPublishSuccess(result);
} catch (error) {
  console.error(`Failed: ${error.message}`);
  process.exit(1);
}
